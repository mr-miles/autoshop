"""SQLite access: connection, schema, transactions, change log."""

import contextlib
import json
import os
import shutil
import sqlite3
from datetime import UTC, datetime

SCHEMA = os.path.join(os.path.dirname(__file__), "schema.sql")
SCHEMA_VERSION = 1
# version -> SQL or callable(conn) that upgrades a database from (version - 1) to version
MIGRATIONS: dict = {}
SHOPS = [
    ("Sainsbury's", "online"),
    ("Riverford", "online"),
    ("BuyWholeFoodsOnline", "online"),
    ("In person", "in_person"),
]


class ApiError(Exception):
    def __init__(self, status, code, message, details=None):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details or {}

    def body(self):
        return {"error": {"code": self.code, "message": self.message, "details": self.details}}


def now():
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path=":memory:"):
    conn = sqlite3.connect(
        path, isolation_level=None, check_same_thread=False
    )  # we manage transactions ourselves
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    have = conn.execute("SELECT count(*) FROM sqlite_master WHERE name='shop'").fetchone()[0]
    if not have:
        with open(SCHEMA) as f:
            conn.executescript(f.read())
        for name, kind in SHOPS:
            conn.execute("INSERT INTO shop(name, kind) VALUES (?,?)", (name, kind))
        conn.execute("INSERT INTO setting VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
    return conn


@contextlib.contextmanager
def tx(conn):
    """All-or-nothing block. Nested use joins the outer transaction."""
    if conn.in_transaction:
        yield
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def log(
    conn,
    *,
    actor,
    kind,
    record_type,
    record_id,
    before=None,
    after=None,
    phase="list",
    session_id=None,
    person_id=None,
    undoes_id=None,
):
    cur = conn.execute(
        "INSERT INTO change_log(at,actor,person_id,phase,session_id,kind,record_type,record_id,"
        "before_json,after_json,undoes_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            now(),
            actor,
            person_id,
            phase,
            session_id,
            kind,
            record_type,
            record_id,
            json.dumps(before) if before is not None else None,
            json.dumps(after) if after is not None else None,
            undoes_id,
        ),
    )
    return cur.lastrowid


class MigrationError(Exception):
    pass


def schema_version(conn):
    row = conn.execute("SELECT value FROM setting WHERE key='schema_version'").fetchone()
    return int(row[0]) if row else 1


def migrate(path, target=None, migrations=None):
    """QUAL-6: copy the database, upgrade it, and go back to the copy if anything fails.

    The copy is kept beside the database as '<path>.before-v<old>'.
    """
    target = target or SCHEMA_VERSION
    migrations = MIGRATIONS if migrations is None else migrations
    if path == ":memory:" or not os.path.exists(path):
        return False
    conn = connect(path)
    try:
        old = schema_version(conn)
        if old == target:
            return False
        if old > target:
            raise MigrationError(
                f"The database is version {old}; this app only knows up to {target}."
            )
        backup = f"{path}.before-v{old}"
        dest = sqlite3.connect(backup)
        conn.backup(dest)  # a consistent copy, safe while the file is open
        dest.close()
        try:
            with tx(conn):
                for v in range(old + 1, target + 1):
                    step = migrations[v]
                    if callable(step):
                        step(conn)
                    else:
                        for stmt in step.split(";\n"):
                            if stmt.strip():
                                conn.execute(stmt)
                    conn.execute(
                        "INSERT INTO setting VALUES ('schema_version', ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (str(v),),
                    )
        except Exception as e:
            conn.close()
            for suffix in ("-wal", "-shm"):
                if os.path.exists(path + suffix):
                    os.remove(path + suffix)
            shutil.copyfile(backup, path)
            raise MigrationError(f"Upgrade failed and the earlier data was restored: {e}") from e
        return True
    finally:
        conn.close()
