// Test code panel (slice B: generate, review, edit, revise, approve = gate G2) and the usage panel.
// Self-contained. Page text is only ever written with textContent / .value, never as HTML.
(() => {
  const $ = (id) => document.getElementById(id);
  const form = $("code-form");
  if (!form) return;
  const statusLine = $("code-status-line");
  const results = $("code-results");
  let current = null; // the code version being shown
  let latest = 0; // newest version number of the current code
  let busy = false;

  // Buttons depend on the state: nothing while busy, and history (an old version) is read-only.
  function syncButtons() {
    const readOnly = !current || current.version < latest;
    const dirty = current && $("code-source").value !== current.source;
    form.querySelector("button").disabled = busy;
    $("save-code").disabled = busy || readOnly;
    $("revise-code").disabled = busy || readOnly || dirty;
    $("approve-code").disabled = busy || readOnly || dirty || current.status === "approved";
    document.dispatchEvent(new CustomEvent("code:state", {
      detail: { code: current, latest, dirty: Boolean(dirty), busy },
    }));
  }

  function node(tag, text, className) {
    const el = document.createElement(tag);
    if (text != null) el.textContent = text;
    if (className) el.className = className;
    return el;
  }

  function setStatus(message, tone) {
    statusLine.textContent = message || "";
    if (tone) statusLine.dataset.tone = tone; else delete statusLine.dataset.tone;
  }

  async function api(url, options) {
    let response;
    try {
      response = await fetch(url, options);
    } catch {
      throw new Error("Could not reach the server. Check the connection and try again.");
    }
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      const error = new Error((data && data.error) || "Request failed (HTTP " + response.status + ").");
      error.data = data;
      throw error;
    }
    return data;
  }

  const send = (url, method, body) => api(url, {
    method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });

  async function run(label, work) {
    if (busy) return;
    busy = true;
    syncButtons();
    setStatus(label);
    try {
      await work();
    } catch (error) {
      setStatus(error.message, "error");
      if (error.data && error.data.warnings) showWarnings(error.data.warnings);
    } finally {
      busy = false;
      syncButtons();
    }
  }

  function list(items, className) {
    const ul = node("ul", null, "check-list");
    items.forEach((text) => ul.append(node("li", text, className)));
    return ul;
  }

  function showWarnings(warnings) {
    const box = $("code-warnings");
    box.replaceChildren();
    box.hidden = !warnings.length;
    if (!warnings.length) return;
    box.append(node("h4", "Warnings"), list(warnings, "check-warn"));
  }

  function renderValidation(validation) {
    const box = $("code-validation");
    box.replaceChildren(node("h4", "Validation (nothing has been executed)"));
    const lines = [];
    lines.push(validation.syntaxOk ? ["Syntax OK", "check-ok"]
      : ["Syntax error: " + (validation.syntaxError || "unknown"), "check-bad"]);
    (validation.blockedConstructs || []).forEach((t) => lines.push(["Blocked: " + t, "check-bad"]));
    (validation.problems || []).forEach((t) => lines.push(["Problem: " + t, "check-bad"]));
    (validation.locatorReport || []).forEach((r) => lines.push([
      r.elementId + ": " + r.status + " (" + r.message + ")", r.status === "ok" ? "check-ok" : "check-bad"]));
    lines.push([validation.ok ? "Ready for approval" : "Not ready for approval", validation.ok ? "check-ok" : "check-bad"]);
    const ul = node("ul", null, "check-list");
    lines.forEach(([text, cls]) => ul.append(node("li", text, cls)));
    box.append(ul);
  }

  function renderChanges(changes) {
    const box = $("code-changes");
    box.replaceChildren();
    box.hidden = !changes || !changes.length;
    if (box.hidden) return;
    box.append(node("h4", "Assertion changes in this revision"));
    const ul = node("ul", null, "check-list");
    changes.forEach((c) => {
      const li = node("li", null, c.weakened ? "check-bad" : null);
      li.append(node("strong", c.testId + (c.weakened ? " (assertions removed or reduced)" : "") + ": "));
      li.append(document.createTextNode(
        (c.added.length ? "added " + c.added.join(", ") + ". " : "") +
        (c.removed.length ? "removed " + c.removed.join(", ") + "." : "")));
      ul.append(li);
    });
    box.append(ul);
  }

  function renderUsage(usage) {
    const line = $("code-usage");
    line.hidden = !usage;
    if (!usage) return;
    line.textContent = "Model: " + usage.provider + " / " + usage.model + ". Response time " +
      Number(usage.responseTimeMs).toFixed(1) + " ms (model only). Tokens in/out " +
      (usage.inputTokens ?? "?") + " / " + (usage.outputTokens ?? "?") +
      (usage.tokenCountsEstimated ? " (estimated)" : "") +
      (usage.fallbackUsed ? ". Fallback provider used: " + usage.fallbackReason : "") + ".";
  }

  function show(code, extras) {
    latest = current && current.codeId === code.codeId ? Math.max(latest, code.version) : code.version;
    current = code;
    results.hidden = false;
    $("code-title").textContent = code.codeId + " · version " + code.version;
    const badge = $("code-badge");
    badge.textContent = code.status;
    badge.dataset.status = code.status;
    $("code-created-by").textContent = "Made by: " + (code.createdBy || "unknown") +
      (code.approvedAt ? " · approved " + code.approvedAt : "");
    $("code-source").value = code.source;
    renderValidation(code.validation || {});
    showWarnings(code.warnings || []);
    renderChanges(extras && extras.assertionChanges);
    renderUsage(extras && extras.usage);
    mountArtifactHistory($("code-history"), {
      type: "code", artifactId: code.codeId, canAct: () => !busy && canReplaceCode(),
      onView: async (version) => {
        show(await api("/api/code/" + encodeURIComponent(code.codeId) + "?version=" + version));
        setStatus(version < latest ? "Showing historical version " + version + "." : "Showing the latest version.");
      },
      onRestore: (restored) => {
        show(restored);
        setStatus("Version " + restored.version + " restored as a draft.", "success");
      },
    });
    $("usage-inspection-id").value = code.inspectionId || "";
    syncButtons();
    refreshUsage();
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const planId = $("code-plan-id").value.trim();
    run("Generating code from the approved plan...", async () => {
      const code = await send("/api/code", "POST", { planId });
      show(code, { usage: code.usage });
      setStatus(code.validation.ok ? "Code generated. Review it, then approve." :
        "Code generated, but it does not pass validation yet.", code.validation.ok ? "success" : "error");
    });
  });

  function canReplaceCode() {
    return !current || $("code-source").value === current.source || window.confirm("Discard your unsaved code edits?");
  }
  $("code-source").addEventListener("input", syncButtons);

  document.addEventListener("code:run-feedback", (event) => {
    const detail = event.detail;
    if (busy || !canReplaceCode()) return;
    if ($("revise-failure").value && !window.confirm("Replace the current failure details with this run?")) return;
    run("Loading the code version for revision…", async () => {
      const code = await api("/api/code/" + encodeURIComponent(detail.codeId));
      if (code.version !== detail.version) throw new Error("This run belongs to an older code version. Review the latest code before revising.");
      show(code);
      $("revise-failure").value = detail.failure;
      $("revise-feedback").value = detail.feedback || "";
      document.dispatchEvent(new Event("code:show-revision"));
      $("revise-feedback").focus();
      $("revise-feedback").scrollIntoView({ block: "center" });
      setStatus("Failure details copied. Add your feedback, then request a revision.", "success");
    });
  });

  document.addEventListener("code:restore-request", (event) => {
    if (current?.codeId === event.detail.codeId && (busy || !canReplaceCode())) event.preventDefault();
  });
  document.addEventListener("code:repaired", e => {
    if (current?.codeId !== e.detail || busy || !canReplaceCode()) return;
    run("Loading repaired version…", async () => {
      show(await api("/api/code/" + encodeURIComponent(e.detail)));
      setStatus("Repaired version loaded. Review it before running.", "success");
    });
  });
  document.addEventListener("code:restored", (event) => {
    if (current?.codeId !== event.detail.codeId) return;
    show(event.detail);
    setStatus("Version " + event.detail.version + " restored as a draft in Maintenance.", "success");
  });

  $("save-code").addEventListener("click", () => {
    if (!current) return;
    run("Saving your edit as a new version...", async () => {
      const code = await send("/api/code/" + encodeURIComponent(current.codeId), "PUT",
        { source: $("code-source").value });
      show(code);
      setStatus(code.validation.ok ? "Saved as a new draft version." : "Saved, but validation found problems.",
        code.validation.ok ? "success" : "error");
    });
  });

  $("approve-code").addEventListener("click", () => {
    if (!current) return;
    run("Approving...", async () => {
      const code = await api("/api/code/" + encodeURIComponent(current.codeId) + "/approve?version=" + current.version,
        { method: "POST" });
      show(code);
      setStatus("Approved (gate G2). Execution still needs its own approval.", "success");
    });
  });

  $("revise-code").addEventListener("click", () => {
    if (!current) return;
    const feedback = $("revise-feedback").value.trim();
    if (!feedback) { setStatus("Write your feedback first.", "error"); return; }
    run("Asking the model for a revision...", async () => {
      const body = { feedback };
      const failure = $("revise-failure").value.trim();
      if (failure) body.runResult = failure;
      const out = await send("/api/code/" + encodeURIComponent(current.codeId) + "/revise", "POST", body);
      show(out, out);
      const unclear = Object.entries(out.unclear || {}).map(([id, q]) => id + ": " + q);
      if (unclear.length) showWarnings([...(out.warnings || []), ...unclear.map((q) => "Question for you, " + q)]);
      setStatus(out.saved ? "Revision saved as a new draft. Review the assertion changes, then approve."
        : "No change was made. See the warnings and questions.", out.saved ? "success" : "error");
    });
  });

  // ---- Usage panel ----
  const usageForm = $("usage-form");
  const usageBody = $("usage-body");

  function cell(text, numeric) {
    return node("td", text, numeric ? "num" : null);
  }

  function ms(value) {
    return value == null ? "n/a" : Number(value).toFixed(1) + " ms";
  }

  function tile(label, value) {
    const el = node("div", null, "usage-tile");
    el.append(node("div", label, "tile-label"), node("div", value, "tile-value"));
    return el;
  }

  async function refreshUsage() {
    const id = $("usage-inspection-id").value.trim();
    try {
      const data = await api("/api/usage" + (id ? "?inspectionId=" + encodeURIComponent(id) : ""));
      usageBody.replaceChildren();
      const tiles = node("div", null, "usage-tiles");
      tiles.append(
        tile("Average model time (fresh calls)", ms(data.averageResponseTimeMs)),
        tile("Fresh calls / reused", data.fresh + " / " + data.cachedCalls),
        tile("Tokens in / out", data.inputTokens + " / " + data.outputTokens +
          (data.estimatedTokenCalls ? " (some estimated)" : "")),
        tile("Session average", data.session ? ms(data.session.averageResponseTimeMs) : "n/a"));
      if (data.browserTimeMs) tiles.append(tile("Browser time (inspection)", ms(data.browserTimeMs.inspection)));
      usageBody.append(tiles);

      const groups = node("table", null, "usage-table");
      const head = node("tr");
      ["Group", "Calls", "Fresh", "Average"].forEach((t, i) => head.append(node("th", t, i ? "num" : null)));
      groups.append(head);
      Object.entries(data.byKind).forEach(([kind, g]) => groups.append(row(["Kind: " + kind, g])));
      data.byPage.forEach((g) => groups.append(row(["Page: " + g.sourceUrl, g])));
      usageBody.append(node("h4", "Averages (model response time only)"), groups);

      const calls = node("table", null, "usage-table");
      const callHead = node("tr");
      ["#", "Kind", "Provider / model", "In", "Out", "Model time", "Reused"].forEach((t, i) =>
        callHead.append(node("th", t, i > 2 ? "num" : null)));
      calls.append(callHead);
      data.calls.forEach((c) => {
        const tr = node("tr");
        tr.append(cell(c.logId), cell(c.kind || "inspect_assist"), cell((c.provider || "?") + " / " + (c.model || "?")),
          cell(c.inputTokens ?? "?", true), cell(c.outputTokens ?? "?", true),
          cell(ms(c.responseTimeMs), true), cell(c.cached ? "yes" : "no", true));
        calls.append(tr);
      });
      usageBody.append(node("h4", "Every model call"), calls);
      $("usage-status").textContent = "";
    } catch (error) {
      $("usage-status").textContent = error.message;
      $("usage-status").dataset.tone = "error";
    }
  }

  function row([label, g]) {
    const tr = node("tr");
    tr.append(cell(label), cell(g.calls, true), cell(g.fresh, true), cell(ms(g.averageResponseTimeMs), true));
    return tr;
  }

  usageForm.addEventListener("submit", (event) => { event.preventDefault(); refreshUsage(); });
  document.addEventListener("model:usage", refreshUsage);
  refreshUsage();
})();
