import asyncio
from datetime import datetime
from time import time

import pytest

from api.calendar import BA, Event, expire, series
from api.local import SQLiteDB

BASE = "/groups/g/meetings/g"
NOW = int(time())
MOVE = {
    "revision": 1,
    "starts": NOW + 9000,
    "ends": NOW + 9900,
    "reconfirm_by": NOW + 7200,
}


def stamp(year, month, day):
    return int(datetime(year, month, day, 11, 30, tzinfo=BA).timestamp())


@pytest.mark.parametrize(
    "rule,first,expected",
    [
        ("last_sunday", (2030, 12, 29), [(2030, 12, 29), (2031, 1, 26), (2031, 2, 23)]),
        (
            "second_saturday",
            (2032, 1, 10),
            [(2032, 1, 10), (2032, 2, 14), (2032, 3, 13)],
        ),
    ],
)
def test_calendar_rules(rule, first, expected):
    start = stamp(*first)
    assert series(
        Event(place="Plaza", starts=start, ends=start + 3600, months=3), rule
    ) == [stamp(*day) for day in expected]


def test_publication(api):
    data = {"zone": "Lánus", "name": "Verde", "recurrence": "last_sunday"}
    assert api("a", "POST", "/groups", data).status_code == 403
    group = api("root", "POST", "/groups", data).json()["id"]
    path = f"/groups/{group}/meetings"
    start = stamp(2030, 12, 29)
    body = {"place": "Plaza", "starts": start, "ends": start + 1800, "months": 3}
    response = api("root", "POST", path, body)
    assert response.status_code == 201
    rows = response.json()
    assert len(rows) == 3
    assert api("root", "POST", path, body).status_code == 409
    assert len(api("root", "GET", f"/groups/{group}/calendar").json()["meetings"]) == 3
    public = "/meetings?zone=LANUS"
    assert api("a", "GET", public).json() == []
    url = path + "/" + rows[0]["id"]
    assert api("root", "POST", url + "/publish", {"revision": 1}).status_code == 200
    assert api("a", "GET", public).json()[0]["status"] == "tentative"
    assert api("root", "POST", url + "/confirm", {"revision": 2}).status_code == 200
    assert api("a", "GET", public).json()[0]["status"] == "confirmed"


def test_group_scope(api, db):
    db.execute("UPDATE memberships SET role='organizer' WHERE group_id='g' AND uid='a'")
    assert api("a", "GET", "/groups/h/calendar").status_code == 403
    assert api("a", "GET", "/groups/g/calendar").status_code == 200
    assert api("a", "POST", BASE + "/reschedule", MOVE).status_code == 200
    assert api("a", "POST", BASE + "/reschedule", MOVE).status_code == 409
    assert api("b", "POST", BASE + "/cancel", {"revision": 2}).status_code == 403
    assert (
        api(
            "root",
            "POST",
            "/groups/external/meetings",
            {"place": "Plaza", "starts": NOW + 5000, "ends": NOW + 6000},
        ).status_code
        == 422
    )


def reserve(db):
    db.execute("UPDATE trades SET status='confirmed' WHERE id='x'")


def test_move_keeps_stock(api, db):
    reserve(db)
    db.execute("UPDATE trades SET chat_until=1 WHERE id='x'")
    old = db.execute("SELECT starts FROM meetings WHERE id='g'").fetchone()[0]
    assert (
        api("root", "POST", BASE + "/reschedule", MOVE).json()["previous_start"] == old
    )
    assert db.execute(
        "SELECT count(*) FROM notifications WHERE kind='meeting.rescheduled'"
    ).fetchone() == (2,)
    assert api("c", "GET", "/me/reconfirmations").json() == []
    assert api("a", "GET", "/me/reconfirmations").json()[0]["revision"] == 2
    path = "/trades/x/reconfirm"
    reply = {"revision": 2, "accept": True}
    assert api("c", "POST", path, reply).status_code == 409
    assert api("a", "POST", path, reply).json()["meeting_revision"] == 1
    assert api("b", "POST", path, reply).json()["meeting_revision"] == 2
    assert db.execute("SELECT chat_until FROM trades WHERE id='x'").fetchone() == (1,)
    assert db.execute("SELECT sum(reserved) FROM items").fetchone() == (2,)


@pytest.mark.parametrize("action", ["cancel", "expire", "decline"])
def test_release_partial_once(api, db, db_path, action):
    reserve(db)
    db.execute("UPDATE trade_lines SET delivered=1 WHERE trade_id='x' AND item_id='p'")
    db.execute("UPDATE items SET reserved=0,delivered=1 WHERE id='p'")
    db.execute("UPDATE trades SET status='partial' WHERE id='x'")
    assert api("root", "POST", BASE + "/reschedule", MOVE).status_code == 200
    if action == "cancel":
        assert api("root", "POST", BASE + "/cancel", {"revision": 2}).status_code == 200
        assert api("root", "POST", BASE + "/cancel", {"revision": 2}).status_code == 409
    elif action == "expire":
        db.execute("UPDATE meetings SET reconfirm_by=1 WHERE id='g'")
        for _ in range(2):
            asyncio.run(expire(SQLiteDB(db_path)))
    else:
        assert (
            api(
                "a", "POST", "/trades/x/reconfirm", {"revision": 2, "accept": False}
            ).json()["status"]
            == "cancelled"
        )
    assert db.execute(
        "SELECT available,reserved,delivered FROM items ORDER BY id"
    ).fetchall() == [(1, 0, 0), (0, 0, 1)]
