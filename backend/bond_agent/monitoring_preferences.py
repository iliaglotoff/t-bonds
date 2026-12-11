"""Persist monitoring drafts, not execution permissions or scheduler jobs.

The existing SQLite CAS protects against overwrites from a second device. Records
are scoped to owner + environment + account and never reuse the profile snapshot.
Activation will require an explicit migration/consent step when the worker exists.
"""
from dataclasses import dataclass
from typing import Any

from bond_agent.auth import AuthStore


@dataclass(frozen=True)
class MonitoringPreferencesRecord:
    settings: dict[str, Any] | None
    revision: int
    updated_at: float
    activated: bool = False


class MonitoringPreferencesStore:
    def __init__(self, auth: AuthStore, user_id: str, environment: str, account_id: str):
        self.auth = auth
        self.user_id = user_id
        self.name = f"monitoring-settings:{environment}:{account_id}"

    def read(self) -> MonitoringPreferencesRecord:
        value = self.auth.read_state(self.user_id, self.name)
        payload = value["state"]
        activated = bool(payload and payload.pop("_activated", False))
        return MonitoringPreferencesRecord(payload, value["revision"], value["updated_at"], activated)

    def save(self, settings: dict[str, Any], revision: int, activate: bool | None = None) -> MonitoringPreferencesRecord:
        active = self.read().activated if activate is None else activate
        self.auth.write_state(self.user_id, {**settings, "_activated": bool(active and settings.get("enabled"))}, revision, self.name)
        return self.read()
