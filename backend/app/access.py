from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Forbidden, NotFound
from app.models import Incident, Membership, User


def check_project(db: Session, user: User, project_id: str, owner: bool = False) -> str:
    role = db.scalar(
        select(Membership.role).where(Membership.project_id == project_id, Membership.user_id == user.id)
    )
    if role is None:  # do not reveal that the project exists
        raise NotFound("Project not found.")
    if owner and role != "owner":
        raise Forbidden("Only an owner of the project can do this.")
    return role


def incident_for(db: Session, user: User, incident_id: str) -> Incident:
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise NotFound("Incident not found.")
    check_project(db, user, incident.project_id)
    return incident
