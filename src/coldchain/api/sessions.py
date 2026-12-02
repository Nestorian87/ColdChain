"""Short-lived role sessions for the isolated local workshop."""

import hashlib
import hmac
import time
from enum import StrEnum
from secrets import token_hex

from fastapi import Cookie, HTTPException, Request


class Role(StrEnum):
    BUYER = "buyer"
    CARRIER = "carrier"


COOKIE = "coldchain_session"
TTL_SECONDS = 7200


class DemoSessions:
    def __init__(self, secret: str):
        self.secret = secret.encode()

    def issue(self, role: Role) -> str:
        payload = f"{role.value}.{int(time.time()) + TTL_SECONDS}.{token_hex(12)}"
        return f"{payload}.{self._sign(payload)}"

    def parse(self, token: str | None) -> Role:
        if token:
            try:
                role, expires, nonce, signature = token.split(".")
                payload = f"{role}.{expires}.{nonce}"
                if hmac.compare_digest(self._sign(payload), signature) and int(expires) > time.time():
                    return Role(role)
            except ValueError:
                pass
        raise HTTPException(401, "SESSION_REQUIRED")

    def _sign(self, payload: str) -> str:
        return hmac.new(self.secret, payload.encode(), hashlib.sha256).hexdigest()


def active_role(request: Request, coldchain_session: str | None = Cookie(default=None)) -> Role:
    return request.app.state.sessions.parse(coldchain_session)
