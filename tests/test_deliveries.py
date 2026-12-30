from concurrent.futures import ThreadPoolExecutor

import pytest

LIST = "/meetings/g/my-list"
MARK = "/trades/x/deliveries"
DATA = {
    "operation_id": "op1",
    "revision": 1,
    "meeting_revision": 1,
    "item_id": "p",
    "direction": "give",
    "previous": 0,
    "total": 1,
}


@pytest.fixture
def reserved(db):
    db.execute("UPDATE items SET available=2 WHERE id='p'")
    db.execute("UPDATE trade_lines SET quantity=2 WHERE trade_id='x' AND item_id='p'")
    db.execute("UPDATE trades SET status='confirmed' WHERE id='x'")
    return db


def balance(db):
    return db.execute("SELECT available,reserved,delivered FROM items WHERE id='p'").fetchone()


def test_private_snapshot(api, reserved):
    data = api("a", "GET", LIST)
    assert "no-store" in data.headers["cache-control"]
    assert {line["direction"] for line in data.json()["lines"]} == {"give", "receive"}
    assert all(line["alias"] == "Bea" for line in data.json()["lines"])
    assert set(data.json()["lines"][0]) == {
        "trade_id", "revision", "status", "item_id", "name", "unit", "quantity",
        "delivered", "received", "mismatch", "alias", "direction",
    }
    for uid in ("root", "c"):
        assert api(uid, "GET", LIST).status_code == 404
        assert api(uid, "POST", MARK, DATA).status_code == 409


def test_pending(api, db):
    assert api("a", "GET", LIST).status_code == 404
    assert api("a", "POST", MARK, DATA).status_code == 409


def test_concurrent_replay(api, reserved):
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(lambda _: api("a", "POST", MARK, DATA), range(2))
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert first.json()["status"] == "partial"
    assert balance(reserved) == (0, 1, 1)
    assert api("a", "POST", MARK, DATA | {"total": 2}).status_code == 409
    assert api("a", "POST", MARK, DATA | {"operation_id": "other"}).status_code == 409
    assert reserved.execute("SELECT count(*) FROM operations").fetchone() == (1,)


def test_receipt_and_completion(api, reserved):
    assert api("b", "POST", MARK, DATA | {"direction": "receive"}).json()["mismatch"] == 1
    assert balance(reserved) == (0, 2, 0)
    assert api("a", "POST", MARK, DATA).json()["mismatch"] == 0
    assert api("a", "POST", MARK, DATA | {"previous": 1, "total": 2, "operation_id": "op2"}).json()["status"] == "partial"
    assert api("b", "POST", MARK, DATA | {"item_id": "m", "operation_id": "op3"}).json()["status"] == "completed"
    receipt = DATA | {"direction": "receive", "previous": 1, "total": 2, "operation_id": "op4"}
    assert api("b", "POST", MARK, receipt).json()["mismatch"] == 0
    assert balance(reserved) == (0, 0, 2)
    assert reserved.execute("SELECT status FROM items WHERE id='p'").fetchone() == ("archived",)


@pytest.mark.parametrize("change", [
    "UPDATE memberships SET status='revoked' WHERE uid='a' AND group_id='g'",
    "UPDATE profiles SET active=0 WHERE uid='b'",
    "UPDATE meetings SET revision=2 WHERE id='g'",
    "UPDATE trades SET status='cancelled' WHERE id='x'",
])
def test_conflict(api, reserved, change):
    assert api("a", "POST", MARK, DATA).status_code == 200
    reserved.execute(change)
    expected = 403 if "revoked" in change else 409
    assert api("a", "GET", LIST).status_code == 404
    assert api("a", "POST", MARK, DATA).status_code == expected
    next_mark = DATA | {"operation_id": "other", "previous": 1, "total": 2}
    assert api("a", "POST", MARK, next_mark).status_code == expected
    assert balance(reserved)[2] == 1


@pytest.mark.parametrize("patch", [
    {"revision": 2}, {"meeting_revision": 2}, {"total": 3}, {"direction": "receive"}, {"item_id": "m"},
])
def test_wrong_line(api, reserved, patch):
    assert api("a", "POST", MARK, DATA | patch).status_code == 409
    assert balance(reserved) == (0, 2, 0)
