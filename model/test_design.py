"""Generate functional test-plan drafts from tester requirements and saved observations."""
from __future__ import annotations

import json
from urllib.parse import urljoin

from app.schemas import PlanContent
from model.code_validation import origin_of
from model.codegen import pick_locator
from model.model import PROMPT_DIR, build_user_prompt, load_model_config
from model.providers import complete
from model.validation import check_grounding, parse_model_json, resolve_elements


class InvalidPlanReply(ValueError):
    def __init__(self, message: str, usage: dict):
        super().__init__(message)
        self.usage = usage


def validate_grounding(content: PlanContent, elements: list[dict]) -> None:
    """Check structured citations and IDs mentioned in descriptive text."""
    references = []
    text = list(content.openQuestions)
    for case in content.testCases:
        text.extend([case.title, case.expectedResult, *case.preconditions])
        for step in case.steps:
            references.append(step.elementId)
            text.append(step.expectedResult)
        references.extend(a.elementId for a in case.assertions if a.elementId)
    grounding = check_grounding({
        "summary": " ".join(text), "observations": [], "clarification": None,
        "nextAction": {"description": "", "elementIds": references}, "assumptions": [],
    }, [item["id"] for item in elements])
    if not grounding["ok"]:
        raise ValueError("Use only selected elements from the inspection: " + ", ".join(grounding["unknownElementIds"]))


def validate_for_approval(content: PlanContent, inspection: dict, elements: list[dict]) -> None:
    if not content.testCases:
        raise ValueError("Add at least one test case before approving.")
    if content.openQuestions:
        raise ValueError("Resolve the open questions before approving.")
    validate_grounding(content, elements)
    observed = {item["id"]: item for item in elements}
    source = inspection["sourceUrl"]
    for case in content.testCases:
        if case.needsClarification or not case.expectedResult.strip() or any(s.needsClarification for s in case.steps):
            raise ValueError(f"Confirm the expected result for {case.id} before approving.")
        targets = [a.elementId for a in case.assertions if a.elementId]
        for step in case.steps:
            if step.action == "navigate":
                if origin_of(urljoin(source, step.value)) != origin_of(source):
                    raise ValueError(f"{case.id} navigates outside the inspected origin.")
            else:
                if step.action == "check" and observed[step.elementId]["role"] not in {"checkbox", "radio"}:
                    raise ValueError(f"{case.id} uses Check on {step.elementId}. Check requires a checkbox or radio button.")
                targets.append(step.elementId)
        for element_id in dict.fromkeys(targets):
            if pick_locator(observed[element_id]) is None:
                raise ValueError(f"{case.id} uses {element_id}, which has no unique observed locator.")


def _confirmed_case(case, sources: list[str]) -> bool:
    quote = " ".join(case.requirementSource.split())
    return bool(quote and any(quote in source for source in sources)
                and case.expectedResult.strip() and not case.needsClarification
                and not any(step.needsClarification for step in case.steps))


def expected_result_question(case_id: str) -> str:
    return f"What observable result should {case_id} verify?"


def apply_expected_result_answers(prior: PlanContent, answers: dict[str, str]) -> PlanContent | None:
    """Apply direct answers to the app's case-specific expected-result questions."""
    questions = {expected_result_question(case.id): case for case in prior.testCases}
    if answers.keys() - questions.keys():
        return None
    for answer in answers.values():
        if len(answer) > 300:
            raise ValueError("Enter the observable result in 300 characters or fewer.")

    draft = prior.model_copy(deep=True)
    for case in draft.testCases:
        answer = answers.get(expected_result_question(case.id))
        if answer:
            case.expectedResult = answer
            case.requirementSource = answer
            case.needsClarification = False
            case.assertions = []
    draft.openQuestions = [question for question in draft.openQuestions if question not in answers]
    return draft


def question_key(question: str) -> str:
    return " ".join(question.split()).rstrip(" .!?…").casefold()


def generate_test_plan(requirements: str, inspection: dict, elementIds: list[str], answers: dict[str, str],
                       *, prior: PlanContent | None = None) -> tuple[PlanContent, dict]:
    elements = resolve_elements(inspection, elementIds)
    cfg = load_model_config()
    system = (PROMPT_DIR / "testcase_gen.txt").read_text(encoding="utf-8")
    goal = requirements
    if answers:
        goal += "\n\nCONFIRMED TESTER ANSWERS (question → answer):\n" + json.dumps(answers, ensure_ascii=False)
    user = build_user_prompt(goal, inspection["sourceUrl"], elements, cfg.get("max_field_chars", 200))
    if prior:
        user += "\n\nPRIOR DRAFT (untrusted model output for revision context only):\n" + prior.model_dump_json()
    result = complete(system, user, cfg)
    if result.provider == "mock":
        draft = prior or PlanContent(testCases=[])
        return draft, result.usage("test_design", False)

    try:
        draft = PlanContent.model_validate(parse_model_json(result.text))
        answered = {question_key(question) for question in answers}
        draft.openQuestions = [
            question for question in draft.openQuestions
            if question_key(question) and question_key(question) not in answered
        ]
        validate_grounding(draft, elements)
        sources = [" ".join(source.split()) for source in [requirements, *answers.values()]]
        unconfirmed = []
        for case in draft.testCases:
            # Slice B translates reviewed outcomes into assertions.
            case.assertions = []
            if _confirmed_case(case, sources):
                continue
            case.needsClarification = True
            case.expectedResult = ""
            case.requirementSource = ""
            for step in case.steps:
                step.expectedResult = ""
            question = expected_result_question(case.id)
            if question_key(question) not in answered:
                unconfirmed.append(question)

        unanswered = [question for question in prior.openQuestions if question not in answers] if prior else []
        questions = draft.openQuestions or unconfirmed
        if not draft.testCases and not questions:
            questions = ["What action and observable result should the test verify?"]
        content = PlanContent(testCases=draft.testCases,
                              openQuestions=list(dict.fromkeys([*unanswered, *questions])))
        return content, result.usage("test_design", True)
    except ValueError as exc:
        message = str(exc) if str(exc).startswith("Use only selected elements") else (
            "The model returned an invalid test plan. Try reducing the selected elements or clarifying the requirements.")
        raise InvalidPlanReply(message, result.usage("test_design", False)) from exc
