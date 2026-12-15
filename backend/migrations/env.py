"""Migrate the local project database using the existing admin credential."""

from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from scripts.local_db import connect


engine = create_engine("postgresql+psycopg://", poolclass=NullPool,
                       creator=lambda: connect("castor_admin"))
with engine.begin() as connection:
    connection.exec_driver_sql("SET LOCAL lock_timeout = '10s'")
    connection.exec_driver_sql("SELECT pg_advisory_xact_lock(hashtext('castor_st.migrations'))")
    context.configure(connection=connection, version_table_schema="public")
    context.run_migrations()
    print("castor_st schema:", context.get_context().get_current_revision())
