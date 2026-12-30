"""Private trade requests. All state transitions recheck permissions in SQL."""

import json
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, StrictInt

from .access import Change, Database, Input, active, changed

router = APIRouter(prefix="/v1/trades", tags=["Trueques"])
Session = Annotated[tuple[Database, str, bool], Depends(active)]
Identifier = Annotated[str, Field(min_length=1, max_length=128)]


class Line(Input):
    item_id: Identifier
    quantity: StrictInt = Field(gt=0, le=100000)


class Interest(Line):
    meeting_id: Identifier
    request_key: Identifier


class Proposal(Change):
    kind: Literal["gift", "swap"]
    lines: list[Line] = Field(min_length=1, max_length=40)


FIELDS = "id,meeting_id,meeting_revision,status,kind,revision,accepted_a,accepted_b"
CURRENT = """EXISTS(SELECT 1 FROM negotiating_pairs pair
 WHERE pair.meeting_id=trades.meeting_id AND pair.meeting_revision=trades.meeting_revision
 AND pair.party_a=trades.party_a AND pair.party_b=trades.party_b)"""
PRIVATE = """FROM trades t JOIN meetings m ON m.id=t.meeting_id
 JOIN memberships member ON member.group_id=m.group_id AND member.uid=?
 JOIN profiles me ON me.uid=member.uid AND me.active=1
 JOIN profiles other ON other.uid=CASE WHEN t.party_a=member.uid THEN t.party_b ELSE t.party_a END
 WHERE member.uid IN (t.party_a,t.party_b) AND member.status='approved'"""
SUMMARY = """SELECT t.id,t.meeting_id,m.group_id,m.starts,t.status,t.kind,t.revision,
    t.meeting_revision,other.alias,member.uid=t.party_a AS requested_by_me,
    CASE WHEN member.uid=t.party_a THEN t.accepted_a ELSE t.accepted_b END AS my_acceptance,
    CASE WHEN member.uid=t.party_a THEN t.accepted_b ELSE t.accepted_a END AS their_acceptance"""


@router.get("")
async def mine(session: Session, page: Annotated[int, Query(ge=1, le=100000)] = 1):
    db, uid, _ = session
    return await db.query(
        f"{SUMMARY} {PRIVATE} ORDER BY t.rowid DESC LIMIT 20 OFFSET ?",
        uid,
        (page - 1) * 20,
    )


@router.get("/{trade}")
async def detail(trade: str, session: Session):
    db, uid, _ = session
    rows = await db.query(
        f"""{SUMMARY},
      (SELECT json_group_array(json_object('item_id',l.item_id,'name',l.name,
        'quantity',l.quantity,'delivered',l.delivered,'outgoing',l.sender=member.uid))
        FROM trade_lines l WHERE l.trade_id=t.id) lines
      {PRIVATE} AND t.id=?""",
        uid,
        trade,
    )
    if not rows:
        raise HTTPException(404, "Trueque no disponible")
    row = rows[0]
    row["lines"] = json.loads(row["lines"])
    return row


@router.post("")
async def request_trade(body: Interest, session: Session):
    db, uid, _ = session
    proposal = json.dumps({body.item_id: body.quantity})
    rows = await db.query(
        f"""INSERT INTO trades(id,meeting_id,meeting_revision,party_a,party_b,
        kind,chat_until,proposal,last_actor,request_key)
      SELECT ?,pair.meeting_id,pair.meeting_revision,pair.party_a,pair.party_b,
        'swap',pair.ends+172800,?,?,?
      FROM negotiating_pairs pair JOIN item_groups ig ON ig.group_id=pair.group_id
      JOIN items i ON i.id=ig.item_id AND i.owner=pair.party_b
      WHERE pair.meeting_id=? AND pair.party_a=? AND i.id=? AND ig.hidden=0
        AND i.status='active' AND i.available>=?
      ON CONFLICT DO NOTHING RETURNING {FIELDS}""",
        uuid4().hex,
        proposal,
        uid,
        body.request_key,
        body.meeting_id,
        uid,
        body.item_id,
        body.quantity,
    )
    if rows:
        return rows[0]
    # A retry can arrive after the original request was edited or reserved.
    return changed(
        await db.query(
            f"""SELECT {FIELDS} FROM trades
        WHERE party_a=? AND request_key=? AND meeting_id=? AND {CURRENT}
        AND initial_request=?""",
            uid,
            body.request_key,
            body.meeting_id,
            proposal,
        )
    )


@router.get("/{trade}/album")
async def their_album(
    trade: str, session: Session, page: Annotated[int, Query(ge=1, le=100000)] = 1
):
    db, uid, _ = session
    return await db.query(
        """SELECT i.id,i.name,i.botanical,i.category,i.unit,i.available
        FROM trades t JOIN negotiating_pairs pair ON pair.meeting_id=t.meeting_id
          AND pair.party_a=t.party_a AND pair.party_b=t.party_b
        JOIN item_groups ig ON ig.group_id=pair.group_id
        JOIN items i ON i.id=ig.item_id
        WHERE t.id=? AND ? IN (t.party_a,t.party_b) AND t.status IN ('pending','negotiating')
          AND i.owner=CASE WHEN t.party_a=? THEN t.party_b ELSE t.party_a END
          AND ig.hidden=0 AND i.status='active' AND i.available>0
        ORDER BY ig.added_at DESC,i.id LIMIT 12 OFFSET ?""",
        trade,
        uid,
        uid,
        (page - 1) * 12,
    )


@router.put("/{trade}/proposal")
async def propose(trade: str, body: Proposal, session: Session):
    db, uid, _ = session
    amounts = {}
    for line in body.lines:
        amounts[line.item_id] = amounts.get(line.item_id, 0) + line.quantity
    if max(amounts.values()) > 100000:
        raise HTTPException(422, "Cantidad acumulada fuera de rango")
    proposal = json.dumps(amounts, sort_keys=True)
    # Invalid items must reject the whole proposal before the trigger replaces any line.
    return changed(
        await db.query(
            f"""UPDATE trades SET status='negotiating',kind=?,proposal=?,
        revision=revision+1,accepted_a=NULL,accepted_b=NULL,last_actor=?
      WHERE id=? AND revision=? AND ? IN (party_a,party_b)
        AND status IN ('pending','negotiating') AND {CURRENT}
        AND (SELECT count(*) FROM json_each(?) j JOIN items i ON i.id=j.key
            JOIN item_groups ig ON ig.item_id=i.id AND ig.hidden=0
            JOIN meetings m ON m.id=trades.meeting_id AND m.group_id=ig.group_id
            WHERE i.owner IN (trades.party_a,trades.party_b) AND i.status='active'
            AND i.available>=j.value)=?
        AND (SELECT count(DISTINCT i.owner) FROM json_each(?) j JOIN items i ON i.id=j.key)=?
      RETURNING {FIELDS}""",
            body.kind,
            proposal,
            uid,
            trade,
            body.revision,
            uid,
            proposal,
            len(amounts),
            proposal,
            2 if body.kind == "swap" else 1,
        )
    )


@router.post("/{trade}/accept")
async def accept(trade: str, body: Change, session: Session):
    db, uid, _ = session
    # SQLite evaluates the right-hand expressions against the original row.
    # Only the second acceptance invokes the atomic reservation trigger.
    return changed(
        await db.query(
            f"""UPDATE trades SET
        accepted_a=CASE WHEN party_a=? THEN revision ELSE accepted_a END,
        accepted_b=CASE WHEN party_b=? THEN revision ELSE accepted_b END,
        status=CASE WHEN (party_a=? AND accepted_b=revision) OR (party_b=? AND accepted_a=revision)
          THEN 'confirmed' ELSE 'negotiating' END,last_actor=?
      WHERE id=? AND revision=? AND status='negotiating' AND {CURRENT}
        AND ((party_a=? AND accepted_a IS NOT revision) OR (party_b=? AND accepted_b IS NOT revision))
        AND NOT EXISTS(SELECT 1 FROM trade_lines l JOIN items i ON i.id=l.item_id
          JOIN meetings m ON m.id=trades.meeting_id
          LEFT JOIN item_groups ig ON ig.group_id=m.group_id AND ig.item_id=i.id
          WHERE l.trade_id=trades.id AND (i.status!='active' OR i.available<l.quantity
            OR i.version IS NOT l.item_version OR ig.hidden IS NOT 0))
      RETURNING {FIELDS}""",
            uid,
            uid,
            uid,
            uid,
            uid,
            trade,
            body.revision,
            uid,
            uid,
        )
    )


@router.post("/{trade}/cancel")
async def cancel(trade: str, body: Change, session: Session):
    db, uid, _ = session
    return changed(
        await db.query(
            f"""UPDATE trades SET
      status=CASE WHEN status IN ('pending','negotiating') AND party_b=? THEN 'rejected' ELSE 'cancelled' END,
      revision=revision+1,chat_until=min(chat_until,unixepoch()),last_actor=?
      WHERE id=? AND revision=? AND status IN ('pending','negotiating','confirmed','partial')
        AND ? IN (party_a,party_b)
        AND EXISTS(SELECT 1 FROM meetings m JOIN memberships a ON a.group_id=m.group_id
          JOIN profiles p ON p.uid=a.uid WHERE m.id=trades.meeting_id
          AND a.uid=? AND p.active=1 AND a.status='approved')
      RETURNING {FIELDS}""",
            uid,
            uid,
            trade,
            body.revision,
            uid,
            uid,
        )
    )
