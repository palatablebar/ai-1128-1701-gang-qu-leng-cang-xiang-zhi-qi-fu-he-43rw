import sqlite3
from contextlib import contextmanager
from pathlib import Path

VARIANCE_REGISTER_SCHEMA = '''
CREATE TABLE IF NOT EXISTS variance_releases (
    version INTEGER PRIMARY KEY,
    document TEXT UNIQUE NOT NULL,
    issued_at TEXT NOT NULL,
    operator TEXT NOT NULL,
    item_count INTEGER NOT NULL CHECK (item_count > 0),
    reduction_hours REAL NOT NULL CHECK (reduction_hours >= 0),
    reduction_amount REAL NOT NULL CHECK (reduction_amount >= 0),
    bill_source_sha256 TEXT NOT NULL,
    body TEXT NOT NULL
);
'''


class VarianceRegister:
    """滞期差异复核底稿签发登记：与调度台账共用 SQLite 文件、独立版本序列。"""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as database:
            database.execute(VARIANCE_REGISTER_SCHEMA)

    @contextmanager
    def connection(self):
        connection = sqlite3.connect(self.path, isolation_level=None, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def transaction(self):
        with self.connection() as database:
            database.execute('BEGIN IMMEDIATE')
            try:
                yield database
                database.commit()
            except BaseException:
                database.rollback()
                raise


def variance_version(database):
    return database.execute('SELECT COALESCE(MAX(version), 0) FROM variance_releases').fetchone()[0]
