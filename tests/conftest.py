import os

import pytest
from cryptography.fernet import Fernet

# Set before anything imports the app: it refuses to start without these.
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("SECRET_KEY", "test-secret-key-not-for-real-use-0123456789")
os.environ.setdefault("TOTP_ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("ARGON2_MEMORY_KIB", "1024")  # fast hashing in tests only
os.environ.setdefault("ARGON2_TIME_COST", "1")


@pytest.fixture(scope="session")
def database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    return url
