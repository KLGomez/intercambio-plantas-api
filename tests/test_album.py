import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from api.access import Access
from api.cleanup import cleanup
from api.http import create_app
from api.local import SQLiteDB, SQLiteReader

DATA = b"RIFF0000WEBPmock"
PUBLIC = "/v1/public/groups/g/items"
PRIVATE = "/v1/groups/g/items"


class Store:
    def __init__(self):
        self.files = {}

    def save(self, key, data):
        if data != DATA:
            raise HTTPException(422)
        self.files[key] = data

    def read(self, key):
        return self.files[key]

    def thumbnail(self, key):
        return self.files[key][:4]

    def remove(self, key):
        self.files.pop(key, None)


@pytest.fixture
def client(db, db_path, signing):
    auth, headers = signing
    db.execute("UPDATE memberships SET role='organizer' WHERE uid='b'")
    app = create_app(
        lambda _: SQLiteReader(db_path),
        access=lambda _: Access(SQLiteDB(db_path), auth),
        photos=Store(),
    )
    with TestClient(app) as web:

        def call(uid, method, path, **kwargs):
            extra = {"Content-Type": "image/webp"} if "content" in kwargs else {}
            return web.request(
                method, path, headers=(headers(uid) if uid else {}) | extra, **kwargs
            )

        yield call


def upload(client):
    return client("a", "POST", "/v1/me/photos", content=DATA)


def submit(client, photo, **changes):
    data = {
        "upload_id": photo,
        "name": "Orégano",
        "botanical": "Origanum",
        "category": "seeds",
        "unit": "sobre",
        "quantity": 3,
        "groups": ["g", "h"],
        "public": True,
    }
    return client("a", "POST", "/v1/me/album", json=data | changes)


def publish(client):
    key = upload(client).json()["upload_id"]
    assert submit(client, key).json()["id"] == key
    return key


def test_public_review(client, db):
    key = publish(client)
    url = PUBLIC + "/" + key + "/thumbnail"
    assert client(None, "GET", url).status_code == 404
    assert client(None, "GET", PUBLIC).json()["items"] == []
    assert client("c", "GET", PRIVATE + "/" + key + "/photo").status_code == 404
    assert client("b", "GET", PRIVATE + "/" + key + "/photo").content == DATA
    review = PRIVATE + "/" + key + "/review"
    body = {"decision": "approve", "revision": 1}
    assert client("a", "PATCH", review, json=body).status_code == 409
    assert client("b", "PATCH", review, json=body).status_code == 200
    assert client(None, "GET", url).content == DATA[:4]
    rows = client(None, "GET", PUBLIC, params={"q": "SEMILLAS, de... oregano"}).json()[
        "items"
    ]
    assert rows == [
        {"name": "Orégano", "category": "seeds", "zone": "Sur", "photo": key}
    ]
    assert client(None, "GET", PUBLIC + "?q=origanum").json()["items"] == []
    assert client(None, "GET", PUBLIC.replace("/g/", "/h/")).json()["items"] == []
    db.execute(
        "UPDATE memberships SET status='suspended' WHERE uid='a' AND group_id='g'"
    )
    assert client(None, "GET", url).status_code == 404
    assert client("b", "GET", PRIVATE + "/" + key + "/photo").status_code == 404


def test_inventory_and_archive(client, db):
    key = publish(client)
    assert submit(client, key).status_code == 200
    assert client("a", "GET", "/v1/me/album").json()["used"] == 1
    db.execute("UPDATE items SET available=1,reserved=2 WHERE id=?", (key,))
    for group in ["g", "h"]:
        assert (
            client("a", "GET", f"/v1/groups/{group}/items").json()["items"][0][
                "available"
            ]
            == 1
        )
    url = "/v1/me/album/" + key
    assert (
        client(
            "a", "PATCH", url, json={"status": "archived", "revision": 1}
        ).status_code
        == 409
    )
    assert (
        client("a", "PATCH", url, json={"status": "paused", "revision": 1}).status_code
        == 200
    )
    assert not client("b", "GET", PRIVATE).json()["items"]
    db.execute("UPDATE items SET available=0,reserved=0,delivered=3 WHERE id=?", (key,))
    assert client("a", "GET", "/v1/me/album").json()["used"] == 0
    assert db.execute("SELECT asset_id FROM media_cleanup").fetchall() == [(key,)]


def test_invalid_upload_and_scope(client, db):
    assert (
        client("a", "POST", "/v1/me/photos", content=DATA + b"bad").status_code == 422
    )
    assert not db.execute("SELECT * FROM photo_slots").fetchall()
    key = upload(client).json()["upload_id"]
    assert submit(client, key, groups=["g", "unknown"]).status_code == 409
    assert not db.execute("SELECT id FROM items WHERE id=?", (key,)).fetchall()
    assert submit(client, key, name="Monstera").status_code == 200
    assert client("b", "GET", PRIVATE + "?q=montera").json()["suggestions"] == [
        "monstera"
    ]
    assert client("c", "GET", PRIVATE).status_code == 403


def test_replace_full_album(client, db, db_path):
    key = publish(client)
    db.executemany(
        "INSERT INTO photo_slots(owner,slot,expires_at) VALUES('a',?,unixepoch()+900)",
        [(n,) for n in range(2, 21)],
    )
    url = "/v1/me/album/" + key + "/photo?revision=1"
    assert (
        client(
            "b",
            "PATCH",
            PRIVATE + "/" + key + "/review",
            json={"decision": "approve", "revision": 1},
        ).status_code
        == 200
    )
    assert client("a", "PUT", url, content=DATA + b"bad").status_code == 422
    assert client(None, "GET", PUBLIC).json()["items"]
    assert client("a", "PUT", url, content=DATA).status_code == 200
    assert not client(None, "GET", PUBLIC).json()["items"]
    assert client("a", "GET", "/v1/me/album").json()["used"] == 20
    new = db.execute(
        "SELECT detail_id FROM photo_slots WHERE item_id=?", (key,)
    ).fetchone()[0]
    assert new != key
    assert db.execute("SELECT asset_id FROM media_cleanup").fetchall() == [(key,)]
    store = Store()
    store.files = {key: DATA, new: DATA}
    asyncio.run(cleanup(SQLiteDB(db_path), store))
    assert store.files == {new: DATA}
    db.execute("UPDATE items SET reserved=1 WHERE id=?", (key,))
    assert client("a", "PUT", url[:-1] + "2", content=DATA).status_code == 409


def test_last_slot(client, db):
    db.executemany(
        "INSERT INTO photo_slots(owner,slot,expires_at) VALUES ('a',?,unixepoch()+900)",
        [(n,) for n in range(1, 20)],
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: upload(client).status_code, range(2))) == [
            201,
            409,
        ]
