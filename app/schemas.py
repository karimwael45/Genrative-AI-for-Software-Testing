"""Shared API contract models.

Field names are camelCase (final team naming). Unknown fields sent by the
runner are dropped on validation, so new fields must be added here first.
"""
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

class Scope(BaseModel):
    # Optional inspection refinement: a CSS region and/or element types.
    selector: str | None = None
    types: list[str] = []

class InspectRequest(BaseModel):
    url: str = Field(min_length=1)
    scope: Scope | None = None

class AssistRequest(BaseModel):
    inspectionId: str
    elementIds: list[str] = Field(min_length=1)
    goal: str = Field(min_length=1)
    # Optional tester reply to the model's previous clarification question.
    clarificationAnswer: str | None = None

class Locator(BaseModel):
    strategy: str
    value: str
    name: str | None = None
    matchCount: int | None = Field(default=None, ge=0)
    # True when the locator matches exactly one element on the live page.
    unique: bool | None = None

    @model_validator(mode="after")
    def derive_unique(self):
        if self.unique is None and self.matchCount is not None:
            self.unique = self.matchCount == 1
        return self

class Element(BaseModel):
    id: str
    role: str
    label: str
    attributes: dict
    candidateLocators: list[Locator]
    # Optional observed details (sent by the runner when available).
    tag: str | None = None
    labelSource: str | None = None
    text: str | None = None

class Inspection(BaseModel):
    inspectionId: str | None = None
    sourceUrl: str
    inspectedAt: str | None = None
    scope: Scope | None = None
    inspectionTimeMs: float | None = None
    elements: list[Element]

    @field_validator("elements")
    @classmethod
    def unique_element_ids(cls, elements):
        ids = [element.id for element in elements]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"Duplicate element IDs: {', '.join(duplicates)}")
        return elements

class NextAction(BaseModel):
    description: str = ""
    elementIds: list[str] = []

class Observation(BaseModel):
    elementId: str
    note: str = ""

class Grounding(BaseModel):
    ok: bool
    unknownElementIds: list[str] = []
    referencedElementIds: list[str] = []

class ModelResponse(BaseModel):
    # Original fields (the UI renders these).
    message: str
    model: str
    inputTokens: int | None = None
    outputTokens: int | None = None
    responseTimeMs: float
    tokenCountsEstimated: bool = False
    # Optional structured fields added by the model integration (Person 3).
    provider: str | None = None
    cached: bool = False
    summary: str | None = None
    observations: list[Observation] = []
    nextAction: NextAction | None = None
    clarification: str | None = None
    assumptions: list[str] = []
    grounding: Grounding | None = None
    outputValid: bool = True
    # True when the main provider failed and a fallback (e.g. ollama, mock) answered.
    fallbackUsed: bool = False
    fallbackReason: str | None = None
    logId: int | None = None

# ---- Phase 2, slice D: assisted maintenance (owner: P4) ----

class FieldChange(BaseModel):
    field: str  # role, label, text, attributes.<name>, or locator.matchCount
    before: object | None = None
    after: object | None = None

class ElementChange(BaseModel):
    oldElementId: str
    newElementId: str
    matchedBy: str  # attribute id, test id, or role+name
    changes: list[FieldChange]

class Diff(BaseModel):
    oldInspectionId: str
    newInspectionId: str
    added: list[Element] = []     # only in the new snapshot
    removed: list[Element] = []   # only in the old snapshot
    changed: list[ElementChange] = []
    unchangedCount: int = 0

class RepairCandidate(BaseModel):
    newElementId: str
    locator: Locator              # proposed replacement, must be unique in the new snapshot
    score: float = Field(ge=0, le=1)  # deterministic ranking score
    evidence: list[str]           # e.g. "label 'Email' unchanged", "id changed email -> user-email"

class Repair(BaseModel):
    repairId: str | None = None
    codeId: str
    codeVersion: int              # code version the repair was proposed against
    oldInspectionId: str
    newInspectionId: str
    oldElementId: str
    locatorBefore: Locator
    # proposed: one clear candidate; needs_clarification: several plausible;
    # no_candidate: element removed (no fake repair); approved/rejected: tester decision; applied: new code version exists.
    status: str = "proposed"
    candidates: list[RepairCandidate] = []
    question: str | None = None   # set when status is needs_clarification
    chosenElementId: str | None = None
    locatorAfter: Locator | None = None
    appliedCodeVersion: int | None = None
    appliedCodeStatus: str | None = None  # approved, or draft if the repaired code does not pass validation yet
    modelExplanation: str | None = None  # optional, labelled as a model suggestion

class RepairAnswer(BaseModel):
    chosenElementId: str  # must be one of the candidates

class RescanRequest(BaseModel):
    inspectionId: str     # the stored snapshot to compare against
    codeId: str | None = None  # if set, repairs are proposed for this code

# ---- Phase 2, slice B: test implementation and usage (owner: P3) ----

class CodeRequest(BaseModel):
    planId: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")  # an APPROVED test plan (gate G1)
    inspectionId: str | None = None  # defaults to the inspection the plan was made from

class CodeEdit(BaseModel):
    source: str = Field(min_length=1, max_length=100_000)
    note: str | None = Field(default=None, max_length=200)

class CodeRevise(BaseModel):
    feedback: str = Field(min_length=1, max_length=1000)  # the tester's feedback
    runResult: str | None = Field(default=None, max_length=4000)  # failure details of a run, if any


# ---- Phase 2, slice A: test design and artifact history ----

PlanId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
PlanText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=800)]
Requirements = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=6000)]
VersionNumber = Annotated[int, Field(ge=1)]
ArtifactType = Literal["testcases", "code"]


class PlanStep(BaseModel):
    action: Literal["fill", "select", "click", "check", "navigate"]
    elementId: PlanText
    value: str | None = Field(default=None, max_length=2000)
    expectedResult: str = Field(default="", max_length=300)
    needsClarification: bool = False

    @model_validator(mode="after")
    def require_value(self):
        if self.action in {"fill", "select", "navigate"} and self.value is None:
            raise ValueError(f"{self.action} requires a value")
        if self.action == "navigate" and not self.value.strip():
            raise ValueError("navigate requires a destination")
        return self


class PlanAssertion(BaseModel):
    kind: Literal["visible", "hidden", "enabled", "disabled", "checked",
                  "text_contains", "value", "url_contains", "text_visible"]
    elementId: PlanText | None = None
    text: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def require_target(self):
        if self.kind not in {"url_contains", "text_visible"} and self.elementId is None:
            raise ValueError(f"{self.kind} requires an element ID")
        if self.kind in {"text_contains", "value", "url_contains", "text_visible"} and self.text is None:
            raise ValueError(f"{self.kind} requires text")
        if self.kind in {"text_contains", "url_contains", "text_visible"} and not self.text.strip():
            raise ValueError(f"{self.kind} requires non-empty text")
        return self


class PlanCase(BaseModel):
    id: PlanId
    title: PlanText
    preconditions: list[PlanText] = Field(default_factory=list, max_length=12)
    steps: list[PlanStep] = Field(min_length=1, max_length=20)
    expectedResult: str = Field(default="", max_length=300)
    requirementSource: str = Field(default="", max_length=800)
    needsClarification: bool = False
    assertions: list[PlanAssertion] = Field(default_factory=list, max_length=10)


class PlanContent(BaseModel):
    testCases: list[PlanCase] = Field(max_length=12)
    openQuestions: list[PlanText] = Field(default_factory=list, max_length=24)

    @field_validator("testCases")
    @classmethod
    def distinct_cases(cls, cases):
        if len({case.id for case in cases}) != len(cases):
            raise ValueError("Test case IDs must be unique")
        return cases


class PlanGenerate(BaseModel):
    inspectionId: str
    elementIds: list[PlanText] = Field(min_length=1, max_length=200)
    requirements: Requirements


class PlanApproval(BaseModel):
    baseVersion: VersionNumber


class PlanEdit(PlanContent, PlanApproval):
    requirements: Requirements


class PlanClarify(PlanApproval):
    answers: dict[PlanText, PlanText] = Field(min_length=1, max_length=24)


class TestPlan(PlanContent):
    planId: PlanId
    inspectionId: str
    elementIds: list[PlanText] = Field(default_factory=list)
    requirements: Requirements
    answers: dict[PlanText, PlanText] = Field(default_factory=dict)
    status: Literal["draft", "approved"] = "draft"
    version: VersionNumber
    approvedAt: str | None = None


class VersionRestore(BaseModel):
    type: ArtifactType
    artifactId: PlanId
    version: VersionNumber
    baseVersion: VersionNumber | None = None


# Phase 2 execution and review (G3).
class RunFeedback(BaseModel):
    feedback: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class RunRequest(BaseModel):
    codeId: PlanId
    codeVersion: VersionNumber
    approved: Literal[True]

    @field_validator("approved", mode="before")
    @classmethod
    def explicit_consent(cls, value):
        if value is not True:
            raise ValueError("Explicit approval required")
        return value


class RunTestResult(BaseModel):
    testId: str
    title: str
    status: Literal["passed", "failed", "skipped", "error"]
    durationMs: float | None = Field(default=None, ge=0)
    error: str | None = None


class RunArtifact(BaseModel):
    artifactId: PlanId
    name: str


class TestRun(BaseModel):
    feedback: str | None = None
    runId: PlanId
    codeId: PlanId
    codeVersion: VersionNumber
    status: Literal["queued", "running", "passed", "failed", "error", "cancelled"]
    startedAt: str | None = None
    finishedAt: str | None = None
    durationMs: float | None = Field(default=None, ge=0)
    tests: list[RunTestResult] = Field(default_factory=list)
    artifacts: list[RunArtifact] = Field(default_factory=list)
    error: str | None = None


class RunList(BaseModel):
    runs: list[TestRun] = Field(default_factory=list)
