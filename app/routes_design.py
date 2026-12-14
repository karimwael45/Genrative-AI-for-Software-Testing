"""Store grounded test-plan drafts and enforce approval of an exact version (G1)."""
from uuid import uuid4

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app import storage
from app.schemas import PlanApproval, PlanClarify, PlanContent, PlanEdit, PlanGenerate, TestPlan, VersionNumber
from model.providers import ProviderError
from model.test_design import (
    InvalidPlanReply,
    apply_expected_result_answers,
    generate_test_plan,
    validate_for_approval,
    validate_grounding,
)
from model.validation import resolve_elements

router = APIRouter(prefix="/api/plans")


def error(status: int, message: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": message, **extra})


def _load_inspection(inspection_id: str) -> dict:
    try:
        return storage.load_inspection(inspection_id)
    except ValueError as exc:
        raise FileNotFoundError("Inspection not found") from exc


def _load_plan(plan_id: str, version: int | None = None) -> TestPlan:
    try:
        row = storage.get_version("testcases", plan_id, version)
    except FileNotFoundError as exc:
        raise FileNotFoundError("Test plan or version not found") from exc
    return TestPlan.model_validate({**row["payload"], "planId": plan_id, "version": row["version"]})


def _reviewed_plan(plan_id: str, base_version: int) -> TestPlan:
    plan = _load_plan(plan_id)
    if plan.version != base_version:
        raise storage.VersionConflict("The plan has changed. Reload the latest version and try again.")
    return plan


def _save(plan_id: str, context: dict, content: PlanContent, base_version: int, note: str) -> dict:
    plan = TestPlan(
        **context, **content.model_dump(include={"testCases", "openQuestions"}),
        planId=plan_id, version=base_version + 1,
    )
    return storage.save_version("testcases", plan_id, plan.model_dump(), note,
                                base_version=base_version, stamp_version=True)["payload"]


def _generate(plan_id: str, inspection: dict, requirements: str, element_ids: list[str],
              answers: dict[str, str], prior: TestPlan | None = None):
    kind = "Clarify test plan" if prior else "Generate test plan"
    log = {"inspectionId": inspection["inspectionId"], "sourceUrl": inspection["sourceUrl"],
           "elementIds": element_ids, "goal": kind, "planId": plan_id}
    prior_content = PlanContent(testCases=prior.testCases, openQuestions=prior.openQuestions) if prior else None
    try:
        draft, usage = generate_test_plan(requirements, inspection, element_ids, answers, prior=prior_content)
    except InvalidPlanReply as exc:
        log_id = storage.save_log({**log, **exc.usage})
        return error(422, str(exc), usage=exc.usage, logId=log_id)
    log_id = storage.save_log({**log, **usage})
    context = {"inspectionId": inspection["inspectionId"], "elementIds": element_ids,
               "requirements": requirements, "answers": answers}
    saved = _save(plan_id, context, draft, prior.version if prior else 0, kind)
    return {**saved, "usage": usage, "logId": log_id}


@router.post("")
def create_plan(body: PlanGenerate):
    try:
        inspection = _load_inspection(body.inspectionId)
        return _generate(str(uuid4()), inspection, body.requirements, list(dict.fromkeys(body.elementIds)), {})
    except FileNotFoundError as exc:
        return error(404, str(exc))
    except ProviderError as exc:
        return error(503, str(exc))
    except ValueError as exc:
        return error(400, str(exc))


@router.get("/{plan_id}", response_model=TestPlan)
def get_plan(plan_id: str, version: VersionNumber | None = None):
    try:
        return _load_plan(plan_id, version)
    except FileNotFoundError as exc:
        return error(404, str(exc))
    except ValueError:
        return error(422, "The stored plan does not match the current test plan contract.")


@router.put("/{plan_id}", response_model=TestPlan)
def edit_plan(plan_id: str, body: PlanEdit):
    try:
        prior = _reviewed_plan(plan_id, body.baseVersion)
        inspection = _load_inspection(prior.inspectionId)
        validate_grounding(body, resolve_elements(inspection, prior.elementIds))
        context = prior.model_dump(include={"inspectionId", "elementIds", "answers"})
        return _save(plan_id, {**context, "requirements": body.requirements}, body, body.baseVersion, "Tester edit")
    except FileNotFoundError as exc:
        return error(404, str(exc))
    except storage.VersionConflict as exc:
        return error(409, str(exc))
    except ValueError as exc:
        return error(400, str(exc))


@router.post("/{plan_id}/clarify")
def clarify_plan(plan_id: str, body: PlanClarify):
    try:
        prior = _reviewed_plan(plan_id, body.baseVersion)
        if body.answers.keys() - set(prior.openQuestions):
            return error(400, "Only questions open on this version can be answered.")
        inspection = _load_inspection(prior.inspectionId)
        answers = {**prior.answers, **body.answers}
        content = PlanContent(testCases=prior.testCases, openQuestions=prior.openQuestions)
        draft = apply_expected_result_answers(content, body.answers)
        if draft is not None:
            validate_grounding(draft, resolve_elements(inspection, prior.elementIds))
            context = prior.model_dump(include={"inspectionId", "elementIds", "requirements"})
            saved = _save(plan_id, {**context, "answers": answers}, draft, prior.version, "Confirm expected result")
            return {**saved, "usage": None, "logId": None}
        return _generate(plan_id, inspection, prior.requirements, prior.elementIds, answers, prior)
    except FileNotFoundError as exc:
        return error(404, str(exc))
    except storage.VersionConflict as exc:
        return error(409, str(exc))
    except ProviderError as exc:
        return error(503, str(exc))
    except ValueError as exc:
        return error(400, str(exc))


@router.post("/{plan_id}/approve", response_model=TestPlan)
def approve_plan(plan_id: str, body: PlanApproval):
    try:
        plan = _reviewed_plan(plan_id, body.baseVersion)
        inspection = _load_inspection(plan.inspectionId)
        validate_for_approval(plan, inspection, resolve_elements(inspection, plan.elementIds))
        return storage.update_version_payload(
            "testcases", plan_id, body.baseVersion,
            {"status": "approved", "approvedAt": plan.approvedAt or storage.now()}, require_latest=True,
        )["payload"]
    except FileNotFoundError as exc:
        return error(404, str(exc))
    except ValueError as exc:
        return error(409, str(exc))
