import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest

from api.chat import purge
from api.local import SQLiteDB

CHAT = "/trades/x/messages"
NOTICE = "/me/notifications"
MESSAGE = {"request_key": "key-1", "body": "Llevo el gajo con raíz"}


def test_chat_privacy_and_inbox(api):
    sent = api("a", "POST", CHAT, MESSAGE)
    assert sent.status_code == 200
    for uid in ("root", "c"):
        assert api(uid, "GET", CHAT).status_code == 404
        assert api(uid, "POST", CHAT, MESSAGE).status_code == 404
    response = api("b", "GET", CHAT)
    assert "no-store" in response.headers["cache-control"]
    data = response.json()
    assert data["messages"] == [sent.json() | {"mine": 0, "body": MESSAGE["body"]}]
    assert data["expires_at"] > data["server_time"]
    assert api("a", "GET", CHAT).json()["messages"][0]["mine"] == 1
    assert not api("a", "GET", NOTICE).json()
    alerts = api("b", "GET", NOTICE + "?unread=true")
    assert MESSAGE["body"] not in alerts.text
    (alert,) = alerts.json()
    assert alert["kind"] == "chat.message" and alert["ref"] == "x"
    path = NOTICE + "/" + alert["event_id"] + "/read"
    assert api("a", "PUT", path).status_code == 404
    read = api("b", "PUT", path).json()
    assert read["read_at"] == api("b", "PUT", path).json()["read_at"]
    assert not api("b", "GET", NOTICE + "?unread=true").json()


def test_concurrent_retry(api, db):
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(lambda _: api("a", "POST", CHAT, MESSAGE), range(2))
    assert first.status_code == 200 and first.json() == second.json()
    assert db.execute("SELECT count(*) FROM messages").fetchone() == (1,)
    assert db.execute("SELECT count(*) FROM notifications").fetchone() == (1,)
    assert api("a", "POST", CHAT, MESSAGE | {"body": "distinto"}).status_code == 409


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE trades SET status='rejected' WHERE id='x'",
        "UPDATE trades SET status='cancelled' WHERE id='x'",
        "UPDATE memberships SET status='revoked' WHERE uid='b' AND group_id='g'",
        "UPDATE profiles SET active=0 WHERE uid='b'",
        "UPDATE trades SET chat_until=unixepoch() WHERE id='x'",
        "UPDATE meetings SET starts=1,ends=unixepoch()-172800 WHERE id='g'",
    ],
)
def test_closed_even_before_cleanup(api, db, change):
    assert api("a", "POST", CHAT, MESSAGE).status_code == 200
    db.execute(change)
    assert api("a", "GET", CHAT).status_code == 404
    assert api("a", "POST", CHAT, MESSAGE).status_code == 404
    assert db.execute("SELECT count(*) FROM messages").fetchone() == (1,)


def test_block_keeps_stock(api, db):
    db.execute("UPDATE trades SET status='confirmed' WHERE id='x'")
    assert api("c", "PUT", "/trades/x/block").status_code == 404
    assert api("b", "PUT", "/trades/x/block").status_code == 200
    assert api("a", "POST", CHAT, MESSAGE).status_code == 404
    assert api("b", "POST", CHAT, MESSAGE).status_code == 404
    assert db.execute("SELECT sum(reserved) FROM items").fetchone() == (2,)
    assert api("a", "POST", "/trades/y/messages", MESSAGE).status_code == 200


def test_page_and_cleanup(api, db, db_path):
    db.executemany(
        "INSERT INTO messages(id,trade_id,author,body,sent_at) VALUES(?,'x','a','ok',1)",
        [(str(i),) for i in range(502)],
    )
    assert api("a", "POST", "/trades/y/messages", MESSAGE).status_code == 200
    page = api("b", "GET", CHAT).json()
    assert page["before"] == "452" and len(page["messages"]) == 50
    assert api("b", "GET", CHAT + "?before=452").json()["messages"][-1]["id"] == "451"
    db.execute("UPDATE trades SET chat_until=1 WHERE id='x'")
    assert asyncio.run(purge(SQLiteDB(db_path))) == 502
    assert asyncio.run(purge(SQLiteDB(db_path))) == 0
    assert db.execute("SELECT trade_id FROM messages").fetchall() == [("y",)]
    assert db.execute(
        "SELECT count(*) FROM trade_lines WHERE trade_id='x'"
    ).fetchone() == (2,)


def test_validation_and_throttle(api, db):
    for body in ["   ", "a" * 301, "bad\x00text"]:
        assert api("a", "POST", CHAT, MESSAGE | {"body": body}).status_code == 422
    assert api("a", "POST", CHAT, MESSAGE | {"file": "test"}).status_code == 422
    assert api("a", "POST", CHAT, MESSAGE).status_code == 200
    db.executemany(
        "INSERT INTO messages(id,trade_id,author,body,sent_at) VALUES(?,'x','a','ok',unixepoch())",
        [(str(i),) for i in range(9)],
    )
    assert api("a", "POST", CHAT, MESSAGE | {"request_key": "key-2"}).status_code == 429
    assert api("a", "POST", CHAT, MESSAGE).status_code == 200
    assert api("b", "POST", CHAT, MESSAGE).status_code == 200


def test_reciprocal_block(api):
    path = "/trades/x/block"
    for uid in ("a", "b"):
        assert api(uid, "PUT", path).status_code == 200
    assert api("a", "DELETE", path).status_code == 200
    assert api("a", "GET", CHAT).status_code == 404
    assert api("b", "DELETE", path).status_code == 200
    assert api("a", "GET", CHAT).status_code == 200


def test_completed_trade_after_meeting(api, db):
    db.execute(
        "UPDATE meetings SET starts=1,ends=unixepoch()-100,status='closed' WHERE id='g'"
    )
    db.execute("UPDATE trades SET status='completed' WHERE id='x'")
    data = api("b", "GET", CHAT).json()
    assert 172695 <= data["expires_at"] - data["server_time"] <= 172700
    assert api("a", "POST", CHAT, MESSAGE).status_code == 200
