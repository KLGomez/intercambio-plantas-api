import json
import re
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import Field, StrictBool, StrictInt
from starlette.concurrency import run_in_threadpool

from .access import Change, Database, Input, active, changed
from .meetings import zone_key
from .photos import Photos

router = APIRouter(prefix="/v1", tags=["Álbum"])
Session = Annotated[tuple[Database, str, bool], Depends(active)]
GroupId = Annotated[str, Field(min_length=1, max_length=100)]
CATEGORIES = {
    "plant": "planta",
    "cutting": "gajo esqueje",
    "seeds": "semillas",
    "pot": "maceta",
    "supply": "insumo",
}


class Listing(Input):
    upload_id: str = Field(pattern="^[a-f0-9]{32}$")
    name: str | None = Field(default=None, min_length=1, max_length=80)
    botanical: str | None = Field(default=None, min_length=1, max_length=100)
    category: Literal["plant", "cutting", "seeds", "pot", "supply"]
    unit: str = Field(min_length=1, max_length=40)
    quantity: StrictInt = Field(default=1, ge=1, le=100000)
    groups: list[GroupId] = Field(min_length=1, max_length=50)
    public: StrictBool = False


class State(Change):
    status: Literal["paused", "active", "archived"]


class Review(Change):
    decision: Literal["approve", "hide", "withdraw"]


def words(value: str):
    return [
        word
        for word in re.findall(r"[a-z0-9ñ]+", zone_key(value))
        if word not in {"de", "del", "la", "el", "las", "los", "para", "y"}
    ]


def media(request: Request) -> Photos:
    if request.app.state.photos is None:
        raise HTTPException(503, "Almacenamiento de fotos sin configurar")
    return request.app.state.photos


MEMBER = """SELECT a.group_id FROM memberships a JOIN profiles p ON a.uid=p.uid
    JOIN groups g ON g.id=a.group_id
    WHERE p.active=1 AND g.integrated=1 AND a.uid=? AND a.status='approved'"""
VISIBLE = """FROM items i JOIN item_groups ig ON ig.item_id=i.id
  JOIN groups g ON g.id=ig.group_id JOIN profiles p ON p.uid=i.owner
  JOIN memberships own ON own.uid=i.owner AND own.group_id=g.id
  JOIN photo_slots s ON s.item_id=i.id
  WHERE g.id=? AND g.integrated=1 AND p.active=1 AND own.status='approved'
  AND ig.hidden=0 AND i.status='active' AND i.available>0"""
PUBLIC = " AND ig.opted_in=1 AND ig.reviewed_version=i.version"
PERSONAL = "id,name,botanical,category,unit,available,reserved,delivered,status,version"


@router.get("/me/album")
async def album(session: Session):
    db, uid, _ = session
    items = await db.query(
        f"SELECT {PERSONAL} FROM items WHERE owner=? AND status!='archived' ORDER BY rowid DESC",
        uid,
    )
    used = await db.query(
        "SELECT count(*) AS n FROM photo_slots WHERE owner=? AND (item_id IS NOT NULL OR expires_at>unixepoch())",
        uid,
    )
    return {"items": items, "used": used[0]["n"], "limit": 20}


async def webp(request: Request):
    if request.headers.get("content-type") != "image/webp":
        raise HTTPException(415)
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > 4 * 1024 * 1024:
            raise HTTPException(413)
        data.extend(chunk)
    if len(data) < 16 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise HTTPException(422, "Se requiere una imagen WebP")
    return bytes(data)


@router.put("/me/album/{item}/photo")
async def replace_photo(
    item: str,
    revision: Annotated[int, Query(ge=1, le=2**53 - 1)],
    request: Request,
    session: Session,
):
    db, uid, _ = session
    store = media(request)
    conditions = f"""owner=? AND item_id=? AND EXISTS(SELECT 1 FROM items i WHERE i.id=?
      AND i.version=? AND i.reserved=0 AND i.status!='archived')
      AND EXISTS(SELECT 1 FROM item_groups WHERE item_id=? AND group_id IN ({MEMBER}))"""
    params = (uid, item, item, revision, item, uid)
    changed(await db.query(f"SELECT slot FROM photo_slots WHERE {conditions}", *params))
    key = uuid4().hex
    data = await webp(request)
    await run_in_threadpool(store.save, key, data)
    rows = await db.query(
        f"""UPDATE photo_slots SET detail_id=?,preview_id=NULL,version=version+1
        WHERE {conditions} RETURNING slot""",
        key,
        *params,
    )
    if not rows:
        await db.query(
            "INSERT INTO media_cleanup(asset_id,retry_at) VALUES(?,unixepoch())", key
        )
    return {**changed(rows), "version": revision + 1}


@router.post("/me/photos", status_code=201)
async def upload(request: Request, session: Session):
    db, uid, _ = session
    store = media(request)
    if not await db.query(MEMBER, uid):
        raise HTTPException(403)
    data = await webp(request)
    key = uuid4().hex
    await db.query(
        "DELETE FROM photo_slots WHERE owner=? AND expires_at<=unixepoch()", uid
    )
    rows = await db.query(
        f"""WITH RECURSIVE slots(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM slots WHERE n<20)
      INSERT INTO photo_slots(owner,slot,detail_id,expires_at)
      SELECT ?,n,?,unixepoch()+900 FROM slots WHERE EXISTS({MEMBER})
        AND n NOT IN (SELECT slot FROM photo_slots WHERE owner=?) ORDER BY n LIMIT 1
      RETURNING expires_at""",
        uid,
        key,
        uid,
        uid,
    )
    if not rows:
        raise HTTPException(409, "No quedan espacios disponibles")
    try:
        await run_in_threadpool(store.save, key, bytes(data))
    except Exception:
        await db.query(
            "DELETE FROM photo_slots WHERE owner=? AND detail_id=? AND item_id IS NULL",
            uid,
            key,
        )
        raise
    return {"upload_id": key, **rows[0]}


@router.post("/me/album")
async def publish(body: Listing, session: Session):
    db, uid, _ = session
    groups = sorted(set(body.groups))
    name = body.name or "No sé cómo se llama"
    terms = sorted(
        set(words(f"{name} {body.botanical or ''} {CATEGORIES[body.category]}"))
    )
    result = await db.query(
        f"""INSERT INTO items(id,owner,name,botanical,category,unit,available,initial_groups,search_terms,public_opt_in)
       SELECT detail_id,owner,?,?,?,?,?,?,?,? FROM photo_slots
       WHERE owner=? AND detail_id=? AND item_id IS NULL AND expires_at>unixepoch()
       AND NOT EXISTS(SELECT value FROM json_each(?) EXCEPT {MEMBER})
       ON CONFLICT(id) DO NOTHING RETURNING {PERSONAL}""",
        name,
        body.botanical,
        body.category,
        body.unit,
        body.quantity,
        json.dumps(groups),
        json.dumps(terms),
        int(body.public),
        uid,
        body.upload_id,
        json.dumps(groups),
        uid,
    )
    if result:
        return result[0]
    return changed(
        await db.query(
            f"SELECT {PERSONAL} FROM items WHERE id=? AND owner=? AND status!='archived'",
            body.upload_id,
            uid,
        )
    )


@router.patch("/me/album/{item}")
async def state(item: str, body: State, session: Session):
    db, uid, _ = session
    return changed(
        await db.query(
            f"""UPDATE items SET status=?,version=version+1,
      available=CASE WHEN ?='archived' THEN 0 ELSE available END
      WHERE owner=? AND id=? AND version=? AND status!='archived' AND status<>?
        AND (?!='archived' OR reserved=0) AND (?!='active' OR EXISTS({MEMBER}))
      RETURNING {PERSONAL}""",
            body.status,
            body.status,
            uid,
            item,
            body.revision,
            body.status,
            body.status,
            body.status,
            uid,
        )
    )


MOD = """EXISTS(SELECT 1 FROM profiles p LEFT JOIN memberships a ON a.uid=p.uid
 AND a.group_id=? AND a.status='approved' AND a.role='organizer'
 WHERE p.uid=? AND p.active=1 AND (p.admin=1 OR a.uid IS NOT NULL))"""


@router.patch("/groups/{group}/items/{item}/review")
async def moderate(group: str, item: str, body: Review, session: Session):
    db, uid, _ = session
    return changed(
        await db.query(
            f"""UPDATE item_groups SET hidden=?,
        reviewed_version=CASE WHEN ? THEN ? END
        WHERE group_id=? AND item_id=? AND {MOD} AND (opted_in=1 OR ?=0)
          AND EXISTS(SELECT 1 FROM items WHERE id=? AND version=? AND owner<>?)
        RETURNING hidden,reviewed_version""",
            int(body.decision == "hide"),
            int(body.decision == "approve"),
            body.revision,
            group,
            item,
            group,
            uid,
            int(body.decision == "approve"),
            item,
            body.revision,
            uid,
        )
    )


async def listing(db, group, uid, q, page):
    fields = "i.name,i.category,g.zone,i.id AS photo"
    params = [group]
    query = VISIBLE
    if uid is None:
        query += PUBLIC
    else:
        if not await db.query(f"SELECT 1 WHERE ? IN ({MEMBER})", group, uid):
            raise HTTPException(403)
        fields += ",i.id,i.botanical,i.unit,i.available,i.version,p.alias,ig.opted_in"
        query += f" AND g.id IN ({MEMBER})"
        params.append(uid)
    tokens = words(q or "")
    if q and not tokens:
        raise HTTPException(422, "Ingresá un nombre o categoría")
    # Public search uses only approved names and categories, never private botanical terms.
    if not tokens:
        return {
            "items": await db.query(
                f"SELECT {fields} {query} ORDER BY ig.added_at DESC,i.id LIMIT 12 OFFSET ?",
                *params,
                (page - 1) * 12,
            ),
            "suggestions": [],
        }
    # A single edit can change the first letter or shift it by one position.
    # Limit candidates by group and indexed term before ranking visible fields.
    longest = max(tokens, key=len)
    if len(tokens) == 1 and len(longest) >= 5:
        query += """ AND i.id IN (SELECT item_id FROM item_terms WHERE group_id=?
            AND (term GLOB ? OR term GLOB ? OR term GLOB ? OR term GLOB ?))"""
        params.extend(
            [
                group,
                longest[:1] + "*",
                longest[1:3] + "*",
                "?" + longest[:2] + "*",
                "?" + longest[1:3] + "*",
            ]
        )
    else:
        query += " AND i.id IN (SELECT item_id FROM item_terms WHERE group_id=? AND term GLOB ?)"
        params.extend([group, longest + "*"])
    rows = await db.query(
        f"SELECT {fields} {query} ORDER BY ig.added_at DESC,i.id", *params
    )
    matches = []
    suggestions = set()
    for row in rows:
        names = words(row["name"])
        vocab = names + words(
            CATEGORIES[row["category"]] + " " + (row.get("botanical") or "")
        )
        if all(any(v.startswith(t) for v in vocab) for t in tokens):
            rank = 0 if names == tokens else 1 if all(t in vocab for t in tokens) else 2
            matches.append((rank, row))
        if len(tokens) == 1 and len(tokens[0]) >= 5:
            suggestions.update(
                v for v in vocab if v != tokens[0] and similar(tokens[0], v)
            )
    matches.sort(key=lambda pair: pair[0])
    return {
        "items": [r for _, r in matches[(page - 1) * 12 : page * 12]],
        "suggestions": sorted(suggestions)[:3],
    }


def similar(a, b):
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = next((i for i, c in enumerate(a) if c != b[i]), len(a))
    if len(a) != len(b):
        return a[i:] == b[i + 1 :]
    return (
        a[i + 1 :] == b[i + 1 :]
        or a[i : i + 2] == b[i : i + 2][::-1]
        and a[i + 2 :] == b[i + 2 :]
    )


Search = Annotated[str | None, Query(max_length=100)]
Page = Annotated[int, Query(ge=1, le=100000)]


@router.get("/groups/{group}/items")
async def catalog(group: str, session: Session, q: Search = None, page: Page = 1):
    return await listing(session[0], group, session[1], q, page)


@router.get("/public/groups/{group}/items")
async def public(group: str, request: Request, q: Search = None, page: Page = 1):
    return await listing(request.app.state.access(request).db, group, None, q, page)


@router.get("/groups/{group}/items/{item}/photo")
async def photo(group: str, item: str, request: Request, session: Session):
    db, uid, _ = session
    rows = await db.query(
        f"SELECT s.detail_id {VISIBLE} AND i.id=? AND g.id IN ({MEMBER})",
        group,
        item,
        uid,
    )
    if not rows:
        raise HTTPException(404)
    return await serve(request, rows[0]["detail_id"])


@router.get("/public/groups/{group}/items/{item}/thumbnail")
async def thumbnail(group: str, item: str, request: Request):
    db = request.app.state.access(request).db
    rows = await db.query(
        f"SELECT s.detail_id {VISIBLE} {PUBLIC} AND i.id=?", group, item
    )
    if not rows:
        raise HTTPException(404)
    return await serve(request, rows[0]["detail_id"], True)


async def serve(request, key, small=False):
    try:
        store = media(request)
        data = await run_in_threadpool(store.thumbnail if small else store.read, key)
    except FileNotFoundError as exc:
        raise HTTPException(404) from exc
    return Response(
        data, media_type="image/webp", headers={"Cache-Control": "private, no-store"}
    )
