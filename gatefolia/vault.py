from contextlib import closing, contextmanager
import sqlite3

from .vault_schema import DDL


class Vault:
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(DDL)

    def connect(self):
        connection = sqlite3.connect(self.path, timeout=2)
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def transaction(self):
        with closing(self.connect()) as connection, connection:
            yield connection
