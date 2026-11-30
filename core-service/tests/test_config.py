import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from app.config import Settings


def test_production_rejects_development_secrets():
    with pytest.raises(ValidationError, match="INTERNAL_API_KEY.*JWT_SECRET.*SECRETS_ENCRYPTION_KEY"):
        Settings(
            environment="production",
            internal_api_key="dev-internal-key-change-me",
            jwt_secret="dev-jwt-secret-change-me",
            secrets_encryption_key="",
        )


def test_production_accepts_strong_secrets():
    s = Settings(
        environment="production",
        internal_api_key="x" * 40,
        jwt_secret="y" * 40,
        secrets_encryption_key=Fernet.generate_key().decode(),
    )
    assert s.environment == "production"
