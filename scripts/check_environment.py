"""Exercise the local database and a Parquet round trip without saving test rows."""

import io
import uuid

import psycopg
from psycopg import sql
import pyarrow as pa
import pyarrow.parquet as pq
from sqlalchemy import create_engine, text

from local_db import ROLES, connect


def check_logins():
    for role in ROLES:
        with connect(role) as db:
            user, database, zone, readonly = db.execute(
                "SELECT current_user, current_database(), current_setting('TimeZone'), "
                "current_setting('transaction_read_only')"
            ).fetchone()
            assert (user, database, zone) == (role, "castor_st", "Asia/Shanghai")
            assert readonly == ("on" if role == "castor_reader" else "off")
            if role == "castor_admin":
                print("PostgreSQL", db.execute("SHOW server_version").fetchone()[0],
                      "cluster", db.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0])
            else:
                assert db.execute(
                    "SELECT NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole "
                    "FROM pg_roles WHERE rolname = current_user"
                ).fetchone() == (True,)
                assert db.execute(
                    "SELECT has_schema_privilege('news','USAGE'), has_schema_privilege('news','CREATE'), "
                    "has_schema_privilege('system','USAGE'), has_schema_privilege('system','CREATE')"
                ).fetchone() == (True, False, role == "castor_app", False)
            print(role, "login OK", zone, "read-only:", readonly)


def check_access_and_parquet():
    name = "probe_" + uuid.uuid4().hex
    table = sql.Identifier("news", name)
    with connect("castor_admin") as db:
        # The table is only visible within this transaction. Test the actual role
        # permissions independently of the reader's default read-only setting.
        with db.transaction(force_rollback=True):
            db.execute(sql.SQL("CREATE TABLE {} (body text, channels text[])").format(table))
            db.execute("SET LOCAL ROLE castor_app")
            insert = sql.SQL("INSERT INTO {} VALUES (%s, %s)").format(table)
            db.execute(insert, ("验证", ["all", "watch"]))
            db.execute(sql.SQL("UPDATE {} SET body = '本地验证'").format(table))
            db.execute("RESET ROLE")
            db.execute("SET LOCAL ROLE castor_reader")
            row = db.execute(sql.SQL("SELECT body, channels FROM {}").format(table)).fetchone()
            assert row == ("本地验证", ["all", "watch"])
            try:
                with db.transaction():
                    db.execute(insert, ("禁止写入", []))
            except psycopg.errors.InsufficientPrivilege:
                pass
            else:
                raise AssertionError("Reader could write into news")
        assert db.execute("SELECT to_regclass(%s)", ("news." + name,)).fetchone() == (None,)
    print("App insert/update and reader select OK, reader write denied, probe rolled back")
    records = pa.table({"body": [row[0]], "channels": [row[1]]})
    buf = io.BytesIO()
    pq.write_table(records, buf, compression="zstd")
    buf.seek(0)
    assert pq.ParquetFile(buf).read(use_threads=False).equals(records)
    print("Parquet Zstd round trip OK")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimizations to enable checks.")
    check_logins()
    engine = create_engine("postgresql+psycopg://", creator=lambda: connect("castor_reader"))
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT current_user")) == "castor_reader"
    engine.dispose()
    print("SQLAlchemy connection OK")
    check_access_and_parquet()
