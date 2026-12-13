"""Opt-in live checks. Run from the repository root: python -m scripts.verify_automationexercise.

Uses real inspections and the plan/code APIs, then runs reviewed generated code
in fresh headed browser contexts. Each case starts at Home. Creates no accounts
and sends no contact messages. Evidence is saved under data/automationexercise-check.
This is a verification harness, not the missing G3 execution service.
"""
import importlib.util
import json
import time
from pathlib import Path

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from app.app import app

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "automationexercise-check"
HOME = "https://automationexercise.com/"


def save(name, value):
    (OUT / name).write_text(json.dumps(value, indent=2), encoding="utf-8")


def request(client, method, url, body=None):
    response = client.request(method, url, json=body)
    if not response.is_success:
        raise RuntimeError(f"{method} {url}: {response.status_code}: {response.text[:1200]}")
    return response.json()


def element(snapshot, **attributes):
    found = [e for e in snapshot["elements"]
             if all(e["attributes"].get(k) == v for k, v in attributes.items())]
    if len(found) != 1:
        raise ValueError(f"Expected one observed element for {attributes}, got {len(found)}")
    return found[0]["id"]


def case(case_id, title, steps, assertions):
    return {"id": case_id, "title": title, "steps": steps, "assertions": assertions,
            "expectedResult": title, "requirementSource": title,
            "preconditions": ["Start at Home with a fresh browser context"],
            "needsClarification": False}


def step(action, element_id, value=None):
    return {"action": action, "elementId": element_id, "value": value}


def reviewed_cases(name, snapshot):
    eid = lambda **attrs: element(snapshot, **attrs)
    nav = lambda href: step("click", eid(href=href))
    if name == "login":
        return [case("login-invalid", "Invalid credentials show Your email or password is incorrect!", [
            nav("/login"), step("fill", eid(**{"data-qa": "login-email"}), "nobody@example.invalid"),
            step("fill", eid(**{"data-qa": "login-password"}), "InvalidPassword123!"),
            step("click", eid(**{"data-qa": "login-button"})),
        ], [{"kind": "text_visible", "text": "Your email or password is incorrect!"}]),
        case("signup-next", "Signup proceeds to Enter Account Information without creating an account", [
            nav("/login"), step("fill", eid(**{"data-qa": "signup-name"}), "Automation Check"),
            step("fill", eid(**{"data-qa": "signup-email"}), f"check-{time.time_ns()}@example.invalid"),
            step("click", eid(**{"data-qa": "signup-button"})),
        ], [{"kind": "url_contains", "text": "/signup"},
            {"kind": "text_visible", "text": "Enter Account Information"}])]
    if name == "products":
        return [case("search", "Search for Blue Top displays Searched Products and Blue Top", [
            nav("/products"), step("fill", eid(id="search_product"), "Blue Top"),
            step("click", eid(id="submit_search")),
        ], [{"kind": "text_visible", "text": "Searched Products"}]),
        case("detail", "Product details show Blue Top", [
            nav("/products"), step("click", eid(href="/product_details/1")),
        ], [{"kind": "url_contains", "text": "/product_details/1"},
            {"kind": "text_visible", "text": "Blue Top"}])]
    return [case("contact", "Contact form retains the entered name and message", [
        nav("/contact_us"), step("fill", eid(**{"data-qa": "name"}), "Automation Check"),
        step("fill", eid(**{"data-qa": "email"}), "check@example.invalid"),
        step("fill", eid(**{"data-qa": "subject"}), "Form validation check"),
        step("fill", eid(**{"data-qa": "message"}), "Testing form fields only."),
    ], [{"kind": "value", "elementId": eid(**{"data-qa": "name"}), "text": "Automation Check"},
        {"kind": "value", "elementId": eid(**{"data-qa": "message"}), "text": "Testing form fields only."}])]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    summary = {"target": HOME, "startEachCaseAtHome": True, "workflow": [], "tests": []}
    modules = []
    with TestClient(app) as client:
        for name, path in [("home", ""), ("login", "login"), ("products", "products"), ("contact", "contact_us")]:
            snapshot = request(client, "POST", "/api/inspect", {"url": HOME + path})
            save(name + ".json", snapshot)
            print(f"INSPECT {name}: {len(snapshot['elements'])} elements", flush=True)
            if name == "home":
                continue
            cases = reviewed_cases(name, snapshot)
            ids = list(dict.fromkeys(s["elementId"] for c in cases for s in c["steps"]))
            requirements = "Start every case at Home, then click the navigation link. " + " ".join(c["title"] for c in cases)
            draft = request(client, "POST", "/api/plans", {
                "inspectionId": snapshot["inspectionId"], "elementIds": ids, "requirements": requirements})
            save(name + "-model-draft.json", draft)
            usage = draft.get("usage", {})
            print(f"MODEL {name}: {usage.get('provider')} valid={usage.get('outputValid')}", flush=True)
            plan_id = draft["planId"]
            # Verify G1 before submitting the reviewed concrete cases.
            blocked = client.post("/api/code", json={"planId": plan_id})
            assert blocked.status_code == 409, blocked.text
            plan = request(client, "PUT", f"/api/plans/{plan_id}", {
                "baseVersion": draft["version"], "requirements": requirements,
                "testCases": cases, "openQuestions": []})
            plan = request(client, "POST", f"/api/plans/{plan_id}/approve", {"baseVersion": plan["version"]})
            code = request(client, "POST", "/api/code", {"planId": plan_id})
            # The generator opens the inspected URL by default. This reviewed edit
            # makes Home the entry point; every case already clicks its observed nav link.
            source = code["source"].replace(
                "BASE_URL = " + json.dumps(snapshot["sourceUrl"]), "BASE_URL = " + json.dumps(HOME))
            code = request(client, "PUT", f"/api/code/{code['codeId']}", {
                "source": source, "note": "Start every case at Home and navigate to the target"})
            assert code["validation"]["ok"], code["validation"]
            code = request(client, "POST", f"/api/code/{code['codeId']}/approve?version={code['version']}")
            save(name + "-reviewed-plan.json", plan)
            save(name + "-reviewed-code.json", code)
            path = OUT / (name + "_generated.py")
            path.write_text(source, encoding="utf-8")
            spec = importlib.util.spec_from_file_location(name + "_checks", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            modules.append((name, module))
            summary["workflow"].append({"feature": name, "inspectionId": snapshot["inspectionId"],
                "planId": plan_id, "codeId": code["codeId"], "provider": usage.get("provider"),
                "fallbackUsed": usage.get("fallbackUsed"), "G1BlockedDraft": True, "G2Validated": True})
            save("summary.json", summary)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        try:
            for name, module in modules:
                for test_name, test in vars(module).items():
                    if not test_name.startswith("test_") or not callable(test):
                        continue
                    context = browser.new_context()
                    page = context.new_page()
                    page.set_default_timeout(15000)
                    page.set_default_navigation_timeout(30000)
                    started = time.monotonic()
                    result = {"name": test_name}
                    try:
                        test(page)
                        if name == "products" and "search" in test_name:
                            expect(page.locator(".features_items .productinfo p")).to_have_text(["Blue Top"])
                        result["status"] = "passed"
                    except Exception as exc:
                        result.update(status="failed", error=str(exc)[:2000])
                    result["seconds"] = round(time.monotonic() - started, 2)
                    page.screenshot(path=str(OUT / (test_name + ".png")))
                    context.close()
                    summary["tests"].append(result)
                    save("summary.json", summary)
                    print(json.dumps(result), flush=True)
            # Native required-field validation, checked without submitting user data.
            for name, href, field, submit in [
                ("login-required", "/login", '[data-qa="login-email"]', '[data-qa="login-button"]'),
                ("signup-required", "/login", '[data-qa="signup-name"]', '[data-qa="signup-button"]'),
                ("contact-required", "/contact_us", '[data-qa="email"]', '[data-qa="submit-button"]'),
            ]:
                context = browser.new_context()
                page = context.new_page()
                result = {"name": name}
                try:
                    page.goto(HOME, wait_until="domcontentloaded")
                    page.locator(f'header a[href="{href}"]').click()
                    page.locator(submit).click()
                    assert page.locator(field).evaluate("e => e.validity.valueMissing")
                    assert page.url == HOME.rstrip("/") + href
                    result["status"] = "passed"
                except Exception as exc:
                    result.update(status="failed", error=str(exc)[:2000])
                page.screenshot(path=str(OUT / (name + ".png")))
                context.close()
                summary["tests"].append(result)
                save("summary.json", summary)
                print(json.dumps(result), flush=True)
        finally:
            browser.close()
    failures = [t for t in summary["tests"] if t["status"] != "passed"]
    print(f"{len(summary['tests']) - len(failures)}/{len(summary['tests'])} live tests passed", flush=True)
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())
