"""Try code generation without the server or UI.

  python -m model.codegen_cli --inspection evidence/inspection_output.json --plan contracts/sample-plan.json
  python -m model.codegen_cli ... --provider ollama --out generated_test.py
  python -m model.codegen_cli ... --out evidence/phase2-mohamed/generated_test.py \
                                  --save evidence/phase2-mohamed/codegen_usage_log.json
  python -m model.codegen_cli ... --seed plan-1     # store inspection + plan so the UI can generate from "plan-1"

--seed is a DEVELOPMENT shortcut for trying slice B before the test-plan screens exist. The real
plan approval (gate G1) belongs to the test-design slice; --seed only accepts a plan file whose
status is already "approved" and never approves anything itself.
"""
import argparse
import json
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

from model.cli import append_log

from model.code_validation import validate_code
from model.codegen import CodegenError, generate_code
from model.model import load_model_config
from model.providers import ProviderError


def read_json(path: str):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--inspection", required=True)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--provider", choices=["groq", "gemini", "ollama", "mock"],
                        help="force one provider (no fallbacks)")
    parser.add_argument("--out", help="write the generated code to this file")
    parser.add_argument("--save", help="append this call to a JSON usage log (evidence)")
    parser.add_argument("--seed", metavar="PLAN_ID", help="development only: store the inspection and the plan")
    args = parser.parse_args()

    inspection, plan = read_json(args.inspection), read_json(args.plan)
    cfg = load_model_config()
    if args.provider:
        cfg = {**cfg, "provider": args.provider, "fallbacks": [], "fallback_provider": None}
    try:
        out = generate_code(plan, inspection, cfg)
    except CodegenError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        for warning in exc.warnings:
            print(f"  - {warning}", file=sys.stderr)
        return 1
    except ProviderError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    validation = validate_code(out["source"], inspection)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(out["source"], encoding="utf-8")
    else:
        print(out["source"])
    usage = out["usage"] or {}
    print("--- validation:", "OK" if validation["ok"] else "NOT OK", file=sys.stderr)
    for line in validation["blockedConstructs"] + validation["problems"]:
        print("  -", line, file=sys.stderr)
    for item in validation["locatorReport"]:
        print(f"  {item['elementId']}: {item['status']}", file=sys.stderr)
    for warning in out["warnings"]:
        print("  warning:", warning, file=sys.stderr)
    if usage:
        print(f"--- model: {usage['provider']} / {usage['model']}, {usage['responseTimeMs']:.1f} ms, "
              f"tokens in/out {usage['inputTokens']}/{usage['outputTokens']}"
              f"{' (estimated)' if usage['tokenCountsEstimated'] else ''}"
              f"{', FALLBACK: ' + usage['fallbackReason'] if usage['fallbackUsed'] else ''}", file=sys.stderr)

    if args.save:
        # No mock guard is needed: the mock provider cannot choose assertions, so generation
        # already failed above and nothing reaches this point with provider "mock".
        if not usage:
            print("Error: no model call was made (the plan already carries its assertions), "
                  "so there is no usage record to save.", file=sys.stderr)
            return 1
        record = {
            "loggedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "call": "codegen", "inspectionFile": args.inspection, "planFile": args.plan,
            "planId": plan.get("planId"), "sourceUrl": inspection["sourceUrl"],
            "goal": f"Generate Playwright POM code for plan {plan.get('planId')}",
            "testCaseIds": [t["id"] for t in out["spec"]["tests"]],
            "skipped": out["spec"]["skipped"], "warnings": out["warnings"],
            "locatorsUsed": out["locatorsUsed"], "codeFile": args.out, "codeChars": len(out["source"]),
            "validation": validation,
            "setup": {"provider": usage["provider"], "model": usage["model"],
                      "temperature": cfg.get("temperature"), "maxOutputTokens": cfg.get("max_output_tokens"),
                      "host": f"{platform.system()} {platform.release()}, Python {platform.python_version()}"},
            **usage,
        }
        try:
            Path(args.save).parent.mkdir(parents=True, exist_ok=True)
            append_log(args.save, record)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        print(f"--- saved the usage record to {args.save}", file=sys.stderr)

    if args.seed:
        from app import storage
        if plan.get("status") != "approved":
            print("Not seeding: the plan file is not marked approved", file=sys.stderr)
            return 1
        inspection_id = storage.save_inspection(inspection)["inspectionId"]
        storage.save_version("testcases", args.seed, {**plan, "inspectionId": inspection_id}, note="seeded for development")
        print(f"--- seeded plan '{args.seed}' with inspection {inspection_id}; "
              f"in the UI generate from plan ID {args.seed}", file=sys.stderr)
    return 0 if validation["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
