from contextlib import contextmanager
import sqlite3


def connect_database(path):
    connection = sqlite3.connect(path, timeout=10, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys = ON')
    return connection


@contextmanager
def atomic_write(connection):
    if connection.in_transaction:
        connection.execute('SAVEPOINT workbench_write')
        try:
            yield
        except BaseException:
            connection.execute('ROLLBACK TO workbench_write')
            raise
        finally:
            connection.execute('RELEASE workbench_write')
        return

    connection.execute('BEGIN IMMEDIATE')
    try:
        yield
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
