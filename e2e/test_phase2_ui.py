"""Phase 2 slice D (assisted maintenance), through the web page and the API.

Blocks covered: 0 contract fixtures, 1 diff, 2 repair proposals, 3 repair storage,
4 routes + gate G4, 6 maintenance panel. (Block 5 model ranking and block 8 docs
are not built yet.) The demo page really changes between scans:
v1 base, v2a email label+id renamed, v2b two similar buttons, v2c button removed.
"""
import difflib
import json
import re

import pytest
from playwright.sync_api import expect

expect.set_options(timeout=60_000)
UNKNOWN = "00000000-0000-0000-0000-000000000000"


# ---------------------------------------------------------------- helpers

def ui_inspect(page, app, site, version="v1"):
    """Inspect through the page (Phase 1 flow); return the live inspection ID."""
    site.show(version)
    page.goto(app.base + "/")
    page.fill("#url", site.url)
    page.click("#inspect-button")
    expect(page.locator("#inspection-status")).to_have_text("Inspection complete.")
    return page.evaluate("liveInspectionId")


def seed_code(app, code_id, inspection_id, used=("el-2", "el-4")):
    """Store an approved code version 1 that uses the LOCATORS table rule."""
    storage = app.storage()
    from app.maintenance import _primary_locator
    from app.schemas import Inspection
    snapshot = Inspection.model_validate(storage.load_inspection(inspection_id))
    table = {}
    for el in snapshot.elements:
        if el.id in used:
            loc = _primary_locator(el)
            table[el.id] = {k: v for k, v in {"strategy": loc.strategy, "value": loc.value,
                                              "name": loc.name}.items() if v is not None}
    entries = "".join(f"    {json.dumps(k)}: {json.dumps(v)},\n" for k, v in table.items())
    source = ("from playwright.sync_api import expect\n\nLOCATORS = {\n" + entries + "}\n\n\n"
              "def test_login(page):\n    page.goto('http://localhost:8000/login.html')\n"
              "    expect(page.locator('#welcome')).to_have_text('Welcome')\n")
    storage.save_version("code", code_id, {"codeId": code_id, "planId": "plan-demo", "version": 1,
                                           "status": "approved", "locatorsUsed": sorted(used),
                                           "validation": {"syntaxOk": True}, "source": source})
    return source


def code_versions(app, code_id):
    return app.storage().list_versions("code", code_id)


def code_source(app, code_id, version):
    return app.storage().get_version("code", code_id, version)["payload"]["source"]


def type_into(page, selector, text):
    """Like a tester: click the field (the panel may pre-fill it), select all, type."""
    page.click(selector)
    page.keyboard.press("Control+A")
    if text:
        page.keyboard.type(text)
    else:
        page.keyboard.press("Delete")


def ui_rescan(page, inspection_id, code_id=""):
    page.locator('.workspace-nav a[href="#maintenance-panel"]').click()
    type_into(page, "#rescan-inspection-id", inspection_id)
    type_into(page, "#rescan-code-id", code_id)
    page.click("#rescan-button")
    status = page.locator("#maintenance-status")
    expect(status).to_have_attribute("data-tone", re.compile("success|error"))
    return status


def card(page, element_id):
    return page.locator("article.repair-card").filter(has=page.get_by_role("heading", name=f"Element {element_id}"))


# ---------------------------------------------------------------- block 0: contract

def test_contract_fixtures_match_schemas():
    from pathlib import Path
    from app.schemas import Diff, Repair
    root = Path(__file__).resolve().parents[1]
    sample = json.loads((root / "contracts" / "sample-diff.json").read_text())
    Diff.model_validate(sample["diff"])
    for repair in sample["repairs"]:
        Repair.model_validate(repair)
    web = json.loads((root / "web" / "sample-diff.json").read_text())
    Diff.model_validate(web["diff"])
    [Repair.model_validate(r) for r in web["repairs"]]
    code = json.loads((root / "contracts" / "sample-code.json").read_text())
    assert "LOCATORS = {" in code["source"]


# ---------------------------------------------------------------- block 6: mock demo

def test_mock_mode_full_walkthrough(page, app_server):
    page.goto(app_server().base + "/?mock=1#maintenance-panel")
    expect(page.locator("#maintenance-mock")).to_be_visible()
    expect(page.locator("#rescan-inspection-id")).to_have_value("sample")
    expect(page.locator("#rescan-code-id")).to_have_value("code-sample")
    page.click("#rescan-button")
    expect(page.locator("#maintenance-status")).to_have_text("Rescan complete. The previous snapshot is kept.")
    results = page.locator("#maintenance-results")
    expect(results).to_contain_text("1 changed, 0 added, 0 removed, 1 unchanged")
    expect(results).to_contain_text("attributes.id: email → user-email")

    first = card(page, "el-1")
    expect(first.locator(".badge").first).to_have_text("proposed")
    expect(first).to_contain_text("score 0.95")
    expect(first.locator(".repair-evidence li")).to_have_count(3)

    second = card(page, "el-2")
    expect(second.locator(".badge").first).to_have_text("needs clarification")
    second.get_by_role("button", name="Use selected answer for el-2").click()
    expect(second.locator("p.status")).to_have_text("Choose one of the candidates first.")
    second.locator("input[type=radio]").first.check()
    second.get_by_role("button", name="Use selected answer for el-2").click()
    second = card(page, "el-2")
    expect(second.locator(".badge").first).to_have_text("proposed")
    second.get_by_role("button", name="Approve repair for el-2").click()
    expect(card(page, "el-2")).to_contain_text("Saved as code version 2. Assertions were not changed.")

    card(page, "el-1").get_by_role("button", name="Reject for el-1").click()
    first = card(page, "el-1")
    expect(first.locator(".badge").first).to_have_text("rejected")
    expect(first.get_by_role("button")).to_have_count(0)


# ---------------------------------------------------------------- blocks 1-4 + 6 live

def test_prefill_and_diff_without_code(page, app_server, site):
    app = app_server()
    old_id = ui_inspect(page, app, site, "v1")
    page.locator('.workspace-nav a[href="#maintenance-panel"]').click()
    page.click("#rescan-inspection-id")  # focusing the panel copies the live inspection ID
    expect(page.locator("#rescan-inspection-id")).to_have_value(old_id)
    site.show("v2a")
    status = ui_rescan(page, old_id)
    expect(status).to_have_text("Rescan complete. The previous snapshot is kept.")
    results = page.locator("#maintenance-results")
    expect(results).to_contain_text("What changed")
    expect(results).to_contain_text("Enter a code ID to get repair proposals.")
    expect(page.locator("article.repair-card")).to_have_count(0)
    # block 3/4: the old snapshot is still stored, the rescan stored a new one
    s, old = app.api("GET", f"/api/inspections/{old_id}")
    assert s == 200 and len(old["elements"]) == 4


def test_manual_inspection_id_is_not_overwritten(page, app_server, site):
    app = app_server()
    live_id = ui_inspect(page, app, site, "v1")
    page.locator('.workspace-nav a[href="#maintenance-panel"]').click()
    type_into(page, "#rescan-inspection-id", "typed-by-tester")
    page.click("#rescan-code-id")
    expect(page.locator("#rescan-inspection-id")).to_have_value("typed-by-tester")


def test_click_then_type_replaces_prefilled_id(page, app_server, site):
    """Fixed bug: clicking the empty field pre-fills the live ID AND selects it,
    so typing or pasting replaces it instead of landing inside it."""
    app = app_server()
    live_id = ui_inspect(page, app, site, "v1")
    page.locator('.workspace-nav a[href="#maintenance-panel"]').click()
    field = page.locator("#rescan-inspection-id")
    field.click()
    expect(field).to_have_value(live_id)
    assert page.evaluate("[document.activeElement.selectionStart, document.activeElement.selectionEnd]") == [0, len(live_id)]
    page.keyboard.type("other-id")
    expect(field).to_have_value("other-id")
    page.click("#rescan-code-id")
    field.click()  # a hand-typed ID is never replaced again
    expect(field).to_have_value("other-id")


def test_click_then_paste_replaces_prefilled_id(page, app_server, site):
    live_id = ui_inspect(page, app_server(), site, "v1")
    page.locator('.workspace-nav a[href="#maintenance-panel"]').click()
    page.click("#rescan-inspection-id")
    page.keyboard.insert_text("pasted-id")  # what a paste does
    expect(page.locator("#rescan-inspection-id")).to_have_value("pasted-id")
    assert live_id not in page.input_value("#rescan-inspection-id")


def test_auto_filled_id_follows_a_new_inspection(page, app_server, site):
    app = app_server()
    first = ui_inspect(page, app, site, "v1")
    page.locator('.workspace-nav a[href="#maintenance-panel"]').click()
    page.click("#rescan-inspection-id")
    expect(page.locator("#rescan-inspection-id")).to_have_value(first)
    page.locator('.workspace-nav a[href="#inspection-panel"]').click()
    page.click("#reinspect-button")
    expect(page.locator("#inspection-status")).to_have_text("Re-inspection complete.")
    second = page.evaluate("liveInspectionId")
    assert second != first
    page.locator('.workspace-nav a[href="#maintenance-panel"]').click()
    page.click("#rescan-inspection-id")
    expect(page.locator("#rescan-inspection-id")).to_have_value(second)


def test_renamed_element_repair_approved_gate_g4(page, app_server, site):
    app = app_server()
    old_id = ui_inspect(page, app, site, "v1")
    source_v1 = seed_code(app, "ui-c1", old_id)
    site.show("v2a")
    expect(ui_rescan(page, old_id, "ui-c1")).to_have_attribute("data-tone", "success")
    expect(page.locator("article.repair-card")).to_have_count(1)
    repair = card(page, "el-2")
    expect(repair.locator(".badge").first).to_have_text("proposed")
    expect(repair).to_contain_text('Email address')
    assert len(code_versions(app, "ui-c1")) == 1  # nothing changes before approval

    repair.get_by_role("button", name="Approve repair for el-2").click()
    expect(card(page, "el-2")).to_contain_text("Saved as code version 2. Assertions were not changed.")
    expect(card(page, "el-2").get_by_role("button")).to_have_count(0)
    versions = code_versions(app, "ui-c1")
    assert [v["version"] for v in versions] == [1, 2]
    source_v2 = code_source(app, "ui-c1", 2)
    changed = [line for line in difflib.unified_diff(source_v1.splitlines(), source_v2.splitlines(), n=0, lineterm="")
               if line[:1] in "+-" and line[:3] not in ("+++", "---")]
    assert len(changed) == 2 and all('"el-2"' in line for line in changed), changed
    assert "to_have_text('Welcome')" in source_v2

    # Same page again: nothing to repair now.
    ui_rescan(page, old_id, "ui-c1")
    expect(page.locator("#maintenance-results")).to_contain_text("No locator in this code needs repairing.")


def test_stale_repair_is_refused_in_the_ui(page, app_server, site):
    app = app_server()
    old_id = ui_inspect(page, app, site, "v1")
    seed_code(app, "ui-c4", old_id)
    site.show("v2a")
    s, first = app.api("POST", "/api/rescan", {"inspectionId": old_id, "codeId": "ui-c4"})
    assert s == 200
    ui_rescan(page, old_id, "ui-c4")  # second proposal from the same code version 1
    first_id = first["repairs"][0]["repairId"]
    assert app.api("POST", f"/api/repairs/{first_id}/approve")[0] == 200  # code is now version 2
    repair = card(page, "el-2")
    repair.get_by_role("button", name="Approve repair for el-2").click()
    expect(repair.locator("p.status")).to_have_text(re.compile("rescan"))
    expect(repair.locator("p.status")).to_have_attribute("data-tone", "error")
    expect(repair.get_by_role("button", name="Approve repair for el-2")).to_be_enabled()
    assert len(code_versions(app, "ui-c4")) == 2


def test_ambiguous_repair_needs_answer(page, app_server, site):
    app = app_server()
    old_id = ui_inspect(page, app, site, "v1")
    seed_code(app, "ui-c2", old_id)
    site.show("v2b")
    ui_rescan(page, old_id, "ui-c2")
    results = page.locator("#maintenance-results")
    expect(results).to_contain_text("Added")
    repair = card(page, "el-4")
    expect(repair.locator(".badge").first).to_have_text("needs clarification")
    expect(repair.locator("p.question")).not_to_have_text("")
    expect(repair.locator("input[type=radio]")).to_have_count(2)
    expect(repair.get_by_role("button", name="Approve repair for el-4")).to_have_count(0)
    repair.get_by_role("button", name="Use selected answer for el-4").click()
    expect(repair.locator("p.status")).to_have_text("Choose one of the candidates first.")
    repair.get_by_label(re.compile("Sign on")).check()
    repair.get_by_role("button", name="Use selected answer for el-4").click()
    repair = card(page, "el-4")
    expect(repair.locator(".badge").first).to_have_text("proposed")
    expect(repair.locator(".candidate")).to_have_count(1)
    repair.get_by_role("button", name="Approve repair for el-4").click()
    expect(card(page, "el-4")).to_contain_text("Saved as code version 2")
    source = code_source(app, "ui-c2", 2)
    assert '"name": "Sign on"' in source and '"name": "Email"' in source


def test_removed_element_has_no_repair(page, app_server, site):
    app = app_server()
    old_id = ui_inspect(page, app, site, "v1")
    seed_code(app, "ui-c3", old_id)
    site.show("v2c")
    ui_rescan(page, old_id, "ui-c3")
    expect(page.locator("#maintenance-results")).to_contain_text("Removed el-4")
    repair = card(page, "el-4")
    expect(repair.locator(".badge").first).to_have_text("no candidate")
    expect(repair).to_contain_text("The element is gone. No repair is proposed")
    expect(repair.get_by_role("button")).to_have_count(0)
    assert len(code_versions(app, "ui-c3")) == 1


def test_reject_repair_keeps_code(page, app_server, site):
    app = app_server()
    old_id = ui_inspect(page, app, site, "v1")
    seed_code(app, "ui-c5", old_id)
    site.show("v2a")
    ui_rescan(page, old_id, "ui-c5")
    card(page, "el-2").get_by_role("button", name="Reject for el-2").click()
    repair = card(page, "el-2")
    expect(repair.locator(".badge").first).to_have_text("rejected")
    expect(repair.get_by_role("button")).to_have_count(0)
    assert len(code_versions(app, "ui-c5")) == 1
    s, listed = app.api("GET", "/api/repairs?codeId=ui-c5")
    assert s == 200 and [r["status"] for r in listed] == ["rejected"]
    assert app.api("POST", f"/api/repairs/{listed[0]['repairId']}/approve")[0] == 409


def test_unchanged_page(page, app_server, site):
    app = app_server()
    old_id = ui_inspect(page, app, site, "v1")
    seed_code(app, "ui-c6", old_id)
    ui_rescan(page, old_id, "ui-c6")
    results = page.locator("#maintenance-results")
    expect(results).to_contain_text("0 changed, 0 added, 0 removed, 4 unchanged")
    expect(results).to_contain_text("No differences found.")
    expect(results).to_contain_text("No locator in this code needs repairing.")


def test_maintenance_errors_in_the_ui(page, app_server, site):
    app = app_server()
    old_id = ui_inspect(page, app, site, "v1")
    page.locator('.workspace-nav a[href="#maintenance-panel"]').click()
    type_into(page, "#rescan-inspection-id", "")
    page.click("#rescan-button")  # required field: browser blocks the request
    expect(page.locator("#maintenance-status")).to_have_text("")
    status = ui_rescan(page, UNKNOWN)
    expect(status).to_have_attribute("data-tone", "error")
    expect(status).to_contain_text("not found")
    expect(page.locator("#rescan-button")).to_be_enabled()
    status = ui_rescan(page, "not-a-uuid")  # fixed: was the raw "badly formed hexadecimal UUID string"
    expect(status).to_have_text("Inspection not found")
    status = ui_rescan(page, old_id, "no-such-code")
    expect(status).to_have_attribute("data-tone", "error")
    expect(status).to_contain_text("not found")
    page.route("**/api/rescan", lambda route: route.abort())
    status = ui_rescan(page, old_id)
    expect(status).to_have_text("Could not reach the server. Check the connection and try again.")


# ---------------------------------------------------------------- block 4: API edges

def test_api_edges(app_server, site):
    app = app_server()
    site.show("v1")
    s, base = app.api("POST", "/api/inspect", {"url": site.url})
    assert s == 200
    old_id = base["inspectionId"]
    seed_code(app, "api-c1", old_id)
    site.show("v2b")
    s, d = app.api("POST", "/api/rescan", {"inspectionId": old_id, "codeId": "api-c1"})
    assert s == 200
    repair = next(r for r in d["repairs"] if r["oldElementId"] == "el-4")
    rid = repair["repairId"]
    assert app.api("GET", f"/api/diff?old={old_id}&new={d['newInspectionId']}")[0] == 200
    assert app.api("GET", f"/api/diff?old=x&new={old_id}")[0] == 404
    assert app.api("GET", f"/api/repairs/{rid}")[1]["status"] == "needs_clarification"
    assert app.api("GET", f"/api/repairs/{UNKNOWN}")[0] == 404
    assert app.api("GET", "/api/repairs/not-a-uuid")[0] == 404
    assert app.api("POST", f"/api/repairs/{rid}/approve")[0] == 409  # not answered yet
    assert app.api("POST", f"/api/repairs/{rid}/answer", {"chosenElementId": "el-1"})[0] == 422
    assert app.api("POST", f"/api/repairs/{rid}/answer", {})[0] == 422
    s, answered = app.api("POST", f"/api/repairs/{rid}/answer", {"chosenElementId": repair["candidates"][0]["newElementId"]})
    assert s == 200 and answered["status"] == "proposed"
    assert app.api("POST", f"/api/repairs/{rid}/answer", {"chosenElementId": "el-5"})[0] == 409
    assert app.api("POST", f"/api/repairs/{rid}/approve")[0] == 200
    assert app.api("POST", f"/api/repairs/{rid}/approve")[0] == 409
    assert app.api("POST", f"/api/repairs/{rid}/reject")[0] == 409
    assert app.api("POST", f"/api/repairs/{UNKNOWN}/reject")[0] == 404
    assert app.api("POST", "/api/rescan", {})[0] == 422
    assert app.api("POST", "/api/rescan", {"inspectionId": "not-a-uuid"}) == (404, {"error": "Inspection not found"})
    assert app.api("POST", "/api/rescan", {"inspectionId": old_id, "codeId": "nope"})[0] == 404
    s, everything = app.api("GET", "/api/repairs")
    assert s == 200 and any(r["repairId"] == rid for r in everything)
