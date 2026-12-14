"""Phase 2 slice B (test implementation and usage), through the web page.

Covered: gate G1 (code is refused for a plan that is not approved), generation from an
approved plan, the validation report, gate G2 (approval), a hand edit that fails validation,
revision from tester feedback, and the usage panel.

The plan is seeded through app.schemas.TestPlan, so this also checks that what slice A
stores is what slice B can read. Run with the other UI tests:
    $env:RUN_E2E = "1"; python -m pytest e2e -v
"""
import re

from playwright.sync_api import expect

expect.set_options(timeout=60_000)
CASE = "TC-1"


# ---------------------------------------------------------------- helpers

def ui_inspect(page, app, site, version="v1"):
    """Inspect through the page (Phase 1 flow); return the live inspection ID."""
    site.show(version)
    page.goto(app.base + "/")
    page.fill("#url", site.url)
    page.click("#inspect-button")
    expect(page.locator("#inspection-status")).to_have_text("Inspection complete.")
    return page.evaluate("liveInspectionId")


def element_id(app, inspection_id, role, label):
    """The stored element with this role and label (never a hard-coded el-N)."""
    snapshot = app.storage().load_inspection(inspection_id)
    for element in snapshot["elements"]:
        if element.get("role") == role and (element.get("label") or "").strip() == label:
            return element["id"]
    raise AssertionError(f"no {role} labelled {label!r} in the inspection")


def seed_plan(app, plan_id, inspection_id, approved=True):
    """Store a plan the way slice A does, validated by the shared TestPlan schema."""
    storage = app.storage()
    from app.schemas import TestPlan
    email = element_id(app, inspection_id, "textbox", "Email")
    button = element_id(app, inspection_id, "button", "Sign in")
    plan = TestPlan(
        planId=plan_id, inspectionId=inspection_id, elementIds=[email, button], version=1,
        requirements="A tester signing in with a valid address sees the welcome message.",
        status="approved" if approved else "draft",
        approvedAt=storage.now() if approved else None,
        testCases=[{
            "id": CASE, "title": "Sign in with a valid address",
            "steps": [{"action": "fill", "elementId": email, "value": "user@example.com"},
                      {"action": "click", "elementId": button}],
            "expectedResult": "The page shows Welcome",
            "requirementSource": "tester requirement",
        }],
    )
    storage.save_version("testcases", plan_id, plan.model_dump())
    return email, button


def type_into(page, selector, text):
    """Like a tester: click the field (the panel may pre-fill it), select all, type."""
    page.click(selector)
    page.keyboard.press("Control+A")
    page.keyboard.type(text) if text else page.keyboard.press("Delete")


def generate(page, plan_id):
    page.locator('.workspace-nav a[href="#code-panel"]').click()
    type_into(page, "#code-plan-id", plan_id)
    page.click("#code-form button[type='submit']")
    status = page.locator("#code-status-line")
    expect(status).to_have_attribute("data-tone", re.compile("success|error"))
    return status


def code_versions(app, code_id):
    return app.storage().list_versions("code", code_id)


# ---------------------------------------------------------------- gate G1

def test_code_is_refused_until_the_plan_is_approved(page, app_server, site):
    app = app_server("good")
    inspection_id = ui_inspect(page, app, site)
    seed_plan(app, "plan-draft", inspection_id, approved=False)

    expect(generate(page, "plan-draft")).to_contain_text("gate G1")
    expect(page.locator("#code-results")).to_be_hidden()
    assert code_versions(app, "code-plan-draft") == []

    status, body = app.api("POST", "/api/code", {"planId": "plan-draft"})
    assert status == 409 and "G1" in body["error"]


# ---------------------------------------------------------------- generate, approve, revise

def test_generate_review_approve_and_revise(page, app_server, site):
    app = app_server("good")
    inspection_id = ui_inspect(page, app, site)
    email, button = seed_plan(app, "plan-b1", inspection_id)

    # 1. Generate from the approved plan.
    expect(generate(page, "plan-b1")).to_have_attribute("data-tone", "success")
    expect(page.locator("#code-title")).to_contain_text("version 1")
    expect(page.locator("#code-badge")).to_have_text("draft")
    source = page.locator("#code-source")
    expect(source).to_have_value(re.compile(r"LOCATORS = \{"))
    expect(source).to_have_value(re.compile(re.escape(email)))
    expect(source).to_have_value(re.compile(r"def test_tc_1"))

    # 2. The validation report is shown, and the model call is accounted for.
    report = page.locator("#code-validation")
    expect(report).to_contain_text("Syntax OK")
    expect(report).to_contain_text(f"{email}: ok")
    expect(report).to_contain_text("Ready for approval")
    expect(page.locator("#code-usage")).to_contain_text("groq")
    expect(page.locator("#code-usage")).to_contain_text("ms (model only)")

    # 3. Gate G2.
    page.click("#approve-code")
    expect(page.locator("#code-badge")).to_have_text("approved")
    expect(page.locator("#code-status-line")).to_contain_text("G2")
    expect(page.locator("#approve-code")).to_be_disabled()
    assert app.storage().get_version("code", "code-plan-b1", 1)["payload"]["status"] == "approved"

    # 4. Revision from feedback: a new draft version, the approved one untouched.
    page.fill("#revise-feedback", "Also check that the Sign in button is enabled.")
    page.click("#revise-code")
    expect(page.locator("#code-status-line")).to_have_attribute("data-tone", "success")
    expect(page.locator("#code-title")).to_contain_text("version 2")
    expect(page.locator("#code-badge")).to_have_text("draft")
    changes = page.locator("#code-changes")
    expect(changes).to_contain_text("added enabled")
    expect(changes).to_contain_text(button)
    expect(source).to_have_value(re.compile(r"to_be_enabled\(\)"))
    assert app.storage().get_version("code", "code-plan-b1", 1)["payload"]["status"] == "approved"

    # 5. The version history (slice A's shared component) is mounted for this code.
    expect(page.locator("#code-history")).to_contain_text("version")

    # 6. The usage panel separates model time from browser time.
    page.locator('.workspace-nav a[href="#usage-panel"]').click()
    usage = page.locator("#usage-body")
    expect(usage).to_contain_text("Kind: codegen")
    expect(usage).to_contain_text("Kind: revise")
    expect(usage).to_contain_text("Average model time")
    expect(usage).to_contain_text("Browser time (inspection)")


# ---------------------------------------------------------------- gate G2 refuses unsafe code

def test_a_hand_edit_that_fails_validation_cannot_be_approved(page, app_server, site):
    app = app_server("good")
    inspection_id = ui_inspect(page, app, site)
    seed_plan(app, "plan-b2", inspection_id)
    expect(generate(page, "plan-b2")).to_have_attribute("data-tone", "success")

    source = page.locator("#code-source")
    source.fill("import os\n" + source.input_value())
    expect(page.locator("#approve-code")).to_be_disabled()  # unsaved edits cannot be approved
    page.click("#save-code")
    expect(page.locator("#code-title")).to_contain_text("version 2")
    expect(page.locator("#code-validation")).to_contain_text("Blocked: import os")
    expect(page.locator("#code-validation")).to_contain_text("Not ready for approval")

    page.click("#approve-code")
    expect(page.locator("#code-status-line")).to_have_attribute("data-tone", "error")
    expect(page.locator("#code-status-line")).to_contain_text("does not pass validation")
    assert app.storage().get_version("code", "code-plan-b2", 2)["payload"]["status"] == "draft"
