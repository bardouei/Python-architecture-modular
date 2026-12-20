"""Alembic runs on the connection owned by the catalog CLI."""

from alembic import context

context.configure(
    connection=context.config.attributes["connection"], version_table="catalog_versions"
)
with context.begin_transaction():
    context.run_migrations()
