from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

from app.alerts.summary.card import SummaryInput, render_input
from app.content import load_prompt

JUDGE_PROMPT = load_prompt("alert_summary_judge")
PROMPT_VERSION = f"alert_summary_judge@{JUDGE_PROMPT.version}"
EMPTY_LINE = "(empty)"

# The same sentence scripts/session_judge.sh appends to the system prompt for this schema.
REPLY_FORMAT = (
    "Reply with JSON only, no prose and no code fence: "
    '{"claims": [{"claim": "...", "label": "supported" | "unsupported" | "contradicted"}], '
    '"category_agrees": true | false, "empty_right": true | false | null, '
    '"inflection_errors": 0}'
)


class JudgedClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim: str
    label: Literal["supported", "unsupported", "contradicted"]


class JudgeVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    claims: list[JudgedClaim]
    category_agrees: bool
    empty_right: bool | None
    inflection_errors: int

    @model_validator(mode="after")
    def _consistent(self) -> "JudgeVerdict":
        # `empty_right` is set exactly for an empty line, which has no claims
        if (self.empty_right is None) == (not self.claims):
            raise ValueError("empty_right is a boolean exactly when claims is empty")
        if self.inflection_errors < 0:
            raise ValueError("inflection_errors is negative")
        return self


def render_judge_input(item: SummaryInput, line: str) -> str:
    return "\n\n".join([render_input(item, None), f"# Line to check\n{line or EMPTY_LINE}"])
