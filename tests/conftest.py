import os
import pytest
from app.storage import SQLStorage, metadata


@pytest.fixture
def store(tmp_path):
    # TEST_DATABASE_URL must point to a disposable database: each test clears all its tables.
    url = os.getenv("TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'test.db'}"
    db = SQLStorage(url)
    if os.getenv("TEST_DATABASE_URL"):
        with db.transaction() as conn:
            for table in reversed(metadata.sorted_tables):
                conn.execute(table.delete())
    yield db
    db.engine.dispose()
