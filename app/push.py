"""Reminders as browser push notifications, for the PWA.

The browser gives the page a subscription (an endpoint at its push service
and keys); the page hands it to us; a reminder is encrypted for those keys and
posted to the endpoint, signed with our VAPID key. The key pair is made on the
first start and kept in the data dir: a new one would orphan every
subscription.

The endpoint comes from the page, so the server would post wherever it says:
only the known push services are accepted.
"""

import asyncio
import json
import logging
from pathlib import Path
from urllib.parse import urlparse

import aiohttp
from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid02, b64urlencode
from pywebpush import WebPushException, webpush_async

from app.db import Store

log = logging.getLogger("reminders.push")

PUSH_SERVICES = (
    "fcm.googleapis.com",  # Chrome, Edge, Android
    "push.services.mozilla.com",  # Firefox
    "push.apple.com",  # Safari, iOS home-screen apps
    "notify.windows.com",
)
MAX_ENDPOINT_CHARS = 1024
MAX_KEY_CHARS = 256
# A reminder that couldn't be delivered in 4 hours is stale: Telegram has it anyway.
TTL_SECONDS = 4 * 3600


def endpoint_ok(endpoint: object) -> bool:
    if not isinstance(endpoint, str) or len(endpoint) > MAX_ENDPOINT_CHARS:
        return False
    url = urlparse(endpoint)
    host = (url.hostname or "").lower()
    return url.scheme == "https" and any(host == s or host.endswith("." + s) for s in PUSH_SERVICES)


def keys_ok(keys: object) -> bool:
    return isinstance(keys, dict) and all(
        isinstance(keys.get(k), str) and 0 < len(keys[k]) <= MAX_KEY_CHARS for k in ("p256dh", "auth")
    )


class Push:
    def __init__(self, store: Store, session: aiohttp.ClientSession, key_path: Path, subject: str):
        self.store = store
        self.session = session
        # Who to contact about our pushes: an https URL or a mailto:.
        self.subject = subject
        if key_path.exists():
            self.vapid = Vapid02.from_file(str(key_path))
        else:
            self.vapid = Vapid02()
            self.vapid.generate_keys()
            self.vapid.save_key(str(key_path))
            key_path.chmod(0o600)
            log.info("Made a VAPID key: %s", key_path)
        raw = self.vapid.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        # What the page passes to pushManager.subscribe as applicationServerKey.
        self.public_key = b64urlencode(raw)

    async def send(self, user_id: int, payload: dict) -> int:
        """To every browser the person subscribed, all at once (one slow push
        service mustn't delay the rest, or Telegram); how many took it."""
        results = await asyncio.gather(*(self._send_one(user_id, sub, payload) for sub in self.store.subscriptions_of(user_id)))
        return sum(results)

    async def _send_one(self, user_id: int, sub: dict, payload: dict) -> bool:
        info = {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}}
        try:
            await webpush_async(
                info, json.dumps(payload, ensure_ascii=False),
                vapid_private_key=self.vapid, vapid_claims={"sub": self.subject},
                ttl=TTL_SECONDS, headers={"Urgency": "high"},
                timeout=aiohttp.ClientTimeout(total=10),  # type: ignore[arg-type]
                aiohttp_session=self.session,
            )
            return True
        except WebPushException as e:
            status = getattr(e.response, "status", None)
            if status in (404, 410):
                # Unsubscribed or expired: it won't come back.
                self.store.drop_subscription(sub["endpoint"])
                log.info("Dropped a gone subscription of %s", user_id)
            else:
                log.warning("Push to %s failed: %s", user_id, status or type(e).__name__)
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            log.warning("Push to %s failed: %s", user_id, type(e).__name__)
        return False
