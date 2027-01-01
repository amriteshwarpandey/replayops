"""Load a demo project with three incidents: python -m app.seed"""

from datetime import timedelta

from sqlalchemy import select

from app.config import settings
from app.core.db import SessionLocal, session_scope, utcnow
from app.core.security import hash_password, hash_secret
from app.demo import Shop
from app.models import Incident, IngestKey, Membership, Project, User
from app.pipeline import clean, close_quiet_incidents, process_events

EMAIL, PASSWORD = "demo@example.com", "demo-password"
DEMO_KEY = "rpl_demo-key-for-local-use-only"  # used by app/simulator.py


def seed() -> None:
    if settings.is_production:
        raise SystemExit("The demo account has a public password, so it is not created in production.")
    with SessionLocal() as db:
        if db.scalar(select(User.id).where(User.email == EMAIL)):
            print("Demo data is already there.")
            return
        user = User(email=EMAIL, name="Demo Engineer", password_hash=hash_password(PASSWORD))
        project = Project(name="Shop production")
        db.add_all([user, project])
        db.flush()
        db.add(Membership(project_id=project.id, user_id=user.id, role="owner"))
        db.add(
            IngestKey(
                project_id=project.id,
                name="Demo services",
                hint=DEMO_KEY[-4:],
                key_hash=hash_secret(DEMO_KEY),
            )
        )
        db.commit()
        project_id = project.id
    now = utcnow()
    days = [
        Shop(now - timedelta(days=4, hours=3), 11).quiet(25).redis_outage(25).quiet(25, at=40),
        Shop(now - timedelta(hours=9), 12).quiet(25).redis_outage(25, 10).quiet(25, at=36),
        Shop(now - timedelta(minutes=40), 13).quiet(30).payment_slowdown(30).quiet(30, at=52),
    ]
    for shop in days:
        events = sorted(shop.events, key=lambda e: e["ts"])
        for i in range(0, len(events), 100):
            process_events(project_id, [clean(e) for e in events[i : i + 100]])
    with session_scope() as db:  # as if they had been found when they happened
        for incident in db.scalars(select(Incident)):
            incident.created_at = incident.started_at
    close_quiet_incidents()
    print(f"Demo data loaded. Sign in with {EMAIL} / {PASSWORD}")
    print("Run `python -m app.simulator` for live events.")


if __name__ == "__main__":
    seed()
