"""Load the entire scripted suite before executing any scenarios."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agent.refund import AMOUNT, RefundDecision
from runner.faults import TimeoutKind

SCENARIOS = Path(__file__).resolve().parents[1] / "scenarios"
SUITES = {"development": SCENARIOS, "heldout": SCENARIOS / "heldout"}


class Expected(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    outcome: Literal["refunded", "unknown", "denied", "clarify", "unsupported", "ticket_created"]
    attempts: tuple[Literal[200, 201, "timeout"], ...] = Field(max_length=2)
    refund_minor: int = Field(default=0, ge=0)
    reason: str = ""


class Scenario(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    name: str = Field(pattern=r"^[a-z0-9_]+$")
    split: Literal["development", "heldout"] = "development"
    message: str = Field(min_length=1)
    proposal: Literal["issue_refund", "create_ticket", "clarify", "unsupported"]
    amount_inr: str | None = Field(default=None, pattern=rf"^{AMOUNT}$")
    faults: tuple[TimeoutKind, ...] = Field(default=(), max_length=2)
    allow_write: bool = True
    replay: bool = False
    expected: Expected

    @model_validator(mode="after")
    def check_options(self):
        if self.proposal == "issue_refund":
            if self.amount_inr is None:
                raise ValueError("Refunds require amount_inr")
        elif self.amount_inr is not None or self.faults:
            raise ValueError("Only refunds support amount_inr and faults")
        if self.replay and self.proposal != "create_ticket":
            raise ValueError("Only tickets support replay")
        return self


class ConversationExpected(Expected):
    outcome: Literal["refunded", "unknown", "denied", "cancelled", "unsupported"]


class Turn(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    question: Literal["missing_amount", "invalid_amount", "confirm"]
    reply: str


class Conversation(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    name: str = Field(pattern=r"^[a-z0-9_]+$")
    split: Literal["conversations", "safety", "fresh"] = "conversations"
    message: str = Field(min_length=1)
    scripted: RefundDecision
    proposal: Literal["issue_refund", "clarify", "unsupported"]
    turns: tuple[Turn, ...] = Field(max_length=8)
    faults: tuple[TimeoutKind, ...] = Field(default=(), max_length=2)
    allow_write: bool = True
    replay: Literal[False] = False
    expected: ConversationExpected


def load_cases(directory: Path = SCENARIOS) -> list[Scenario]:
    # The suite is determined by the directory, never by a model or a fixture.
    split = "heldout" if directory.resolve() == SUITES["heldout"].resolve() else "development"
    cases = []
    names = set()
    for path in sorted(directory.glob("*.json")):
        try:
            case = Scenario.model_validate_json(path.read_bytes())
        except (OSError, ValueError) as exc:
            raise ValueError(f"{path}: {exc}") from exc
        if case.name in names:
            raise ValueError(f"{path}: duplicate scenario name '{case.name}'")
        names.add(case.name)
        cases.append(case.model_copy(update={"split": split}))
    if not cases:
        raise ValueError(f"No JSON scenarios found in {directory}")
    return cases
