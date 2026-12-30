import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest


def confirm(db, trade):
    return db.execute(
        "UPDATE trades SET status='confirmed' WHERE id=? AND status='pending'", (trade,)
    ).rowcount


def stock(db):
    return db.execute("SELECT available,reserved FROM items ORDER BY id").fetchall()


def test_concurrent_reservations(db, db_path):
    gate = Barrier(2, timeout=5)

    def reserve(trade):
        with closing(sqlite3.connect(db_path, autocommit=True)) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            gate.wait()
            try:
                assert confirm(conn, trade) == 1
            except sqlite3.IntegrityError as error:
                return str(error)
            return "confirmed"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(reserve, "xy")) == ["confirmed", "invalid_line"]
    assert stock(db)[1] == (0, 1)
    assert db.execute(
        "SELECT count(*) FROM trades WHERE status='confirmed'"
    ).fetchone() == (1,)


def test_out_of_stock_preserves_other_side(db):
    confirm(db, "y")
    with pytest.raises(sqlite3.IntegrityError, match="invalid_line"):
        confirm(db, "x")
    assert stock(db) == [(1, 0), (0, 1)]
    assert db.execute("SELECT status FROM trades WHERE id='x'").fetchone() == (
        "pending",
    )


def test_swap_once(db):
    assert confirm(db, "x") == 1
    assert confirm(db, "x") == 0
    assert stock(db) == [(0, 1), (0, 1)]


@pytest.mark.parametrize(
    "sql,error",
    [
        (
            "UPDATE memberships SET status='suspended' WHERE group_id='g' AND uid='a'",
            "meeting_or_membership",
        ),
        ("UPDATE meetings SET revision=2 WHERE id='g'", "meeting_or_membership"),
        ("UPDATE trades SET revision=2 WHERE id='x'", "revision"),
        ("UPDATE trades SET accepted_b=NULL WHERE id='x'", "revision"),
    ],
    ids=["suspended", "rescheduled", "stale", "missing"],
)
def test_invalid_trade_does_not_block_other_group(db, sql, error):
    db.execute(sql)
    with pytest.raises(sqlite3.IntegrityError, match=error):
        confirm(db, "x")
    assert stock(db) == [(1, 0), (1, 0)]
    assert confirm(db, "y") == 1


def test_album_capacity(db):
    insert = "INSERT INTO photo_slots(owner,slot,expires_at) VALUES ('a',?,999)"
    db.executemany(insert, [(i,) for i in range(1, 21)])
    for slot, error in [(20, "UNIQUE"), (21, "CHECK")]:
        with pytest.raises(sqlite3.IntegrityError, match=error):
            db.execute(insert, (slot,))
