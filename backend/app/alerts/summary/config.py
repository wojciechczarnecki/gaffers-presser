from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.errors import ConfigError
from app.llm.chat import ChatModelSpec, LlmConfig, build_chat_model, single_model_config
from app.llm.models import ModelSettings
from app.llm.pricing import Price, load_prices
from app.llm.settings import LlmSettings

# Chosen in ADR 0012 from the test-split runs (SPEC 023, AC26); an empty ALERT_SUMMARY_MODEL turns
# summaries off.
DEFAULT_ALERT_SUMMARY_MODEL = "openai/gpt-6-sol"
SUMMARY_TEMPERATURE = 0.0
SUMMARY_REQUEST_TIMEOUT_MILLISECONDS = 10_000
VARIABLE = "ALERT_SUMMARY_MODEL"


def _default_model() -> str:
    return DEFAULT_ALERT_SUMMARY_MODEL


class AlertSummarySettings(BaseSettings):
    # not `LlmSettings`: that class ignores empty values, and here an empty value means off
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=False)

    alert_summary_model: str = Field(default_factory=_default_model)


def load_summary_settings() -> AlertSummarySettings:
    try:
        return AlertSummarySettings()
    except ValidationError:
        raise ConfigError(f"invalid value of {VARIABLE}") from None


def resolve_summary_llm(
    settings: AlertSummarySettings,
    llm_settings: LlmSettings,
    catalogue: dict[str, ModelSettings] | None = None,
    prices: dict[str, Price] | None = None,
) -> LlmConfig | None:
    model = settings.alert_summary_model.strip()
    if not model or llm_settings.openrouter_api_key is None:
        return None
    config = single_model_config(
        llm_settings.openrouter_api_key, model, catalogue, variable=VARIABLE
    )
    if model not in (prices if prices is not None else load_prices()):
        raise ConfigError(f"{VARIABLE} names a model with no entry in prices.toml")
    return config


def summary_chat_model(config: LlmConfig) -> ChatModelSpec:
    return build_chat_model(
        config,
        SUMMARY_TEMPERATURE,
        timeout_milliseconds=SUMMARY_REQUEST_TIMEOUT_MILLISECONDS,
    )
