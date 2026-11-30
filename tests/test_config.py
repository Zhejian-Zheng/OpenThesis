import pytest
from pydantic import ValidationError

from openthesis.config import Settings


def test_persistent_model_endpoint_and_guidance_ablation_configuration():
    settings = Settings(
        _env_file=None, model_base_url=" https://api.deepseek.com ", guidance_enabled=False
    )
    assert settings.model_base_url == "https://api.deepseek.com"
    assert settings.guidance_enabled is False
    assert Settings(_env_file=None, model_reasoning_effort="none").model_reasoning_effort == "none"
    for url in [
        "https://user:password@example.test",
        "https://example.test?token=private",
        "invalid",
    ]:
        with pytest.raises(ValueError):
            Settings(_env_file=None, model_base_url=url)


def test_guidance_dify_configuration_is_independent_and_secret_safe():
    settings = Settings(
        _env_file=None,
        guidance_backend="dify",
        guidance_dataset_id="guidance",
        dify_base_url="https://dify.test/v1",
        dify_api_key="guidance-secret",
    )
    assert settings.guidance_dataset_id == "guidance"
    assert settings.knowledge_backend == "local" and not settings.dify_dataset_id
    with pytest.raises(ValueError) as error:
        Settings(_env_file=None, guidance_backend="dify", dify_api_key="guidance-secret")
    assert "guidance-secret" not in str(error.value)


def test_invalid_dify_configuration_never_echoes_other_secrets():
    with pytest.raises(ValidationError) as error:
        Settings(
            _env_file=None,
            knowledge_backend="dify",
            openai_api_key="private-openai-key",
            dify_api_key="private-dify-key",
            dify_base_url="",
            dify_dataset_id="",
        )
    assert "private-openai-key" not in str(error.value)
    assert "private-dify-key" not in str(error.value)


def test_configuration_rejects_non_async_or_invalid_database_urls():
    for url in ["invalid", "https://user:password@host/db", "sqlite:///data.db"]:
        with pytest.raises(ValidationError):
            Settings(_env_file=None, database_url=url)
    settings = Settings(_env_file=None, database_url="postgresql://user:password@localhost/db")
    assert settings.db_url.startswith("postgresql+asyncpg://")


def test_dify_service_address_uses_same_validation_as_runtime():
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            knowledge_backend="dify",
            dify_base_url="bad-url",
            dify_dataset_id="dataset",
            dify_api_key="private-key",
        )
