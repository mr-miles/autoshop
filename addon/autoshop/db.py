"""SQLite access: connection, schema, transactions, change log."""

import contextlib
import json
import os
import shutil
import sqlite3
from datetime import UTC, datetime

SCHEMA = os.path.join(os.path.dirname(__file__), "schema.sql")
SCHEMA_VERSION = 7


# version -> SQL or callable(conn) that upgrades a database from (version - 1) to version
def _v2(conn):
    """Pack sizes recorded on lines, and what is needed in base units. Also removes order 32, which the first import
    recorded as placed although it never was: it was dated in the future."""
    for stmt in (
        "ALTER TABLE purchase_line ADD COLUMN unit_size REAL",
        "ALTER TABLE purchase_line ADD COLUMN pack_unit TEXT",
        "ALTER TABLE purchase_line ADD COLUMN units_per_pack REAL",
        "ALTER TABLE session_line ADD COLUMN needed_amount REAL",
        "ALTER TABLE session_line ADD COLUMN unit_size REAL",
        "ALTER TABLE session_line ADD COLUMN pack_unit TEXT",
        "ALTER TABLE session_line ADD COLUMN units_per_pack REAL",
        "ALTER TABLE suggestion ADD COLUMN needed_amount REAL",
    ):
        conn.execute(stmt)
    _delete_order_32(conn, [("import", "placed")])


def _v3(conn):
    """One-off: order 32 was saved through record_purchase with pack sizes missing, so 1 kg was
    counted as 1 g and due dates were wrong. It is removed so that it can be recorded again with
    the right sizes. The copy kept before the upgrade still holds it."""
    _delete_order_32(conn, [("receipt", "final")])


def _v4(conn):
    """One-off: order 32 was recorded again with the right sizes, but through record_purchase, so
    it is final and cannot take a missing item or a price change. Set it back to a placed order.
    Its lines and sizes are left exactly as they are."""
    p = conn.execute(
        "SELECT * FROM purchase WHERE id=32 AND source='receipt' AND state='final'"
    ).fetchone()
    if not p:  # a different database, or already done
        return
    conn.execute(
        "UPDATE purchase SET state='placed', source='order', final_total_p=NULL, "
        "version=version+1 WHERE id=32"
    )
    conn.execute(
        "UPDATE purchase_line SET final_price_p=NULL, result='as_ordered' WHERE purchase_id=32"
    )
    log(
        conn,
        actor="rules",
        phase="history",
        kind="reopened",
        record_type="purchase",
        record_id=32,
        before={"state": "final", "source": "receipt"},
        after={"state": "placed", "source": "order"},
    )


def _v5(conn):
    """One-off: order 32 is to be made again through an order session, so that what was suggested,
    removed and ordered is recorded properly. Remove the copy that was saved without a session,
    whether it is still final (from record_purchase) or already set back to placed."""
    _delete_order_32(conn, [("receipt", "final"), ("order", "placed")])


def _v6(conn):
    """Approval is gone: submit_order does the checking. A session left in the approved state is
    simply open again."""
    conn.execute(
        "UPDATE order_session SET state='open', approved_at=NULL, approved_total_p=NULL"
        " WHERE state='approved'"
    )


def _v7(conn):
    """Receipts carry their shop, total and date, and a session can start from one."""
    for table, col, decl in (
        ("receipt", "shop_id", "INTEGER REFERENCES shop(id)"),
        ("receipt", "total_p", "INTEGER"),
        ("receipt", "receipt_date", "TEXT"),
        ("order_session", "receipt_id", "INTEGER REFERENCES receipt(id)"),
    ):
        if col not in [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")  # noqa: S608
    conn.execute("DROP INDEX IF EXISTS one_live_session_per_shop")
    conn.execute(
        "CREATE UNIQUE INDEX one_live_session_per_shop ON order_session(shop_id) "
        "WHERE state IN ('open','approved') AND receipt_id IS NULL"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS one_live_session_per_receipt "
        "ON order_session(receipt_id) WHERE state='open' AND receipt_id IS NOT NULL"
    )


def _delete_order_32(conn, kinds):
    """Delete purchase 32 only if it is the wrong one, then recalculate. The wrong one has no
    session and one of the given (source, state) pairs."""
    from datetime import date

    from . import suggestions

    p = conn.execute("SELECT * FROM purchase WHERE id=32 AND session_id IS NULL").fetchone()
    if not p or (p["source"], p["state"]) not in kinds:  # a different database, or already done
        return
    items = [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT item_id FROM purchase_line WHERE purchase_id=32 AND item_id IS NOT NULL"
        )
    ]
    lines = conn.execute("SELECT count(*) FROM purchase_line WHERE purchase_id=32").fetchone()[0]
    conn.execute(
        "DELETE FROM missed_item WHERE after_purchase_id=32 OR purchase_line_id IN"
        " (SELECT id FROM purchase_line WHERE purchase_id=32)"
    )
    conn.execute("UPDATE receipt SET for_purchase_id=NULL WHERE for_purchase_id=32")
    conn.execute("DELETE FROM purchase_line WHERE purchase_id=32")
    conn.execute("DELETE FROM purchase WHERE id=32")
    log(
        conn,
        actor="rules",
        phase="history",
        kind="deleted",
        record_type="purchase",
        record_id=32,
        before={
            "state": p["state"],
            "source": p["source"],
            "shop_order_no": p["shop_order_no"],
            "bought_on": p["bought_on"],
            "lines": lines,
        },
    )
    today = date.today()
    for item_id in items:  # frequencies had counted its lines
        suggestions.recalculate_frequency(conn, item_id, today)
    suggestions.refresh(conn, today)


MIGRATIONS: dict = {2: _v2, 3: _v3, 4: _v4, 5: _v5, 6: _v6, 7: _v7}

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


def check_date(value, what="date"):
    """A real YYYY-MM-DD date, or a clear 400 in place of a crash."""
    from datetime import date

    try:
        if not isinstance(value, str) or len(value) != 10:
            raise ValueError
        return date.fromisoformat(value)
    except ValueError:
        raise ApiError(400, "invalid_date", f"{what} must be a date as YYYY-MM-DD.") from None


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
