import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import time

import jwt
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from api.access import Access
from api.firebase import Firebase
from api.http import create_app
from api.local import SQLiteDB, SQLiteReader, initialize


@pytest.fixture(scope="module")
def signing():
    now = datetime.now(UTC)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "test")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )

    async def keys():
        return {
            "local": cert.public_bytes(serialization.Encoding.PEM).decode()
        }, "public, max-age=3600"

    def headers(uid, **changes):
        stamp = int(time()) - 1
        claims = {
            "sub": uid,
            "exp": stamp + 3600,
            "iat": stamp,
            "auth_time": stamp,
            "aud": "test",
            "iss": "https://securetoken.google.com/test",
            "firebase": {"sign_in_provider": "google.com"},
        } | changes
        token = jwt.encode(claims, key, algorithm="RS256", headers={"kid": "local"})
        return {"Authorization": "Bearer " + token}

    return Firebase("test", keys), headers


@pytest.fixture
def api(db, db_path, signing):
    db.execute("INSERT INTO profiles(uid,alias,admin) VALUES ('root','Admin',1)")
    db.execute("UPDATE memberships SET rules_at=1")
    db.execute("INSERT INTO groups(id,name,zone) VALUES('external','Externo','Sur')")
    auth, headers = signing
    access = Access(SQLiteDB(db_path), auth)
    with TestClient(
        create_app(lambda _: SQLiteReader(db_path), access=lambda _: access)
    ) as client:

        def call(uid, method, path, body=None):
            return client.request(method, "/v1" + path, headers=headers(uid), json=body)

        yield call


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "test.sqlite"
    initialize(path)
    return path


@pytest.fixture
def db(db_path):
    with closing(sqlite3.connect(db_path, autocommit=True)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(Path(__file__).with_name("fixtures.sql").read_text())
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        yield conn
