from config import settings
from llm.deepseek import build_generator_client, build_grouper_client


def _clear_deepseek_settings(monkeypatch):
    for name in (
        "deepseek_grouper_api_key",
        "deepseek_grouper_base_url",
        "deepseek_grouper_model",
        "deepseek_generator_api_key",
        "deepseek_generator_base_url",
        "deepseek_generator_model",
        "deepseek_api_key",
        "deepseek_base_url",
        "deepseek_model",
    ):
        monkeypatch.setattr(settings, name, "")


def test_grouper_uses_role_specific_settings(monkeypatch):
    _clear_deepseek_settings(monkeypatch)
    monkeypatch.setattr(settings, "deepseek_grouper_api_key", "grouper-key")
    monkeypatch.setattr(
        settings,
        "deepseek_grouper_base_url",
        "https://grouper.example",
    )
    monkeypatch.setattr(
        settings,
        "deepseek_grouper_model",
        "grouper-model",
    )
    monkeypatch.setattr(settings, "deepseek_generator_api_key", "generator-key")

    client = build_grouper_client()

    assert client.api_key == "grouper-key"
    assert client.base_url == "https://grouper.example"
    assert client.model == "grouper-model"


def test_generator_uses_role_specific_settings(monkeypatch):
    _clear_deepseek_settings(monkeypatch)
    monkeypatch.setattr(
        settings,
        "deepseek_generator_api_key",
        "generator-key",
    )
    monkeypatch.setattr(
        settings,
        "deepseek_generator_base_url",
        "https://generator.example",
    )
    monkeypatch.setattr(
        settings,
        "deepseek_generator_model",
        "generator-model",
    )
    monkeypatch.setattr(settings, "deepseek_grouper_api_key", "grouper-key")

    client = build_generator_client()

    assert client.api_key == "generator-key"
    assert client.base_url == "https://generator.example"
    assert client.model == "generator-model"


def test_role_specific_keys_fall_back_to_legacy(monkeypatch):
    _clear_deepseek_settings(monkeypatch)
    monkeypatch.setattr(settings, "deepseek_api_key", "legacy-key")
    monkeypatch.setattr(
        settings,
        "deepseek_base_url",
        "https://legacy.example",
    )
    monkeypatch.setattr(settings, "deepseek_model", "legacy-model")

    grouper = build_grouper_client()
    generator = build_generator_client()

    for client in (grouper, generator):
        assert client.api_key == "legacy-key"
        assert client.base_url == "https://legacy.example"
        assert client.model == "legacy-model"
