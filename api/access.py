from typing import Annotated, Literal, Protocol

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from .firebase import Firebase


class Database(Protocol):
    async def query(self, sql: str, *params: str | int) -> list[dict]: ...


class Access:
    def __init__(self, db: Database, auth: Firebase):
        self.db = db
        self.auth = auth


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Profile(Input):
    alias: str = Field(min_length=1, max_length=60)
    zone: str | None = Field(default=None, min_length=1, max_length=100)


class Join(Input):
    accept_rules: StrictBool


class Change(Input):
    revision: StrictInt = Field(ge=1, le=2**53 - 1)


class Decision(Change):
    status: Literal["approved", "rejected", "suspended", "revoked"]
    reason: str = Field(min_length=1, max_length=300)


class Role(Change):
    role: Literal["member", "organizer", "contributor"]
    can_review: StrictBool = False


class Account(Input):
    active: StrictBool


router = APIRouter(prefix="/v1", tags=["Acceso"])
bearer = HTTPBearer(auto_error=False)


async def identity(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
):
    if not credentials:
        raise HTTPException(
            401, "Se requiere una sesión", headers={"WWW-Authenticate": "Bearer"}
        )
    if not request.app.state.access:
        raise HTTPException(503, "Acceso sin configurar")
    access = request.app.state.access(request)
    return access.db, await access.auth.verify(credentials.credentials)


async def active(session: Annotated[tuple[Database, str], Depends(identity)]):
    db, uid = session
    rows = await db.query("SELECT active,admin FROM profiles WHERE uid=?", uid)
    if not rows or not rows[0]["active"]:
        raise HTTPException(403, "Perfil inexistente o suspendido")
    return db, uid, bool(rows[0]["admin"])


FIELDS = "group_id,status,role,can_review,requested_at,rules_at,revision"
ADMIN = "EXISTS(SELECT 1 FROM profiles WHERE uid=? AND active=1 AND admin=1)"
REVIEW = f"""({ADMIN} OR EXISTS(
  SELECT 1 FROM memberships a JOIN profiles p ON a.uid=p.uid
  WHERE a.uid=? AND p.active=1 AND a.group_id=? AND a.status='approved'
    AND a.role='organizer' AND a.can_review=1))"""


def changed(rows):
    if not rows:
        raise HTTPException(409, "Estado o revisión no vigente. Actualizá la consulta.")
    return rows[0]


@router.put("/me")
async def save_profile(
    body: Profile, session: Annotated[tuple[Database, str], Depends(identity)]
):
    db, uid = session
    rows = await db.query(
        """INSERT INTO profiles(uid,alias,zone) VALUES(?,?,?)
          ON CONFLICT(uid) DO UPDATE SET alias=excluded.alias,zone=excluded.zone
          WHERE profiles.active=1 RETURNING uid,alias,zone""",
        uid,
        body.alias,
        body.zone,
    )
    if not rows:
        raise HTTPException(403, "Cuenta suspendida")
    return rows[0]


@router.get("/me")
async def me(session: Annotated[tuple[Database, str, bool], Depends(active)]):
    db, uid, _ = session
    rows = await db.query(
        "SELECT uid,alias,zone,admin FROM profiles WHERE uid=? AND active=1", uid
    )
    if not rows:
        raise HTTPException(403)
    return rows[0] | {
        "memberships": await db.query(
            f"SELECT {FIELDS} FROM memberships WHERE uid=? ORDER BY group_id", uid
        )
    }


@router.get("/me/notifications")
async def notifications(
    session: Annotated[tuple[Database, str, bool], Depends(active)],
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    unread: bool = False,
):
    db, uid, _ = session
    return await db.query(
        """SELECT event_id,kind,ref,created_at,read_at FROM notifications
           WHERE recipient=? AND (?=0 OR read_at IS NULL)
           ORDER BY created_at DESC,event_id DESC LIMIT 50 OFFSET ?""",
        uid,
        int(unread),
        (page - 1) * 50,
    )


@router.put("/me/notifications/{event}/read")
async def mark_read(
    event: str, session: Annotated[tuple[Database, str, bool], Depends(active)]
):
    db, uid, _ = session
    rows = await db.query(
        """UPDATE notifications SET read_at=coalesce(read_at,unixepoch())
        WHERE recipient=? AND event_id=?
        AND EXISTS(SELECT 1 FROM profiles WHERE uid=? AND active=1)
        RETURNING event_id,read_at""",
        uid,
        event,
        uid,
    )
    if not rows:
        raise HTTPException(404, "Aviso no disponible")
    return rows[0]


@router.post("/groups/{group}/membership", status_code=201)
async def join(
    group: str,
    body: Join,
    session: Annotated[tuple[Database, str, bool], Depends(active)],
):
    db, uid, _ = session
    if not body.accept_rules:
        raise HTTPException(422, "Aceptá las reglas para solicitar ingreso")
    return changed(
        await db.query(
            f"""
        INSERT INTO memberships(group_id,uid,requested_at,rules_at,changed_by)
        SELECT id,?,unixepoch(),unixepoch(),? FROM groups WHERE id=? AND integrated=1
          AND EXISTS(SELECT 1 FROM profiles WHERE uid=? AND active=1)
        ON CONFLICT(group_id,uid) DO UPDATE SET status='pending',revision=revision+1,
          requested_at=unixepoch(),rules_at=unixepoch(),changed_by=excluded.uid,
          internal_reason=NULL,role='member',can_review=0
        WHERE memberships.status='withdrawn' RETURNING {FIELDS}""",
            uid,
            uid,
            group,
            uid,
        )
    )


@router.delete("/groups/{group}/membership")
async def withdraw(
    group: str,
    revision: Annotated[int, Query(ge=1, le=2**53 - 1)],
    session: Annotated[tuple[Database, str, bool], Depends(active)],
):
    db, uid, _ = session
    return changed(
        await db.query(
            f"""UPDATE memberships SET status='withdrawn',revision=revision+1,
        changed_by=?,internal_reason=NULL WHERE uid=? AND group_id=? AND status='pending' AND revision=?
        AND EXISTS(SELECT 1 FROM profiles WHERE uid=? AND active=1) RETURNING {FIELDS}""",
            uid,
            uid,
            group,
            revision,
            uid,
        )
    )


async def reviewer(
    group: str, session: Annotated[tuple[Database, str, bool], Depends(active)]
):
    db, uid, _ = session
    if not await db.query(f"SELECT 1 AS allowed WHERE {REVIEW}", uid, uid, group):
        raise HTTPException(403, "Sin permiso de revisión en este grupo")
    return session


@router.get("/groups/{group}/memberships")
async def queue(
    group: str,
    session: Annotated[tuple[Database, str, bool], Depends(reviewer)],
    status: Literal[
        "pending", "approved", "suspended", "revoked", "rejected"
    ] = "pending",
):
    db, uid, _ = session
    return await db.query(
        f"""SELECT m.uid,p.alias,m.status,m.revision,m.requested_at,m.rules_at,m.role,m.can_review
        FROM memberships m JOIN profiles p ON m.uid=p.uid
        WHERE m.group_id=? AND m.status=? AND p.active=1 AND {REVIEW}
        ORDER BY m.requested_at,m.uid""",
        group,
        status,
        uid,
        uid,
        group,
    )


@router.patch("/groups/{group}/memberships/{target}")
async def decide(
    group: str,
    target: str,
    body: Decision,
    session: Annotated[tuple[Database, str, bool], Depends(reviewer)],
):
    db, uid, admin = session
    if target == uid or (body.status == "revoked" and not admin):
        raise HTTPException(403, "Decisión no permitida")
    previous = {
        "approved": "pending",
        "rejected": "pending",
        "suspended": "approved",
        "revoked": "approved",
    }[body.status]
    return changed(
        await db.query(
            f"""UPDATE memberships SET status=?,revision=revision+1,
        changed_by=?,internal_reason=?,role='member',can_review=0
        WHERE group_id=? AND uid=? AND revision=?
        AND (status=? OR ({ADMIN} AND status IN ('suspended','revoked','rejected') AND ?='approved'))
        AND EXISTS(SELECT 1 FROM profiles WHERE uid=? AND active=1 AND (admin=0 OR {ADMIN}))
        AND EXISTS(SELECT 1 FROM groups WHERE id=? AND integrated=1)
        AND rules_at IS NOT NULL AND {REVIEW} RETURNING {FIELDS}""",
            body.status,
            uid,
            body.reason,
            group,
            target,
            body.revision,
            previous,
            uid,
            body.status,
            target,
            uid,
            group,
            uid,
            uid,
            group,
        )
    )


@router.put("/groups/{group}/memberships/{target}/role")
async def role(
    group: str,
    target: str,
    body: Role,
    session: Annotated[tuple[Database, str, bool], Depends(active)],
):
    db, uid, admin = session
    if not admin or target == uid:
        raise HTTPException(403)
    if body.can_review and body.role != "organizer":
        raise HTTPException(422, "Solo se delega en organizadores")
    return changed(
        await db.query(
            f"""UPDATE memberships SET role=?,can_review=?,revision=revision+1,
        changed_by=?,internal_reason=? WHERE group_id=? AND uid=? AND status='approved'
        AND revision=? AND {ADMIN} RETURNING {FIELDS}""",
            body.role,
            int(body.can_review),
            uid,
            f"role={body.role}, can_review={body.can_review}",
            group,
            target,
            body.revision,
            uid,
        )
    )


@router.put("/accounts/{target}/active")
async def toggle_account(
    target: str,
    body: Account,
    session: Annotated[tuple[Database, str, bool], Depends(active)],
):
    db, uid, admin = session
    if not admin or target == uid:
        raise HTTPException(403)
    return changed(
        await db.query(
            f"""UPDATE profiles SET active=? WHERE uid=? AND admin=0
        AND {ADMIN} RETURNING uid,active""",
            int(body.active),
            target,
            uid,
        )
    )
