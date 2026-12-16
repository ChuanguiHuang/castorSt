"""Local castorSt environment setup. No news ingestion or business tables."""

import argparse
import os
from pathlib import Path
import secrets

import psycopg
from dotenv import dotenv_values
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
SECRETS = ROOT / ".secrets"
ROLES = ("castor_admin", "castor_app", "castor_reader")


def prepare():
    os.umask(0o077)
    cli = ROOT / ".venv/bin/castor_st"
    if not cli.exists() and not cli.is_symlink():
        cli.symlink_to("../../bin/castor_st")
    if not (ROOT / ".env").exists():
        with (ROOT / ".env").open("x") as config:
            config.write((ROOT / ".env.example").read_text())
    SECRETS.mkdir(mode=0o700, exist_ok=True)
    present = [(SECRETS / role).exists() for role in ROLES]
    if any(present) and not all(present):
        raise SystemExit("Incomplete .secrets directory. Restore missing credentials first.")
    if not any(present):
        for role in ROLES:
            with (SECRETS / role).open("x") as handle:
                handle.write(secrets.token_hex(32) + "\n")
    print("Project configuration and credentials are present.")


def connection_params(role):
    if role not in ROLES:
        raise ValueError("Unknown project role")
    if role in ("castor_app", "castor_reader") and os.getenv("CASTOR_IN_COMPOSE") == "1":
        return dict(host="postgres", port=5432, dbname="castor_st", user=role,
                    password=(Path("/run/secrets") / role).read_text().strip(), connect_timeout=5)
    port = os.environ.get("CASTOR_DB_PORT") or dotenv_values(ROOT / ".env")["CASTOR_DB_PORT"]
    return dict(
        host="127.0.0.1", hostaddr="127.0.0.1", port=int(port), dbname="castor_st",
        user=role, password=(SECRETS / role).read_text().strip(), connect_timeout=5,
    )


def connect(role):
    return psycopg.connect(**connection_params(role))


def initialize():
    with connect("castor_admin") as db:
        for role in ROLES[1:]:
            if not db.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone():
                password = (SECRETS / role).read_bytes().strip()
                verifier = db.pgconn.encrypt_password(password, role.encode(), b"scram-sha-256")
                db.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(verifier.decode())))
        db.execute("REVOKE ALL ON DATABASE castor_st FROM PUBLIC")
        db.execute("GRANT CONNECT ON DATABASE castor_st TO castor_app, castor_reader")
        db.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        db.execute("CREATE SCHEMA IF NOT EXISTS news AUTHORIZATION castor_admin")
        db.execute("CREATE SCHEMA IF NOT EXISTS system AUTHORIZATION castor_admin")
        db.execute("GRANT USAGE ON SCHEMA news, system TO castor_app")
        db.execute("GRANT USAGE ON SCHEMA news TO castor_reader")
        db.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA news, system "
                   "GRANT SELECT, INSERT, UPDATE ON TABLES TO castor_app")
        db.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA news, system "
                   "GRANT USAGE ON SEQUENCES TO castor_app")
        db.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA news GRANT SELECT ON TABLES TO castor_reader")
        db.execute("ALTER ROLE castor_reader IN DATABASE castor_st SET default_transaction_read_only = on")
    print("Project roles, empty schemas and default privileges configured.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["prepare", "init"])
    args = parser.parse_args()
    if args.action == "prepare":
        prepare()
    else:
        initialize()
