"""Account-scoped meeting snapshots and replay-safe delivery marks."""

import json
from hashlib import sha256
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, StrictInt, model_validator

from .access import Change, Database, active

router = APIRouter(prefix="/v1", tags=["Mi lista"])
Session = Annotated[tuple[Database, str, bool], Depends(active)]


class Mark(Change):
    operation_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    item_id: str = Field(min_length=1, max_length=128)
    meeting_revision: StrictInt = Field(ge=1, le=2**53 - 1)
    direction: Literal["give", "receive"]
    previous: StrictInt = Field(ge=0, le=100000)
    total: StrictInt = Field(gt=0, le=100000)

    @model_validator(mode="after")
    def increasing(self):
        if self.total <= self.previous:
            raise ValueError("El total debe aumentar")
        return self


@router.get("/meetings/{meeting}/my-list")
async def snapshot(meeting: str, session: Session):
    db, uid, _ = session
    rows = await db.query(
        """SELECT meeting_id,meeting_revision,place,starts,ends,timezone,unixepoch() AS synced_at,
        trade_id,revision,status,item_id,name,unit,quantity,delivered,received,
        delivered<>received AS mismatch,
        CASE WHEN sender=? THEN recipient_alias ELSE sender_alias END AS alias,
        CASE WHEN sender=? THEN 'give' ELSE 'receive' END AS direction
        FROM delivery_lines WHERE meeting_id=? AND ? IN (sender,recipient)
        ORDER BY alias,trade_id,direction,item_id""",
        uid, uid, meeting, uid,
    )
    if not rows:
        raise HTTPException(404, "No hay acuerdos disponibles para este encuentro")
    keys = ("meeting_id", "meeting_revision", "place", "starts", "ends", "timezone", "synced_at")
    info = {key: rows[0][key] for key in keys}
    return {
        **info,
        "lines": [{k: v for k, v in row.items() if k not in keys} for row in rows],
    }


@router.post("/trades/{trade}/deliveries")
async def delivery(trade: str, body: Mark, session: Session):
    db, uid, _ = session
    fingerprint = sha256(body.model_dump_json().encode()).hexdigest()
    # Match the prior cumulative total so two offline devices cannot record
    # the same physical handover twice, even with distinct operation ids.
    await db.query(
        """INSERT INTO operations(actor,id,trade_id,revision,request_hash,result,created_at,
                item_id,previous_total,new_total)
        SELECT ?,?,trade_id,revision,?,'{}',unixepoch(),item_id,?,?
        FROM delivery_lines WHERE trade_id=? AND item_id=? AND revision=? AND meeting_revision=?
        AND quantity>=? AND (
          (?='give' AND sender=? AND delivered=? AND reserved>=? AND status!='completed')
          OR (?='receive' AND recipient=? AND received=?))
        ON CONFLICT(actor,id) DO NOTHING""",
        uid,
        body.operation_id,
        fingerprint,
        body.previous,
        body.total,
        trade,
        body.item_id,
        body.revision,
        body.meeting_revision,
        body.total,
        body.direction,
        uid,
        body.previous,
        body.total - body.previous,
        body.direction,
        uid,
        body.previous,
    )
    rows = await db.query(
        """SELECT o.result FROM operations o
      JOIN delivery_lines l ON l.trade_id=o.trade_id AND l.item_id=o.item_id
      WHERE o.actor=? AND o.id=? AND o.trade_id=? AND o.request_hash=?
      AND o.actor IN (l.sender,l.recipient)""",
        uid, body.operation_id, trade, fingerprint,
    )
    if not rows:
        revoked = await db.query(
            """SELECT 1 FROM trades t JOIN meetings m ON m.id=t.meeting_id
            WHERE t.id=? AND ? IN (t.party_a,t.party_b) AND NOT EXISTS(
              SELECT 1 FROM memberships a WHERE a.group_id=m.group_id AND a.uid=? AND a.status='approved'
            )""",
            trade, uid, uid,
        )
        if revoked:
            raise HTTPException(403, "Acceso al grupo revocado")
        raise HTTPException(
            409, "Revisá los permisos, la fecha y las cantidades antes de continuar"
        )
    return json.loads(rows[0]["result"])
