import asyncio
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import httpx

from .access import Access
from .firebase import CERTS, Firebase
from .http import create_app
from .meetings import PublicMeeting, public_query
from .photos import LocalPhotos

ROOT = Path(__file__).resolve().parents[1]
DATABASE = Path(os.getenv("PLANTAS_DB", ROOT / "local.sqlite")).resolve()


def initialize(path: Path) -> None:
    # Solo para bases locales nuevas. Nunca sobrescribir una base existente.
    path.touch(exist_ok=False)
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys = ON")
        for migration in sorted((ROOT / "migrations").glob("*.sql")):
            db.executescript(migration.read_text(encoding="utf-8"))


class SQLiteReader:
    def __init__(self, path: Path):
        self.path = path

    def _read(self, zone: str | None) -> list[PublicMeeting]:
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            return [
                PublicMeeting(**dict(row)) for row in db.execute(*public_query(zone))
            ]

    async def upcoming(self, zone: str | None) -> list[PublicMeeting]:
        return await asyncio.to_thread(self._read, zone)


class SQLiteDB:
    def __init__(self, path: Path):
        self.path = path

    def _execute(self, sql, params):
        with closing(
            sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, autocommit=True)
        ) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            return [dict(row) for row in db.execute(sql, params)]

    async def query(self, sql, *params):
        return await asyncio.to_thread(self._execute, sql, params)


async def public_keys():
    async with httpx.AsyncClient(timeout=5) as client:
        result = await client.get(CERTS)
        result.raise_for_status()
        return result.json(), result.headers.get("cache-control", "")


access = Access(
    SQLiteDB(DATABASE), Firebase(os.getenv("FIREBASE_PROJECT_ID", ""), public_keys)
)
app = create_app(
    lambda _: SQLiteReader(DATABASE),
    os.getenv("WEB_ORIGIN", "http://localhost:5173"),
    lambda _: access,
    LocalPhotos(ROOT / ".photos"),
)

if __name__ == "__main__":
    initialize(DATABASE)
