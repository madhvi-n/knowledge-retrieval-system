"""Two-step codes from an authenticator app (RFC 6238: 6 digits, 30 seconds)."""

import time

import pyotp

from api.security import same_secret

ISSUER = "Retriv"


def new_secret() -> str:
    return pyotp.random_base32()


def provisioning_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=ISSUER)


def check_code(secret: str, code: str, last_step: int | None, now: float | None = None) -> int | None:
    """The time step the code belongs to, or None when it is wrong or was already used.

    Accepts the previous, current and next 30-second step to allow for clock drift.
    """
    code = code.strip().replace(" ", "")
    if not (code.isdigit() and len(code) == 6):
        return None
    totp = pyotp.TOTP(secret)
    current = int((time.time() if now is None else now) // totp.interval)
    for step in (current - 1, current, current + 1):
        if same_secret(code, totp.generate_otp(step)) and (last_step is None or step > last_step):
            return step
    return None
