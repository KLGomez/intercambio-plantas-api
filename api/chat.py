"""Temporary conversations scoped to one trade."""

import json
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field

from .access import Database, Input, active

router = APIRouter(prefix="/v1/trades", tags=["Chat temporal"])
Session = Annotated[tuple[Database, str, bool], Depends(active)]
ALLOWED = "SELECT * FROM open_chats WHERE id=? AND ? IN (party_a,party_b)"
PER_MINUTE = 10


class Message(Input):
    request_key: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_-]+$")
    body: str = Field(min_length=1, max_length=300, pattern=r"^[^\x00]+$")


@router.get("/{trade}/messages")
async def conversation(
    trade: str,
    session: Session,
    before: Annotated[str | None, Query(max_length=64)] = None,
):
    """Latest 50 in chronological order. Use the oldest id as the next cursor."""
    db, uid, _ = session
    cursor = (
        ""
        if before is None
        else """ AND msg.rowid < (
       SELECT rowid FROM messages WHERE id=? AND trade_id=chat.id)"""
    )
    rows = await db.query(
        f"""SELECT chat.expires_at,unixepoch() AS server_time,
        (SELECT json_group_array(json_object('id',id,'body',body,'sent_at',sent_at,'mine',author=?))
         FROM (SELECT msg.id,msg.body,msg.sent_at,msg.author FROM messages msg
               WHERE msg.trade_id=chat.id {cursor} ORDER BY msg.rowid DESC LIMIT 51)) AS entries
        FROM ({ALLOWED}) chat""",
        uid,
        *([before] if before is not None else []),
        trade,
        uid,
    )
    if not rows:
        raise HTTPException(404, "Conversación no disponible")
    result = rows[0]
    entries = json.loads(result.pop("entries"))
    result["before"] = entries[49]["id"] if len(entries) > 50 else None
    result["messages"] = entries[:50][::-1]
    return result


@router.post("/{trade}/messages")
async def send(trade: str, body: Message, session: Session):
    db, uid, _ = session
    rows = await db.query(
        f"""INSERT INTO messages(id,trade_id,author,body,sent_at,request_key)
       SELECT ?,id,?,?,unixepoch(),? FROM ({ALLOWED})
       WHERE (SELECT count(*) FROM messages WHERE author=? AND sent_at>unixepoch()-60)<?
       ON CONFLICT(trade_id,author,request_key) DO NOTHING
       RETURNING id,sent_at""",
        uuid4().hex,
        uid,
        body.body,
        body.request_key,
        trade,
        uid,
        uid,
        PER_MINUTE,
    )
    if rows:
        return rows[0]
    # Recheck access even on retries. Do not acknowledge a message from a closed chat.
    rows = await db.query(
        f"""SELECT m.id,m.sent_at,m.body FROM ({ALLOWED}) chat
        LEFT JOIN messages m ON m.trade_id=chat.id AND m.author=? AND m.request_key=?""",
        trade,
        uid,
        uid,
        body.request_key,
    )
    if not rows:
        raise HTTPException(404, "Conversación no disponible")
    row = rows[0]
    if row["id"] is None:
        raise HTTPException(
            429,
            "Esperá un minuto antes de enviar más mensajes",
            headers={"Retry-After": "60"},
        )
    if row.pop("body") != body.body:
        raise HTTPException(409, "La clave de envío ya se usó para otro mensaje")
    return row


@router.put("/{trade}/block")
async def block(trade: str, session: Session):
    """Block the other party across groups without changing any reservation."""
    db, uid, _ = session
    rows = await db.query(
        """INSERT INTO blocks(actor,target)
        SELECT ?,CASE WHEN t.party_a=? THEN t.party_b ELSE t.party_a END
        FROM trades t JOIN meetings m ON m.id=t.meeting_id
        JOIN memberships a ON a.group_id=m.group_id AND a.uid=? AND a.status='approved'
        JOIN profiles p ON p.uid=a.uid AND p.active=1
        WHERE t.id=? AND a.uid IN (t.party_a,t.party_b)
        ON CONFLICT(actor,target) DO UPDATE SET actor=excluded.actor RETURNING actor""",
        uid,
        uid,
        uid,
        trade,
    )
    if not rows:
        raise HTTPException(404, "Trueque no disponible")
    return {"blocked": True}


@router.delete("/{trade}/block")
async def unblock(trade: str, session: Session):
    """Remove only the caller's block. A reciprocal block remains effective."""
    db, uid, _ = session
    await db.query(
        """DELETE FROM blocks WHERE actor=? AND target IN (
        SELECT CASE WHEN party_a=? THEN party_b ELSE party_a END FROM trades
        WHERE id=? AND ? IN (party_a,party_b))""",
        uid,
        uid,
        trade,
        uid,
    )
    return {"blocked": False}


async def purge(db: Database) -> int:
    """Delete at most 5,000 rows per run. Never remove trade lines or agreements."""
    deleted = 0
    for _ in range(10):
        rows = await db.query("""DELETE FROM messages WHERE id IN (
          SELECT msg.id FROM messages msg JOIN trades t ON t.id=msg.trade_id
          JOIN meetings m ON m.id=t.meeting_id
          WHERE t.status IN ('cancelled','rejected') OR m.status='cancelled'
             OR t.chat_until<=unixepoch() OR m.ends+172800<=unixepoch()
          LIMIT 500) RETURNING id""")
        deleted += len(rows)
        if len(rows) < 500:
            break
    return deleted
