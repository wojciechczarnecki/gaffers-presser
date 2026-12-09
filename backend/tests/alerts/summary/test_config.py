import os
import re

import pytest
from pydantic import SecretStr

from app.alerts.summary import config
from app.alerts.summary.config import (
    AlertSummarySettings,
    resolve_summary_llm,
    summary_chat_model,
)
from app.core.errors import ConfigError
from app.llm.chat import LlmConfig
from app.llm.models import ModelSettings
from app.llm.settings import LlmSettings

ROW = ModelSettings("none", True, "function_calling", "x")


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch):
    for name in list(os.environ):
        if re.match(r"ALERT_SUMMARY|OPENROUTER", name):
            monkeypatch.delenv(name)


def llm(key: str | None = "k") -> LlmSettings:
    return LlmSettings(_env_file=None, openrouter_api_key=key)


def test_the_default_applies_when_the_variable_is_absent(monkeypatch):
    assert AlertSummarySettings(_env_file=None).alert_summary_model == (
        config.DEFAULT_ALERT_SUMMARY_MODEL
    )
    monkeypatch.setattr(config, "DEFAULT_ALERT_SUMMARY_MODEL", "openai/gpt-6-luna")
    assert AlertSummarySettings(_env_file=None).alert_summary_model == "openai/gpt-6-luna"


def test_an_empty_variable_turns_summaries_off_instead_of_using_the_default(monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_ALERT_SUMMARY_MODEL", "openai/gpt-6-luna")
    monkeypatch.setenv("ALERT_SUMMARY_MODEL", "")
    settings = AlertSummarySettings(_env_file=None)
    assert settings.alert_summary_model == ""
    assert resolve_summary_llm(settings, llm()) is None


def test_an_empty_variable_in_an_env_file_turns_summaries_off(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_ALERT_SUMMARY_MODEL", "openai/gpt-6-luna")
    env = tmp_path / ".env"
    env.write_text("ALERT_SUMMARY_MODEL=\n")
    settings = AlertSummarySettings(_env_file=env)
    assert resolve_summary_llm(settings, llm()) is None


def test_no_api_key_gives_none():
    settings = AlertSummarySettings(_env_file=None, alert_summary_model="openai/gpt-6-luna")
    assert resolve_summary_llm(settings, llm(None)) is None


def test_a_model_without_a_settings_row_raises_naming_the_variable():
    settings = AlertSummarySettings(_env_file=None, alert_summary_model="nobody/nothing")
    with pytest.raises(ConfigError, match="ALERT_SUMMARY_MODEL"):
        resolve_summary_llm(settings, llm())


def test_a_model_without_a_price_row_raises_naming_the_variable():
    settings = AlertSummarySettings(_env_file=None, alert_summary_model="openai/gpt-6-luna")
    with pytest.raises(ConfigError, match="ALERT_SUMMARY_MODEL"):
        resolve_summary_llm(settings, llm(), catalogue={"openai/gpt-6-luna": ROW}, prices={})


def test_a_catalogued_model_gives_a_config():
    settings = AlertSummarySettings(_env_file=None, alert_summary_model="openai/gpt-6-luna")
    result = resolve_summary_llm(settings, llm())
    assert isinstance(result, LlmConfig)
    assert result.model == "openai/gpt-6-luna" and result.fallback_model is None
    assert result.api_key == SecretStr("k")


def test_the_summary_chat_model_has_temperature_zero_and_a_short_timeout():
    settings = AlertSummarySettings(
        _env_file=None, alert_summary_model="google/gemini-3.1-flash-lite"
    )
    spec = summary_chat_model(resolve_summary_llm(settings, llm()))
    assert spec.chat_model.request_timeout == 10_000
    assert spec.chat_model._default_params["temperature"] == 0


def test_default_model_is_the_comparison_winner():
    from app.alerts.evaluation.cases import DEFAULT_RESULTS_DIR
    from app.alerts.evaluation.summary import choose, group_runs, summarise

    assert config.DEFAULT_ALERT_SUMMARY_MODEL == "openai/gpt-6-sol"
    (members,) = group_runs(summarise(DEFAULT_RESULTS_DIR, "test")).values()
    assert choose(members) == config.DEFAULT_ALERT_SUMMARY_MODEL
