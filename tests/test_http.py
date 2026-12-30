import pytest
from fastapi.testclient import TestClient

from api.http import create_app
from api.local import SQLiteReader


@pytest.fixture
def client(db_path):
    with TestClient(create_app(lambda _: SQLiteReader(db_path))) as http:
        yield http


def test_contract(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/docs").status_code == 200
    assert "/v1/meetings" in client.get("/openapi.json").json()["paths"]
    assert client.get("/v1/meetings").json() == []


def test_public_fields(db, client):
    db.execute("UPDATE meetings SET internal_source='privado', status='tentative'")
    response = client.get("/v1/meetings")
    assert response.status_code == 200
    assert len(response.json()) == 2
    for entry in response.json():
        assert set(entry) == {
            "id",
            "group_id",
            "name",
            "zone",
            "place",
            "starts",
            "ends",
            "timezone",
            "status",
            "integrated",
            "verified_at",
        }
        assert entry["status"] == "tentative"
        assert "privado" not in response.text


def test_zone(db, client):
    db.execute("UPDATE groups SET zone='Norte',integrated=0 WHERE id='h'")
    rows = client.get("/v1/meetings", params={"zone": "Norte"}).json()
    assert len(rows) == 1 and rows[0]["integrated"] is False
    assert client.get("/v1/meetings", params={"zone": "Oeste"}).json() == []
    assert client.get("/v1/meetings?zone=").status_code == 422


def test_visibility(db, client):
    db.execute("UPDATE meetings SET load_status='draft' WHERE id='h'")
    db.execute("UPDATE meetings SET status='cancelled' WHERE id='g'")
    assert client.get("/v1/meetings").json() == []
    db.execute("UPDATE meetings SET status='confirmed', starts=1, ends=2")
    assert client.get("/v1/meetings").json() == []


def test_three_earliest(db, client):
    db.executemany(
        """
      INSERT INTO meetings(id,group_id,place,starts,ends,status,load_status)
      VALUES (?, 'g','Plaza',unixepoch()+?,unixepoch()+300,'confirmed','published')
    """,
        [("later", 250), ("second", 70), ("first", 50)],
    )
    assert [row["id"] for row in client.get("/v1/meetings").json()] == [
        "first",
        "second",
        "g",
    ]
