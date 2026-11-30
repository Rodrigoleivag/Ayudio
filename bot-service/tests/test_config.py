import pytest
from pydantic import ValidationError

from bot.config import Settings


def test_production_rejects_insecure_settings():
    with pytest.raises(ValidationError, match="INTERNAL_API_KEY.*WHATSAPP_ALLOW_UNSIGNED.*REDIS_URL"):
        Settings(environment="production", internal_api_key="dev-x", whatsapp_allow_unsigned=True, redis_url="")


def test_production_ok():
    assert Settings(environment="production", internal_api_key="k" * 40, redis_url="redis://r:6379/0").redis_url
