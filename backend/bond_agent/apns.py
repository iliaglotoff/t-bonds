"""APNs provider connection. Device tokens and signing keys stay server-side."""
import time

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, EllipticCurvePrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from . import push_text
from .config import Settings


class APNs:
    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.settings = settings
        self.client = client
        key = load_pem_private_key(settings.apns_key_path.read_bytes(), password=None)
        if not isinstance(key, EllipticCurvePrivateKey) or not isinstance(key.curve, SECP256R1):
            raise ValueError("APNs requires an ES256 signing key")
        self.key = key
        self._token = ""
        self._issued = 0

    def _authorization(self, now: float) -> str:
        if not self._token or now - self._issued >= 45 * 60:
            self._token = jwt.encode({"iss": self.settings.apns_team_id, "iat": int(now)}, self.key,
                                     algorithm="ES256", headers={"kid": self.settings.apns_key_id})
            self._issued = now
        return "bearer " + self._token

    async def send(self, row: dict) -> tuple[str, float | None]:
        development = row["environment"] == "development"
        if development and not self.settings.apns_allow_development:
            return "failed", None
        host = "api.sandbox.push.apple.com" if development else "api.push.apple.com"
        now = time.time()
        title, body = push_text.alert(row["kind"], row.get("payload"))
        try:
            response = await self.client.post(
                f"https://{host}/3/device/{row['token']}",
                headers={"authorization": self._authorization(now), "apns-topic": self.settings.apns_topic,
                         "apns-push-type": "alert", "apns-priority": "10", "apns-id": row["id"],
                         "apns-collapse-id": row["event_id"], "apns-expiration": str(int(now + 3600))},
                json={"aps": {"alert": {"title": title, "body": body}, "sound": "default"},
                      "event_id": row["event_id"]},
            )
        except httpx.TransportError:
            return "pending", None
        if response.status_code == 200:
            return "accepted", None
        if response.status_code == 410:
            return "expired", None
        if response.status_code == 429 or response.status_code >= 500:
            retry = response.headers.get("retry-after", "")
            return "pending", float(retry) if retry.isascii() and retry.isdigit() and len(retry) <= 7 else None
        return "failed", None
