"""SQLite access: connection, schema, transactions, change log."""

import contextlib
import json
import os
import sqlite3
from datetime import UTC, datetime

SCHEMA = os.path.join(os.path.dirname(__file__), "schema.sql")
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
