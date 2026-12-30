from concurrent.futures import ThreadPoolExecutor
from time import time

import pytest
from fastapi.testclient import TestClient

from api.access import Access
from api.http import create_app


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "other"},
        {"iss": "other"},
        {"exp": 1},
        {"auth_time": int(time()) + 3600},
        {"firebase": {"sign_in_provider": "password"}},
        {"sub": ""},
    ],
)
def test_reject_tokens(signing, claims):
    auth, headers = signing
    client = TestClient(create_app(lambda _: None, access=lambda _: Access(None, auth)))
    assert client.get("/v1/me", headers=headers("x", **claims)).status_code == 401


def test_signed_identity(signing):
    auth, headers = signing
    client = TestClient(create_app(lambda _: None, access=lambda _: Access(None, auth)))
    assert client.get("/v1/me").status_code == 401
    first = headers("root")["Authorization"].split(".")
    first[-1] = headers("other")["Authorization"].split(".")[-1]
    assert (
        client.get("/v1/me", headers={"Authorization": ".".join(first)}).status_code
        == 401
    )


def pending(api):
    assert api("new", "PUT", "/me", {"alias": "Flor"}).status_code == 200
    assert api("new", "GET", "/me").json()["memberships"] == []
    assert (
        api("new", "POST", "/groups/g/membership", {"accept_rules": True}).status_code
        == 201
    )


def test_join_and_withdraw(api, db):
    assert api("new", "PUT", "/me", {"alias": "Flor", "admin": True}).status_code == 422
    pending(api)
    path = "/groups/g/membership"
    assert api("new", "POST", path, {"accept_rules": True}).status_code == 409
    assert api("new", "GET", path + "s").status_code == 403
    assert api("new", "DELETE", path + "?revision=1").json()["status"] == "withdrawn"
    assert api("new", "POST", path, {"accept_rules": False}).status_code == 422
    assert api("new", "POST", path, {"accept_rules": True}).json()["revision"] == 3
    assert api("new", "DELETE", path + "?revision=1").status_code == 409
    assert (
        api(
            "new", "POST", "/groups/external/membership", {"accept_rules": True}
        ).status_code
        == 409
    )
    assert db.execute(
        "SELECT count(*) FROM membership_events WHERE uid='new'"
    ).fetchone() == (3,)


def delegate(api):
    path = "/groups/g/memberships/a/role"
    assert (
        api("root", "PUT", path, {"revision": 1, "role": "organizer"}).status_code
        == 200
    )
    assert api("a", "GET", "/groups/g/memberships").status_code == 403
    assert (
        api(
            "root",
            "PUT",
            path,
            {"revision": 2, "role": "organizer", "can_review": True},
        ).status_code
        == 200
    )


def test_scope_and_audit(api, db):
    pending(api)
    delegate(api)
    queue = "/groups/g/memberships"
    assert api("a", "GET", "/groups/h/memberships").status_code == 403
    assert api("a", "GET", queue).json()[0]["alias"] == "Flor"
    assert (
        api(
            "a", "PUT", queue + "/b/role", {"role": "organizer", "revision": 1}
        ).status_code
        == 403
    )
    approval = {"revision": 1, "status": "approved", "reason": "interno"}
    assert api("a", "PATCH", queue + "/a", approval).status_code == 403
    assert api("a", "PATCH", queue + "/new", approval).status_code == 200
    assert api("root", "PATCH", queue + "/new", approval).status_code == 409
    profile = api("new", "GET", "/me")
    assert profile.json()["memberships"][0]["status"] == "approved"
    assert "interno" not in profile.text
    assert "no-store" in profile.headers["cache-control"]
    alerts = api("new", "GET", "/me/notifications")
    assert len(alerts.json()) == 1 and "interno" not in alerts.text
    assert db.execute(
        "SELECT previous,decision,actor,reason FROM membership_events WHERE uid='new' AND revision=2"
    ).fetchone() == ("pending", "approved", "a", "interno")
    assert (
        api(
            "root",
            "PATCH",
            queue + "/a",
            {"revision": 3, "status": "suspended", "reason": "control"},
        ).status_code
        == 200
    )
    assert api("a", "GET", queue).status_code == 403
    assert (
        api("a", "POST", "/groups/g/membership", {"accept_rules": True}).status_code
        == 409
    )
    assert api("a", "GET", "/me").json()["memberships"][1]["status"] == "approved"


def test_competing_reviews(api, db):
    pending(api)
    delegate(api)

    def decide(uid):
        return api(
            uid,
            "PATCH",
            "/groups/g/memberships/new",
            {
                "status": "approved" if uid == "root" else "rejected",
                "revision": 1,
                "reason": "ok",
            },
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(decide, ["a", "root"])) == [200, 409]
    assert db.execute(
        "SELECT count(*) FROM notifications WHERE recipient='new'"
    ).fetchone() == (1,)


def test_global_suspension(api):
    delegate(api)
    assert api("a", "PUT", "/accounts/b/active", {"active": False}).status_code == 403
    assert (
        api("root", "PUT", "/accounts/a/active", {"active": False}).status_code == 200
    )
    assert api("a", "GET", "/me").status_code == 403
    assert api("a", "PUT", "/me", {"alias": "otra"}).status_code == 403
    assert api("a", "GET", "/groups/g/memberships").status_code == 403
    assert api("root", "PUT", "/accounts/a/active", {"active": True}).status_code == 200
    assert api("a", "GET", "/me").status_code == 200
