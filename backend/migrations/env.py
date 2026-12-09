from alembic import context

from tendr.db import engine
from tendr.office_schema import metadata

with engine("MIGRATION_DATABASE_URL").connect() as connection:
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()
