"""Password rules and hashing, session tokens, CSRF tokens and TOTP secret encryption."""

import hashlib
import hmac
import re
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.fernet import Fernet, MultiFernet

from api.common_passwords import COMMON_BASES, KEYBOARD_RUNS
from api.config import Settings

MIN_PASSWORD_LENGTH = 12


def make_hasher(settings: Settings) -> PasswordHasher:
    """Argon2id, the argon2-cffi default type."""
    return PasswordHasher(time_cost=settings.argon2_time_cost, memory_cost=settings.argon2_memory_kib, parallelism=2)


def hash_password(hasher: PasswordHasher, password: str) -> str:
    return hasher.hash(password)


def verify_password(hasher: PasswordHasher, stored_hash: str, password: str) -> bool:
    try:
        return hasher.verify(stored_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def password_problems(password: str, *, email: str = "", name: str = "") -> list[str]:
    """Plain-English reasons a password is not allowed. Empty means it is fine."""
    problems = []
    if len(password) < MIN_PASSWORD_LENGTH:
        problems.append(f"Use at least {MIN_PASSWORD_LENGTH} characters.")
    lowered = password.lower()
    letters = re.sub(r"^[^a-z]+|[^a-z]+$", "", lowered)  # strip digits and symbols at the ends
    if (
        letters in COMMON_BASES
        or lowered in COMMON_BASES
        or any(run in lowered for run in KEYBOARD_RUNS)
        or len(set(lowered)) <= 3
    ):
        problems.append("That password is too common. Choose something harder to guess.")
    local = email.split("@")[0].lower()
    parts = [p for p in re.split(r"\W+", name.lower()) if len(p) >= 4]
    if (len(local) >= 4 and local in lowered) or any(p in lowered for p in parts):
        problems.append("Don't use your name or email address in your password.")
    return problems


def new_token() -> str:
    """256 bits, URL safe. Used for session cookies and setup or reset links."""
    return secrets.token_urlsafe(32)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def csrf_token(secret_key: str, session_id: str) -> str:
    return hmac.new(secret_key.encode(), f"csrf:{session_id}".encode(), hashlib.sha256).hexdigest()


def same_secret(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


class SecretBox:
    """Encrypts the TOTP secrets stored in the database.

    `key` is one Fernet key, or several separated by commas. The first one encrypts; every one decrypts. To rotate:
    put the new key first, run `python -m api.users reencrypt-totp` (it rewrites every stored secret with the first
    key), then drop the old key."""

    def __init__(self, key: str):
        keys = [Fernet(k.strip().encode()) for k in key.split(",") if k.strip()]
        if not keys:
            raise ValueError("TOTP_ENCRYPTION_KEY has no key in it")
        self._fernet = MultiFernet(keys)

    def encrypt(self, plain: str) -> str:
        return self._fernet.encrypt(plain.encode()).decode()

    def decrypt(self, token: str) -> str:
        return self._fernet.decrypt(token.encode()).decode()

    def reencrypt(self, token: str) -> str:
        """The same secret, encrypted with the first key."""
        return self._fernet.rotate(token.encode()).decode()
