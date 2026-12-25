from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

FactText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=400)]
JobId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,60}$")]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=40, max_length=12000)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProfileInput(StrictModel):
    facts: Annotated[list[FactText], Field(min_length=1, max_length=30)]


class AIRequest(StrictModel):
    job_id: JobId
    job_description: Description
    # Must be explicitly true; do not send private content when absent or false.
    consent_to_openai: Literal[True]

    @field_validator("consent_to_openai", mode="before")
    @classmethod
    def explicit_consent(cls, value):
        if value is not True:
            raise ValueError("Explicit consent is required")
        return value


# Structured Outputs models intentionally use plain, required fields and no arbitrary
# extra keys. Validate grounding references and sensible bounds after parsing.
class Evidence(StrictModel):
    requirement: str
    fact_ids: list[str]


class MatchDraft(StrictModel):
    summary: str
    matches: list[Evidence]
    unverified_requirements: list[str]
    questions_to_ask: list[str]


class SupportedText(StrictModel):
    text: str
    fact_ids: list[str]


class TailoredDraft(StrictModel):
    headline: SupportedText
    summary: SupportedText
    bullets: list[SupportedText]
    cover_letter_paragraphs: list[SupportedText]
    unverified_requirements: list[str]
