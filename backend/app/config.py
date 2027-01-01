from app.core.config import CoreSettings


class Settings(CoreSettings):
    # An incident opens when this many entry requests or jobs fail within a minute
    incident_min_failures: int = 3
    # ... and they are at least this share of all entry requests and jobs in that minute.
    incident_min_ratio: float = 0.2
    quiet_minutes: int = 5
    retention_days: int = 30
    max_incident_events: int = 5000


settings = Settings()
