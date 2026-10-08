"""Alembic environment.

Two things worth knowing:

* The URL comes from ``DATABASE_URL`` via the app's own Settings object, so
  there is one source of configuration and no connection string in git.
* Migrations run over psycopg (sync); the application runs over asyncpg
  (async). Alembic has no async requirement, and keeping the migration path
  synchronous makes failures far easier to read.
"""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from deciguard.config import get_settings

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def _sync_url() -> str:
    """Postgres URL in the driver form psycopg expects."""
    url = get_settings().database_url
    if url.startswith("postgresql+asyncpg://"):
        url = url.replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)
    elif url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


config.set_main_option("sqlalchemy.url", _sync_url())

# No ORM models: the schema is raw SQL in the version files, because the
# invariants (append-only grants, RLS, constraint triggers) have no ORM
# expression and must be read exactly as they will be executed.
target_metadata = None


def run_migrations_offline() -> None:
    context.configure(
        url=_sync_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
