from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class MailInput(StrictModel):
    text: str = Field(min_length=1, max_length=8000)


class MailResult(StrictModel):
    category: Literal["interested", "question", "not_now", "rejection", "auto_reply", "unsubscribe"]
    language: str = Field(min_length=2, max_length=12)
    urgency: Literal["low", "normal", "high"]
    summary: str = Field(min_length=1, max_length=1000)
    reply_draft: str | None = Field(max_length=4000)

    @model_validator(mode="after")
    def valid_draft(self):
        if self.category in {"unsubscribe", "auto_reply"} and self.reply_draft is not None:
            raise ValueError("Для этой категории черновик должен быть null")
        if self.category not in {"unsubscribe", "auto_reply"} and not self.reply_draft:
            raise ValueError("Необходим черновик ответа")
        return self


class NicheInput(StrictModel):
    idea: str = Field(min_length=3, max_length=2000)
    country: str = Field(default="Россия", min_length=2, max_length=80)


class BarrierCandidate(StrictModel):
    title: str = Field(min_length=3, max_length=200)
    required_by: str = Field(min_length=2, max_length=200)
    action: str = Field(min_length=3, max_length=1000)
    difficulty: int = Field(ge=1, le=5)
    source_id: str = Field(min_length=1, max_length=40)
    evidence_excerpt: str = Field(min_length=30, max_length=800)
    applicability: str = Field(min_length=5, max_length=1000)
    service_idea: str = Field(min_length=3, max_length=1000)


class NicheCandidates(StrictModel):
    barriers: list[BarrierCandidate] = Field(max_length=8)
