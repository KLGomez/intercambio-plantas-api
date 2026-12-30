from calendar import monthrange
from datetime import datetime, timedelta, timezone
from time import time
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, StrictBool, StrictInt

from .access import ADMIN, Change, Database, Input, active, changed
from .meetings import zone_key

router = APIRouter(prefix="/v1", tags=["Calendario"])
Session = Annotated[tuple[Database, str, bool], Depends(active)]
Stamp = Annotated[StrictInt, Field(gt=0, lt=4102444800)]
BA = timezone(timedelta(hours=-3))
Rule = Literal["manual", "last_sunday", "second_saturday"]


class Group(Input):
    name: str = Field(min_length=1, max_length=100)
    zone: str = Field(min_length=1, max_length=100)
    integrated: StrictBool = True
    recurrence: Rule = "manual"


class Schedule(Change):
    recurrence: Rule


class Dates(Input):
    starts: Stamp
    ends: Stamp


class Event(Dates):
    place: str = Field(min_length=1, max_length=150)
    status: Literal["tentative", "confirmed"] = "tentative"
    months: StrictInt = Field(ge=1, le=12, default=1)
    source: str | None = Field(default=None, min_length=1, max_length=500)
    publish: StrictBool = False


class Move(Change, Dates):
    reconfirm_by: Stamp


class Reply(Change):
    accept: StrictBool


def series(event: Event, rule: str):
    if event.ends <= event.starts or event.starts <= time():
        raise HTTPException(422, "Revisá la fecha y el horario")
    if event.months == 1:
        return [event.starts]
    if rule not in ("last_sunday", "second_saturday"):
        raise HTTPException(422, "Cargá cada fecha manualmente")
    first = datetime.fromtimestamp(event.starts, BA)
    starts = []
    for offset in range(event.months):
        year, month = divmod(first.year * 12 + first.month - 1 + offset, 12)
        month += 1
        weekday, days = monthrange(year, month)
        day = (
            8 + (5 - weekday) % 7
            if rule == "second_saturday"
            else days - (weekday + days - 1 - 6) % 7
        )
        starts.append(int(first.replace(year=year, month=month, day=day).timestamp()))
    if starts[0] != event.starts:
        raise HTTPException(
            422, "La primera fecha debe coincidir con la regla del grupo"
        )
    return starts


# Recheck privileges in the write to handle concurrent role changes.
MANAGE = """EXISTS(SELECT 1 FROM profiles p LEFT JOIN memberships a
 ON a.uid=p.uid AND a.group_id=? AND a.status='approved'
 WHERE p.uid=? AND p.active=1 AND (p.admin=1 OR a.role='organizer'))"""
PUBLIC = "id,group_id,place,starts,ends,status,load_status,previous_start,revision,reconfirm_by,verified_at"


async def manager(group: str, session: Session):
    db, uid, _ = session
    rows = await db.query(
        f"SELECT * FROM groups WHERE id=? AND {MANAGE}", group, group, uid
    )
    if not rows:
        raise HTTPException(403, "Sin permiso para gestionar el grupo")
    return db, uid, rows[0]


Manager = Annotated[tuple[Database, str, dict], Depends(manager)]


@router.post("/groups", status_code=201)
async def create_group(body: Group, session: Session):
    db, uid, admin = session
    if not admin:
        raise HTTPException(403)
    return changed(
        await db.query(
            f"""INSERT INTO groups(id,name,zone,zone_key,integrated,recurrence)
        SELECT ?,?,?,?,?,? WHERE {ADMIN} RETURNING id,name,zone,integrated,recurrence,revision""",
            uuid4().hex,
            body.name,
            body.zone,
            zone_key(body.zone),
            int(body.integrated),
            body.recurrence,
            uid,
        )
    )


@router.get("/groups/{group}/calendar")
async def calendar(group: str, context: Manager):
    db, uid, info = context
    return {
        "group": info,
        "meetings": await db.query(
            f"""SELECT {PUBLIC} FROM meetings
        WHERE group_id=? AND {MANAGE} ORDER BY starts,id""",
            group,
            group,
            uid,
        ),
    }


@router.patch("/groups/{group}/schedule")
async def schedule(group: str, body: Schedule, context: Manager):
    db, uid, _ = context
    return changed(
        await db.query(
            f"""UPDATE groups SET recurrence=?,revision=revision+1
      WHERE id=? AND revision=? AND {MANAGE} RETURNING id,revision,recurrence""",
            body.recurrence,
            group,
            body.revision,
            group,
            uid,
        )
    )


@router.post("/groups/{group}/meetings", status_code=201)
async def create_events(group: str, body: Event, context: Manager):
    db, uid, info = context
    if not info["integrated"] and not body.source:
        raise HTTPException(422, "Falta la fuente interna del encuentro externo")
    starts = series(body, info["recurrence"])
    params = []
    for start in starts:
        params.extend([uuid4().hex, start, start + body.ends - body.starts])
    values = ",".join(["(?,?,?)"] * len(starts))
    rows = await db.query(
        f"""WITH batch(id,starts,ends) AS (VALUES {values})
      INSERT INTO meetings(id,group_id,place,starts,ends,status,load_status,internal_source,verified_at)
      SELECT id,?,?,starts,ends,?,?,?,CASE WHEN ? THEN unixepoch() END FROM batch
      WHERE {MANAGE} AND EXISTS(SELECT 1 FROM groups WHERE id=? AND revision=?)
      AND NOT EXISTS(SELECT 1 FROM meetings m JOIN batch b ON m.starts=b.starts
         WHERE m.group_id=? AND m.status!='cancelled')
      RETURNING {PUBLIC}""",
        *params,
        group,
        body.place,
        body.status,
        "published" if body.publish else "draft",
        body.source,
        int(body.publish),
        group,
        uid,
        group,
        info["revision"],
        group,
    )
    changed(rows)
    return sorted(rows, key=lambda row: row["starts"])


@router.post("/groups/{group}/meetings/{event}/publish")
async def publish(group: str, event: str, body: Change, context: Manager):
    db, uid, _ = context
    return changed(
        await db.query(
            f"""UPDATE meetings SET load_status='published',verified_at=unixepoch(),revision=revision+1
      WHERE id=? AND group_id=? AND revision=? AND load_status='draft' AND starts>unixepoch()
      AND status IN ('tentative','confirmed') AND {MANAGE} RETURNING {PUBLIC}""",
            event,
            group,
            body.revision,
            group,
            uid,
        )
    )


@router.post("/groups/{group}/meetings/{event}/confirm")
async def confirm(group: str, event: str, body: Change, context: Manager):
    db, uid, _ = context
    return changed(
        await db.query(
            f"""UPDATE meetings SET status='confirmed',verified_at=unixepoch(),revision=revision+1
      WHERE id=? AND group_id=? AND revision=? AND status='tentative' AND starts>unixepoch()
      AND {MANAGE} RETURNING {PUBLIC}""",
            event,
            group,
            body.revision,
            group,
            uid,
        )
    )


@router.post("/groups/{group}/meetings/{event}/reschedule")
async def move(group: str, event: str, body: Move, context: Manager):
    db, uid, _ = context
    if not time() < body.reconfirm_by <= body.starts < body.ends:
        raise HTTPException(422, "El plazo debe terminar antes del encuentro")
    return changed(
        await db.query(
            f"""UPDATE meetings SET previous_start=starts,starts=?,ends=?,
      reconfirm_by=?,verified_at=unixepoch(),revision=revision+1
      WHERE id=? AND group_id=? AND revision=? AND status IN ('tentative','confirmed')
      AND (starts<>? OR ends<>?) AND ends>unixepoch() AND {MANAGE}
      AND NOT EXISTS(SELECT 1 FROM meetings other WHERE other.id<>? AND other.group_id=?
       AND other.starts=? AND other.status!='cancelled') RETURNING {PUBLIC}""",
            body.starts,
            body.ends,
            body.reconfirm_by,
            event,
            group,
            body.revision,
            body.starts,
            body.ends,
            group,
            uid,
            event,
            group,
            body.starts,
        )
    )


@router.post("/groups/{group}/meetings/{event}/cancel")
async def cancel(group: str, event: str, body: Change, context: Manager):
    db, uid, _ = context
    return changed(
        await db.query(
            f"""UPDATE meetings SET status='cancelled',revision=revision+1
      WHERE id=? AND group_id=? AND revision=? AND status IN ('tentative','confirmed')
      AND {MANAGE} RETURNING {PUBLIC}""",
            event,
            group,
            body.revision,
            group,
            uid,
        )
    )


@router.get("/me/reconfirmations")
async def pending_changes(session: Session):
    db, uid, _ = session
    return await db.query(
        """
        SELECT t.id AS trade_id,m.id AS meeting_id,m.revision,m.place,m.previous_start,
               m.starts,m.ends,m.reconfirm_by
        FROM trades t JOIN meetings m ON m.id=t.meeting_id
        JOIN memberships a ON a.group_id=m.group_id AND a.uid=?
        JOIN profiles p ON p.uid=a.uid
        WHERE p.active=1 AND a.status='approved' AND m.status='confirmed'
          AND t.status IN ('confirmed','partial') AND m.revision<>t.meeting_revision
          AND m.reconfirm_by>unixepoch()
          AND ((t.party_a=a.uid AND t.reconfirm_a=0) OR (t.party_b=a.uid AND t.reconfirm_b=0))
        ORDER BY m.reconfirm_by,t.id""",
        uid,
    )


@router.post("/trades/{trade}/reconfirm")
async def reconfirm(trade: str, body: Reply, session: Session):
    db, uid, _ = session
    return changed(
        await db.query(
            """UPDATE trades SET
        reconfirm_a=CASE WHEN party_a=? THEN 1 ELSE reconfirm_a END,
        reconfirm_b=CASE WHEN party_b=? THEN 1 ELSE reconfirm_b END,
        meeting_revision=CASE WHEN (party_a=? OR reconfirm_a=1) AND (party_b=? OR reconfirm_b=1) AND ?
          THEN ? ELSE meeting_revision END,
        status=CASE WHEN ? THEN status ELSE 'cancelled' END,
        chat_until=CASE WHEN ? THEN chat_until ELSE min(chat_until,unixepoch()) END
        WHERE id=? AND status IN ('confirmed','partial') AND meeting_revision<>? AND ? IN (party_a,party_b)
        AND EXISTS(SELECT 1 FROM meetings m JOIN memberships a ON a.group_id=m.group_id
          JOIN profiles p ON p.uid=a.uid WHERE m.id=trades.meeting_id AND m.revision=?
          AND m.status='confirmed' AND m.reconfirm_by>unixepoch() AND a.uid=? AND a.status='approved' AND p.active=1)
        RETURNING id,status,meeting_revision,reconfirm_a,reconfirm_b""",
            uid,
            uid,
            uid,
            uid,
            int(body.accept),
            body.revision,
            int(body.accept),
            int(body.accept),
            trade,
            body.revision,
            uid,
            body.revision,
            uid,
        )
    )


async def expire(db: Database):
    await db.query("""UPDATE trades SET status='cancelled',chat_until=min(chat_until,unixepoch()),revision=revision+1
        WHERE status IN ('confirmed','partial') AND EXISTS(
          SELECT 1 FROM meetings m WHERE m.id=trades.meeting_id AND m.reconfirm_by<=unixepoch()
          AND m.revision<>trades.meeting_revision)""")
