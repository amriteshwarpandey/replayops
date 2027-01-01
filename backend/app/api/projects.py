from fastapi import APIRouter, WebSocket
from sqlalchemy import select

from app.access import check_project
from app.core.db import SessionLocal, utcnow
from app.core.errors import AppError, Conflict, NotFound
from app.core.realtime import hub
from app.core.security import DB, CurrentUser, new_secret, websocket_user
from app.models import IngestKey, Membership, Project, User
from app.schemas import KeyCreated, KeyIn, KeyOut, MemberIn, ProjectIn, ProjectOut

router = APIRouter(prefix="/projects", tags=["projects"])


@router.get("")
def my_projects(db: DB, user: CurrentUser) -> list[ProjectOut]:
    rows = db.execute(
        select(Project, Membership.role)
        .join(Membership, Membership.project_id == Project.id)
        .where(Membership.user_id == user.id)
        .order_by(Project.created_at)
    )
    return [ProjectOut(id=p.id, name=p.name, role=role) for p, role in rows]


@router.post("", status_code=201)
def new_project(body: ProjectIn, db: DB, user: CurrentUser) -> ProjectOut:
    project = Project(name=body.name)
    db.add(project)
    db.flush()
    db.add(Membership(project_id=project.id, user_id=user.id, role="owner"))
    db.commit()
    return ProjectOut(id=project.id, name=project.name, role="owner")


@router.put("/{project_id}/members")
def set_member(project_id: str, body: MemberIn, db: DB, user: CurrentUser) -> dict:
    check_project(db, user, project_id, owner=True)
    member = db.scalar(select(User).where(User.email == body.email.lower()))
    if member is None:
        raise NotFound("No account uses this email. Ask them to sign up first.")
    if member.id == user.id:
        raise Conflict("You cannot change your own role.")
    link = db.scalar(
        select(Membership).where(Membership.project_id == project_id, Membership.user_id == member.id)
    )
    if link:
        link.role = body.role
    else:
        db.add(Membership(project_id=project_id, user_id=member.id, role=body.role))
    db.commit()
    return {"name": member.name, "email": member.email, "role": body.role}


@router.get("/{project_id}/keys")
def keys(project_id: str, db: DB, user: CurrentUser) -> list[KeyOut]:
    check_project(db, user, project_id)
    return db.scalars(
        select(IngestKey).where(IngestKey.project_id == project_id).order_by(IngestKey.created_at.desc())
    ).all()


@router.post("/{project_id}/keys", status_code=201)
def new_key(project_id: str, body: KeyIn, db: DB, user: CurrentUser) -> KeyCreated:
    """The key is in this response only."""
    check_project(db, user, project_id, owner=True)
    secret, digest = new_secret("rpl")
    key = IngestKey(project_id=project_id, name=body.name, hint=secret[-4:], key_hash=digest)
    db.add(key)
    db.commit()
    return KeyCreated(**KeyOut.model_validate(key).model_dump(), key=secret)


@router.delete("/{project_id}/keys/{key_id}", status_code=204)
def revoke_key(project_id: str, key_id: str, db: DB, user: CurrentUser) -> None:
    check_project(db, user, project_id, owner=True)
    key = db.get(IngestKey, key_id)
    if key is None or key.project_id != project_id:
        raise NotFound("Key not found.")
    key.revoked_at = key.revoked_at or utcnow()
    db.commit()


@router.websocket("/{project_id}/ws")
async def live(ws: WebSocket, project_id: str) -> None:
    user = websocket_user(ws)
    try:
        if user is None:
            raise NotFound("")
        with SessionLocal() as db:
            check_project(db, user, project_id)
    except AppError:
        await ws.close(code=4401)
        return
    await hub.serve(ws, [f"project:{project_id}"])
