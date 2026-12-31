"""Single-use WebAuthn challenges.

Held in memory, like the rate limits: correct while the API runs as one container.
"""

import time
import uuid

from app.core.exceptions import BadRequestError

TTL_SECONDS = 5 * 60
_MAX = 10_000
_issued: dict[bytes, tuple[uuid.UUID | None, float]] = {}


def remember(challenge: bytes, user_id: uuid.UUID | None = None) -> None:
    now = time.monotonic()
    if len(_issued) >= _MAX:
        for key in [k for k, (_, expires) in _issued.items() if expires < now]:
            del _issued[key]
        while len(_issued) >= _MAX:  # still full: drop the oldest
            del _issued[next(iter(_issued))]
    _issued[challenge] = (user_id, now + TTL_SECONDS)


def use(challenge: bytes, user_id: uuid.UUID | None = None) -> None:
    """Spend a challenge we issued for this purpose, or refuse."""
    found = _issued.pop(challenge, None)
    if found is None or found[0] != user_id or found[1] < time.monotonic():
        raise BadRequestError("This passkey request expired. Try again")
