from alembic import context
from app.config import Settings
from app.storage import SQLStorage, metadata

store = SQLStorage(Settings().database_url, initialize=False)
with store.engine.connect() as connection:
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()
