from concurrent.futures import ThreadPoolExecutor

import pytest

REQUEST = {"meeting_id": "g", "item_id": "p", "quantity": 1, "request_key": "one"}
POT = {"item_id": "m", "quantity": 1}
CUT = {"item_id": "p", "quantity": 1}


def start(api, user="b", meeting="g"):
    result = api(user, "POST", "/trades", REQUEST | {"meeting_id": meeting})
    assert result.status_code == 200, result.text
    return "/trades/" + result.json()["id"]


def proposal(api, url, lines, revision=1, kind="swap"):
    return api(
        "a",
        "PUT",
        url + "/proposal",
        {"kind": kind, "lines": lines, "revision": revision},
    )


def accept(api, user, url, revision=2):
    return api(user, "POST", url + "/accept", {"revision": revision})


def stock(db):
    return db.execute("SELECT available,reserved FROM items ORDER BY id").fetchall()


def test_interest_retry_and_privacy(api, db):
    url = start(api)
    assert start(api) == url
    assert db.execute(
        "SELECT count(*) FROM notifications WHERE kind='trade.requested'"
    ).fetchone() == (1,)
    assert api("b", "POST", "/trades", REQUEST | {"quantity": 2}).status_code == 409
    assert api("a", "POST", "/trades", REQUEST).status_code == 409
    assert api("c", "POST", "/trades", REQUEST).status_code == 409
    assert api("b", "GET", url).json()["lines"][0]["outgoing"] == 0
    assert api("a", "GET", url + "/album").json()[0]["id"] == "m"
    assert api("root", "GET", url).status_code == 404
    assert api("c", "GET", url + "/album").json() == []
    assert api("c", "POST", url + "/cancel", {"revision": 1}).status_code == 409
    assert accept(api, "a", url, 1).status_code == 409
    assert stock(db) == [(1, 0), (1, 0)]


def test_edit_resets_acceptance_and_aggregates(api, db):
    db.execute("UPDATE items SET available=10 WHERE id='p'")
    url = start(api)
    assert proposal(api, url, [CUT, POT]).status_code == 200
    assert accept(api, "b", url).status_code == 200
    assert stock(db) == [(1, 0), (10, 0)]
    assert proposal(api, url, [CUT, CUT, POT], 2).json()["accepted_a"] is None
    assert accept(api, "a", url, 2).status_code == 409
    assert accept(api, "a", url, 3).json()["status"] == "negotiating"
    assert accept(api, "b", url, 3).json()["status"] == "confirmed"
    assert stock(db) == [(0, 1), (8, 2)]
    assert accept(api, "b", url, 3).status_code == 409
    assert proposal(api, url, [CUT, POT], 3).status_code == 409
    assert (
        api("a", "POST", url + "/cancel", {"revision": 3}).json()["status"]
        == "cancelled"
    )
    assert api("a", "POST", url + "/cancel", {"revision": 3}).status_code == 409
    assert stock(db) == [(1, 0), (10, 0)]


def test_invalid_proposal_preserves_original(api, db):
    url = start(api)
    for lines in [
        [CUT],
        [CUT, CUT, POT],
        [CUT, POT, {"item_id": "unknown", "quantity": 1}],
    ]:
        assert proposal(api, url, lines).status_code == 409
    assert api("a", "GET", url).json()["revision"] == 1
    assert (
        api("a", "POST", url + "/cancel", {"revision": 1}).json()["status"]
        == "rejected"
    )
    assert stock(db) == [(1, 0), (1, 0)]


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE memberships SET status='suspended' WHERE uid='a' AND group_id='g'",
        "UPDATE profiles SET active=0 WHERE uid='b'",
        "UPDATE items SET version=version+1 WHERE id='p'",
        "UPDATE item_groups SET hidden=1 WHERE item_id='m'",
        "INSERT INTO blocks VALUES('a','b')",
        "UPDATE meetings SET status='cancelled' WHERE id='g'",
    ],
)
def test_recheck_before_reserving(api, db, change):
    url = start(api)
    assert proposal(api, url, [POT, CUT]).status_code == 200
    assert accept(api, "b", url).status_code == 200
    db.execute(change)
    assert accept(api, "a", url).status_code == 409
    assert stock(db) == [(1, 0), (1, 0)]


def test_concurrent_gifts_in_different_groups(api, db):
    urls = [start(api), start(api, "c", "h")]
    for user, url in zip(["b", "c"], urls, strict=True):
        assert proposal(api, url, [CUT], kind="gift").status_code == 200
        assert accept(api, user, url).status_code == 200
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(
            pool.map(lambda url: accept(api, "a", url).status_code, urls)
        ) == [200, 409]
    assert stock(db) == [(1, 0), (0, 1)]
    assert sorted(api("a", "GET", url).json()["status"] for url in urls) == [
        "confirmed",
        "negotiating",
    ]
