import json
import os
from functools import lru_cache

from workers import asgi, fetch

from api.access import Access
from api.chat import purge
from api.firebase import CERTS, Firebase
from api.http import create_app
from api.meetings import PublicMeeting, public_query


class D1Reader:
    def __init__(self, db):
        self.db = db

    async def upcoming(self, zone: str | None) -> list[PublicMeeting]:
        sql, params = public_query(zone)
        return [PublicMeeting(**row) for row in await self.query(sql, *params)]

    async def query(self, sql, *params):
        statement = self.db.prepare(sql)
        if params:
            statement = statement.bind(*params)
        result = await statement.all()
        return [row.to_py() for row in result.results]


async def public_keys():
    response = await fetch(CERTS)
    if response.status != 200:
        raise ValueError("Firebase certificates unavailable")
    return json.loads(await response.text()), response.headers.get(
        "cache-control"
    ) or ""


@lru_cache(maxsize=1)
def firebase(project):
    return Firebase(project, public_keys)


def worker_access(request):
    env = request.scope["env"]
    return Access(D1Reader(env.DB), firebase(getattr(env, "FIREBASE_PROJECT_ID", "")))


app = create_app(
    lambda request: D1Reader(request.scope["env"].DB),
    os.getenv("WEB_ORIGIN"),
    worker_access,
)


class Default(asgi.entrypoint(app)):
    async def scheduled(self, controller, *args):
        await purge(D1Reader(self.env.DB))
