import unicodedata
from typing import Literal, Protocol

from pydantic import BaseModel


class PublicMeeting(BaseModel):
    id: str
    group_id: str
    name: str
    zone: str
    place: str
    starts: int
    ends: int
    timezone: str
    status: Literal["confirmed", "tentative"]
    integrated: bool
    verified_at: int | None


class MeetingReader(Protocol):
    async def upcoming(self, zone: str | None) -> list[PublicMeeting]: ...


def zone_key(zone: str) -> str:
    normalized = unicodedata.normalize("NFC", " ".join(zone.casefold().split()))
    return normalized.translate(str.maketrans("áéíóúü", "aeiouu"))


def public_query(zone: str | None) -> tuple[str, tuple[str, ...]]:
    sql = """
        SELECT m.id, m.group_id, g.name, g.zone, m.place, m.starts, m.ends,
               g.timezone, m.status, g.integrated, m.verified_at
        FROM meetings m JOIN groups g ON g.id = m.group_id
        WHERE m.load_status = 'published'
          AND m.status IN ('tentative', 'confirmed')
          AND m.starts >= unixepoch()
    """
    if zone is not None:
        sql += " AND coalesce(g.zone_key,lower(g.zone)) = ?"
    return sql + " ORDER BY m.starts, m.id LIMIT 3", (
        zone_key(zone),
    ) if zone is not None else ()
