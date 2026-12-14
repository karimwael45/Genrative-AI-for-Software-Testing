"""Phase 1 features, through the web page: inspect, scope, sample, evidence,
selection, suggestions, every model fallback, clarification, call log, errors."""
import re

import pytest
from playwright.sync_api import expect

expect.set_options(timeout=60_000)


def open_app(page, app, query=""):
    page.goto(app.base + "/" + query)
    expect(page.locator("#inspect-button")).to_be_enabled()


def inspect(page, site, types=(), selector="", reinspect=False):
    page.fill("#url", site.url)
    if page.locator(".scope-disclosure").get_attribute("open") is None:
        page.locator(".scope-disclosure summary").click()
    for value in ("button", "link", "input", "textarea", "select", "form"):
        page.locator(f'#scope-types input[value="{value}"]').set_checked(value in types)
    page.fill("#scope-selector", selector)
    page.click("#reinspect-button" if reinspect else "#inspect-button")
    expect(page.locator("#inspection-status")).to_have_attribute("data-tone", re.compile("success|error"))


def live_suggestion(page, app, site, ids=("el-2",), goal="Check how the email field handles invalid input"):
    site.show("v1")
    open_app(page, app)
    inspect(page, site)
    expect(page.locator("#inspection-status")).to_have_text("Inspection complete.")
    for element_id in ids:
        page.locator(f'#elements input[value="{element_id}"]').check()
    page.fill("#goal", goal)
    page.click("#suggest")
    expect(page.locator("#assistant-status")).to_have_attribute("data-tone", re.compile("success|error"))


# ---------------------------------------------------------------- page start

def test_initial_state(page, app_server):
    open_app(page, app_server())
    expect(page.locator("#reinspect-button")).to_be_disabled()
    expect(page.locator("#suggest")).to_be_disabled()
    expect(page.locator("#empty-heading")).to_have_text("No inspection yet")
    expect(page.locator("#element-count")).to_have_text("—")
    expect(page.locator("#selection-count")).to_have_text("0 selected")
    expect(page.locator("#selection-hint")).to_have_text("Run a live inspection to enable suggestions.")
    expect(page.locator("#result")).to_be_hidden()
    expect(page.locator("#maintenance-panel")).to_be_hidden()
    page.locator('.workspace-nav a[href="#maintenance-panel"]').click()
    expect(page.locator("#maintenance-panel")).to_be_visible()
    expect(page.locator("#maintenance-mock")).to_be_hidden()


def test_load_sample_does_not_enable_suggestions(page, app_server):
    open_app(page, app_server())
    page.click("#sample")
    expect(page.locator("#inspection-status")).to_have_text("Sample inspection loaded.")
    expect(page.locator("#snapshot-kind")).to_have_text("Sample")
    expect(page.locator("#source")).to_have_text("http://localhost:8000/login")
    expect(page.locator("#element-count")).to_have_text("2")
    expect(page.locator("#locator-count")).to_have_text("2")
    expect(page.locator("#inspection-time")).to_have_text("—")
    expect(page.locator("#reinspect-button")).to_be_disabled()
    page.locator('#elements input[value="el-1"]').check()
    page.fill("#goal", "Anything")
    expect(page.locator("#selection-count")).to_have_text("1 selected")
    expect(page.locator("#suggest")).to_be_disabled()
    expect(page.locator("#selection-hint")).to_have_text("Run a live inspection to enable suggestions.")


# ---------------------------------------------------------------- URL checks

def test_url_must_be_given_and_http(page, app_server):
    open_app(page, app_server())
    page.click("#inspect-button")  # empty: browser 'required' check, no request
    assert page.eval_on_selector("#url", "el => !el.validity.valid")
    expect(page.locator("#inspection-status")).to_have_text("")
    page.fill("#url", "ftp://localhost:8000/login.html")
    page.click("#inspect-button")
    assert "http://" in page.eval_on_selector("#url", "el => el.validationMessage")
    expect(page.locator("#inspection-status")).to_have_text("")


@pytest.mark.parametrize("url", [
    "http://example.com/",
    "http://localhost:8001/login.html",
    "http://user:pw@localhost:8000/login.html",
])
def test_url_outside_allowlist_is_refused(page, app_server, url):
    open_app(page, app_server())
    page.fill("#url", url)
    page.click("#inspect-button")
    status = page.locator("#inspection-status")
    expect(status).to_have_attribute("data-tone", "error")
    expect(status).to_have_text(re.compile("allowlist|valid HTTP", re.I))
    expect(page.locator("#reinspect-button")).to_be_disabled()


# ---------------------------------------------------------------- live inspect

def test_inspect_reinspect_and_evidence(page, app_server, site):
    site.show("v1")
    open_app(page, app_server())
    page.fill("#url", site.url)
    page.click("#inspect-button")
    # While the inspector runs, every control that could start a 2nd task is locked.
    expect(page.locator("#inspect-button")).to_have_text("Inspecting…")
    expect(page.locator("#sample")).to_be_disabled()
    expect(page.locator("#reinspect-button")).to_be_disabled()
    expect(page.locator("#inspection-scope")).to_have_attribute("disabled", "")
    expect(page.locator("#scope-selector")).to_be_disabled()
    expect(page.locator('#scope-types input[value="button"]')).to_be_disabled()
    assert page.eval_on_selector("#url", "el => el.readOnly")
    expect(page.locator("#inspection-status")).to_have_text("Inspection complete.")
    expect(page.locator("#inspect-button")).to_have_text("Inspect page")
    expect(page.locator("#snapshot-kind")).to_have_text("Live")
    expect(page.locator("#source")).to_have_text(site.url)
    expect(page.locator("#element-count")).to_have_text("4")
    expect(page.locator("#inspection-time")).to_have_text(re.compile(r"ms$"))
    expect(page.locator("#elements > li")).to_have_count(4)
    expect(page.locator("#reinspect-button")).to_be_enabled()
    expect(page.locator("#selection-hint")).to_have_text("Select one or more inspected elements.")

    toggle = page.locator(".evidence-toggle").first
    expect(toggle).to_have_attribute("aria-expanded", "false")
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    evidence = page.locator("#evidence-0")
    expect(evidence).to_be_visible()
    expect(evidence).to_contain_text("Candidate locators")
    expect(evidence).to_contain_text("Observed attributes")
    expect(evidence.locator(".locator-meta").first).to_contain_text("match")
    toggle.click()
    expect(evidence).to_be_hidden()

    page.click("#reinspect-button")
    expect(page.locator("#reinspect-button")).to_have_text("Re-inspecting…")
    expect(page.locator("#inspection-status")).to_have_text("Re-inspection complete.")
    expect(page.locator("#elements > li")).to_have_count(4)


def test_scope_types_and_selector(page, app_server, site):
    site.show("v1")
    open_app(page, app_server())
    inspect(page, site, types=("button",))
    expect(page.locator("#inspection-status")).to_have_text("Inspection complete.")
    expect(page.locator("#elements > li")).to_have_count(1)
    expect(page.locator("#elements small")).to_have_text(re.compile("^button"))

    inspect(page, site, types=("input",), selector="#login-form")
    expect(page.locator("#inspection-status")).to_have_text("Inspection complete.")
    expect(page.locator("#elements > li")).to_have_count(2)

    inspect(page, site, types=("button", "input"))
    expect(page.locator("#elements > li")).to_have_count(3)

    inspect(page, site, types=("link",))  # the page has no links
    expect(page.locator("#element-count")).to_have_text("0")
    expect(page.locator("#empty-heading")).to_have_text("No elements found")
    expect(page.locator("#element-picker")).to_be_hidden()
    expect(page.locator("#selection-hint")).to_have_text("Inspect a page with selectable elements.")

    inspect(page, site, selector="#does-not-exist")
    status = page.locator("#inspection-status")
    if status.get_attribute("data-tone") == "error":
        expect(status).not_to_have_text("")
    else:
        expect(page.locator("#element-count")).to_have_text("0")


# ---------------------------------------------------------------- suggestions

def test_selection_goal_and_hints(page, app_server, site):
    site.show("v1")
    open_app(page, app_server())
    inspect(page, site)
    hint = page.locator("#selection-hint")
    expect(hint).to_have_text("Select one or more inspected elements.")
    page.locator('#elements input[value="el-2"]').check()
    page.locator('#elements input[value="el-3"]').check()
    expect(page.locator("#selection-count")).to_have_text("2 selected")
    expect(hint).to_have_text("Enter a testing goal.")
    page.fill("#goal", "   ")
    expect(page.locator("#suggest")).to_be_disabled()
    page.fill("#goal", "Check the login form")
    expect(hint).to_be_hidden()
    expect(page.locator("#suggest")).to_be_enabled()
    page.locator('#elements input[value="el-2"]').uncheck()
    page.locator('#elements input[value="el-3"]').uncheck()
    expect(page.locator("#suggest")).to_be_disabled()


def test_good_suggestion_cache_call_log(page, app_server, site):
    app = app_server("good")
    live_suggestion(page, app, site, ids=("el-2", "el-3"))
    expect(page.locator("#assistant-status")).to_have_text("Suggestion ready.")
    expect(page.locator("#provider-badge")).to_have_text("groq · fake-groq-model")
    for hidden in ("#mock-warning", "#fallback-warning", "#grounding-warning", "#clarification-form",
                   "#token-estimate", "#cached-reply"):
        expect(page.locator(hidden)).to_be_hidden()
    blocks = page.locator("#suggestion-blocks")
    for heading in ("Summary", "Observations", "Next action"):
        expect(blocks.get_by_role("heading", name=heading)).to_be_visible()
    expect(blocks).to_contain_text("Cited elements: el-2, el-3")
    expect(page.locator('.element-row[data-element-id="el-2"]')).to_have_class(re.compile("is-cited"))
    expect(page.locator('.element-row[data-element-id="el-1"]')).not_to_have_class(re.compile("is-cited"))
    expect(page.locator("#model-name")).to_have_text("fake-groq-model")
    expect(page.locator("#input-tokens")).to_have_text("321")
    expect(page.locator("#output-tokens")).to_have_text("45")
    expect(page.locator("#response-time")).to_have_text(re.compile("ms$"))

    page.click("#suggest")  # same request: served from the cache
    expect(page.locator("#cached-reply")).to_be_visible()

    page.click("#call-log summary")
    expect(page.locator("#log-rows tr")).to_have_count(2)
    expect(page.locator("#log-rows")).to_contain_text("(cached)")
    expect(page.locator("#log-average")).to_have_text(re.compile("ms$"))

    page.fill("#goal", "A different goal")  # editing clears the old suggestion
    expect(page.locator("#result")).to_be_hidden()
    page.click("#suggest")
    expect(page.locator("#cached-reply")).to_be_hidden()
    expect(page.locator("#log-rows tr")).to_have_count(3)  # log is open: it reloads by itself

    page.locator('#elements input[value="el-3"]').uncheck()  # changing the selection clears it too
    expect(page.locator("#result")).to_be_hidden()


def test_inspection_survives_usage_navigation_and_reload(page, app_server, site):
    app = app_server("good")
    live_suggestion(page, app, site, goal="Verify that sign-in has an email field")
    # A marker on the document detects accidental navigation while switching tabs.
    page.evaluate("window.inspectionDocumentMarker = true")
    page.locator('.workspace-nav a[href="#usage-panel"]').click()
    expect(page.locator("#usage-body")).to_contain_text("fake-groq-model")
    page.go_back()
    expect(page.locator("#result")).to_be_visible()
    assert page.evaluate("window.inspectionDocumentMarker")

    page.reload()
    expect(page.locator("#snapshot-kind")).to_have_text("Live")
    expect(page.locator('#elements input[value="el-2"]')).to_be_checked()
    expect(page.locator("#goal")).to_have_value("Verify that sign-in has an email field")
    expect(page.locator("#provider-badge")).to_have_text("groq · fake-groq-model")


def test_clarification_and_refine(page, app_server, site):
    live_suggestion(page, app_server("clarify"), site)
    form = page.locator("#clarification-form")
    expect(form).to_be_visible()
    expect(page.locator("#clarification-question")).to_have_text(re.compile(r"\?$"))
    expect(page.locator("#refine")).to_be_disabled()
    page.fill("#clarification-answer", "An error message appears under the field.")
    expect(page.locator("#refine")).to_be_enabled()
    page.click("#refine")
    expect(page.locator("#assistant-status")).to_have_text("Refined suggestion ready.")
    expect(form).to_be_hidden()
    expect(page.locator("#result-heading")).to_be_focused()


def test_grounding_warning(page, app_server, site):
    live_suggestion(page, app_server("ungrounded"), site)
    expect(page.locator("#grounding-warning")).to_be_visible()
    expect(page.locator("#grounding-message")).to_contain_text("el-99")


@pytest.mark.parametrize("mode,reason", [
    ("bad_key", "HTTP 401"),
    ("rate_limit", "Rate limit"),
    ("missing_key", "Missing API key"),
    ("timeout", "unreachable"),
    ("bad_shape", "Unexpected Groq response shape"),
])
def test_fallback_to_ollama(page, app_server, site, mode, reason):
    live_suggestion(page, app_server(mode), site)
    expect(page.locator("#assistant-status")).to_have_text("Suggestion ready.")
    expect(page.locator("#provider-badge")).to_have_text("ollama · fake-ollama")
    expect(page.locator("#fallback-warning")).to_be_visible()
    expect(page.locator("#fallback-reason")).to_contain_text(reason)
    expect(page.locator("#mock-warning")).to_be_hidden()
    expect(page.locator("#input-tokens")).to_have_text("200")
    expect(page.locator("#output-tokens")).to_have_text("30")
    page.click("#suggest")  # a fallback reply is never cached
    expect(page.locator("#assistant-status")).to_have_text("Suggestion ready.")
    expect(page.locator("#cached-reply")).to_be_hidden()


def test_mock_is_last_resort_and_labelled(page, app_server, site):
    live_suggestion(page, app_server("mock_last"), site)
    expect(page.locator("#mock-warning")).to_be_visible()
    expect(page.locator("#fallback-warning")).to_be_visible()
    expect(page.locator("#fallback-reason")).to_contain_text("groq")
    expect(page.locator("#fallback-reason")).to_contain_text("ollama")
    expect(page.locator("#token-estimate")).to_be_visible()
    expect(page.locator("#provider-badge")).to_contain_text("mock")


def test_no_fallback_shows_error(page, app_server, site):
    live_suggestion(page, app_server("no_fallback"), site)
    status = page.locator("#assistant-status")
    expect(status).to_have_attribute("data-tone", "error")
    expect(status).not_to_have_text("")
    expect(page.locator("#result")).to_be_hidden()
    expect(page.locator("#suggest")).to_be_enabled()


def test_unparseable_model_output_is_shown_raw(page, app_server, site):
    live_suggestion(page, app_server("garbage"), site)
    blocks = page.locator("#suggestion-blocks")
    expect(blocks.get_by_role("heading", name="Model reply")).to_be_visible()
    expect(blocks).to_contain_text("could not be parsed")


# ---------------------------------------------------------------- network errors

def test_server_unreachable_and_bad_responses(page, app_server, site):
    app = app_server()
    open_app(page, app)
    page.fill("#url", site.url)
    page.route("**/api/inspect", lambda route: route.abort())
    page.click("#inspect-button")
    expect(page.locator("#inspection-status")).to_have_text(
        "Could not reach the server. Check the connection and try again.")
    page.unroute("**/api/inspect")
    page.route("**/api/inspect", lambda route: route.fulfill(status=500, body="oops"))
    page.click("#inspect-button")
    expect(page.locator("#inspection-status")).to_have_text("Request failed (HTTP 500). Try again.")
    page.unroute("**/api/inspect")
    page.route("**/api/inspect", lambda route: route.fulfill(status=200, json={"elements": "nope"}))
    page.click("#inspect-button")
    expect(page.locator("#inspection-status")).to_have_text("The server returned an incomplete inspection.")
    page.unroute("**/api/inspect")


def test_call_log_error(page, app_server, site):
    live_suggestion(page, app_server("good"), site, goal="Call log error check")
    page.route("**/api/logs*", lambda route: route.abort())
    page.click("#call-log summary")
    expect(page.locator("#log-status")).to_have_text("Could not load the call log.")
