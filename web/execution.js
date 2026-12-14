// Execution UI only. The server owns G3 enforcement and all actual browser runs.
(() => {
  const $ = (id) => document.getElementById(id);
  if (!$("execution-load")) return;
  const active = (run) => ["queued", "running"].includes(run.status);
  const idPattern = /^[A-Za-z0-9_-]{1,64}$/;
  let code = null, editor = null, runs = [], selected = null;
  let available = false, busy = false, uncertain = false, epoch = 0, timer = null;
  let editorKey = "";

  function node(tag, text, cls) {
    const el = document.createElement(tag);
    if (text != null) el.textContent = String(text);
    if (cls) el.className = cls;
    return el;
  }
  function status(text, tone) {
    $("execution-status").textContent = text;
    $("execution-status").dataset.tone = tone || "";
  }
  function editable() {
    return !editor || editor.code?.codeId !== code?.codeId ||
      (!editor.dirty && !editor.busy && editor.code.version === code.version && editor.latest === code.version);
  }
  function sync() {
    const ready = available && !busy && !uncertain && code?.status === "approved" &&
      code.validation?.ok && editable() && !runs.some(active);
    $("execution-consent").disabled = !ready;
    if (!ready) $("execution-consent").checked = false;
    $("execution-run").disabled = !ready || !$("execution-consent").checked;
    $("execution-run").textContent = selected ? "Approve and rerun" : "Approve and run";
    $("execution-refresh").disabled = busy;
    $("execution-code-id").disabled = busy;
    $("execution-code").textContent = code
      ? `${code.codeId} · version ${code.version} · ${code.status}${editable() ? "" : " · save/review the code editor first"}`
      : "Generate or load code to prepare a run.";
    $("execution-history").disabled = busy;
    $("execution-note").disabled = $("execution-save").disabled = busy || !selected || active(selected);
    $("execution-feedback").disabled = !selected || active(selected) || busy ||
      selected.codeVersion !== code?.version || !editable() || !failureText(selected);
  }
  async function api(url, options) {
    const response = await fetch(url, options);
    const body = await response.json().catch(() => null);
    if (!response.ok) {
      const error = new Error(body?.error || `Request failed (HTTP ${response.status}).`);
      error.status = response.status;
      throw error;
    }
    return body;
  }
  function validateRun(run) {
    if (!run || !idPattern.test(run.runId) || run.codeId !== code?.codeId ||
        !Number.isInteger(run.codeVersion) || run.codeVersion < 1 ||
        !["queued", "running", "passed", "failed", "error", "cancelled"].includes(run.status) ||
        !Array.isArray(run.tests) || !Array.isArray(run.artifacts) ||
        !run.tests.every(t => t && typeof t.testId === "string" && typeof t.title === "string" &&
          ["passed", "failed", "skipped", "error"].includes(t.status)) ||
        !run.artifacts.every(a => a && idPattern.test(a.artifactId) && typeof a.name === "string")) {
      throw new Error("The execution service returned an invalid run response.");
    }
    return run;
  }
  function failureText(run) {
    return [run.error, ...run.tests.filter(t => ["failed", "error"].includes(t.status))
      .map(t => `${t.testId}: ${t.title}\n${t.error || t.status}`)].filter(Boolean).join("\n\n");
  }
  function render() {
    $("execution-results").hidden = !runs.length;
    const history = $("execution-history");
    history.replaceChildren();
    runs.forEach(r => {
      const option = node("option", `${r.runId} · v${r.codeVersion} · ${r.status}`);
      option.value = r.runId;
      history.append(option);
    });
    if (!selected || !runs.some(r => r.runId === selected.runId)) selected = runs[0] || null;
    if (!selected) { sync(); return; }
    history.value = selected.runId;
    const counts = ["passed", "failed", "skipped", "error"].map(s =>
      `${selected.tests.filter(t => t.status === s).length} ${s}`).join(" · ");
    $("execution-summary").replaceChildren(
      node("h3", `Version ${selected.codeVersion}: ${selected.status}`),
      node("p", `${counts}. Browser execution time: ${selected.durationMs == null ? "not reported" : Number(selected.durationMs).toFixed(1) + " ms"}.`),
      node("p", selected.startedAt ? `Started ${selected.startedAt}${selected.finishedAt ? " · Finished " + selected.finishedAt : ""}` : selected.status === "queued" ? "Not started yet." : "Start time not reported.", "hint"));
    if (selected.codeVersion !== code.version) $("execution-summary").append(node("p", "Historical result: this is not evidence for the currently selected code version.", "hint"));
    if (selected.error) $("execution-summary").append(node("pre", selected.error, "execution-error"));
    const table = node("table");
    const header = table.createTHead().insertRow();
    for (const label of ["Test", "Outcome", "Time"]) header.append(node("th", label));
    const body = table.createTBody();
    selected.tests.forEach(test => {
      const row = body.insertRow();
      const title = row.insertCell();
      title.append(node("strong", test.testId), node("div", test.title));
      if (test.error) {
        const details = node("details");
        details.open = true;
        details.append(node("summary", "Details"), node("pre", test.error, "execution-error"));
        title.append(details);
      }
      row.insertCell().textContent = test.status;
      row.insertCell().textContent = test.durationMs == null ? "—" : Number(test.durationMs).toFixed(1) + " ms";
    });
    $("execution-tests").replaceChildren(table);
    $("execution-note").value = selected.feedback || "";
    const artifacts = $("execution-artifacts");
    artifacts.replaceChildren(node("h4", "Evidence"));
    if (!selected.artifacts.length) artifacts.append(node("p", "No evidence files reported.", "hint"));
    selected.artifacts.forEach(a => {
      if (!idPattern.test(a.artifactId)) return;
      const link = node("a", a.name, "plan-link");
      link.href = `/api/runs/${encodeURIComponent(selected.runId)}/artifacts/${encodeURIComponent(a.artifactId)}`;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      const image = node("img");
      image.alt = a.name;
      image.loading = "lazy";
      image.src = link.href;
      link.append(image);
      artifacts.append(link);
    });
    sync();
  }
  function schedule(token) {
    clearTimeout(timer);
    if (token === epoch && runs.some(active)) timer = setTimeout(() => poll(token), 1500);
  }
  async function poll(token) {
    try {
      const updates = await Promise.all(runs.filter(active).map(r => api(`/api/runs/${encodeURIComponent(r.runId)}`)));
      if (token !== epoch) return;
      updates.forEach(value => {
        const r = validateRun(value);
        runs = runs.map(old => old.runId === r.runId ? r : old);
        if (selected?.runId === r.runId) selected = r;
      });
      render();
      status(runs.some(active) ? "Execution in progress…" : "Execution finished. Review the results.");
      schedule(token);
    } catch (error) {
      if (token !== epoch) return;
      uncertain = true;
      status(`Status updates stopped: ${error.message} Refresh runs to reconnect; the run may still be active.`, "error");
      sync();
    }
  }
  async function load(id, supplied = null) {
    const token = ++epoch;
    clearTimeout(timer);
    available = false; busy = true; uncertain = false;
    code = supplied; runs = []; selected = null;
    $("execution-consent").checked = false;
    $("execution-code-id").value = id;
    render(); sync(); status("Checking code and execution availability…");
    try {
      const latest = await api(`/api/code/${encodeURIComponent(id)}`);
      if (token !== epoch) return;
      if (!latest || latest.codeId !== id || !Number.isInteger(latest.version) || latest.version < 1 ||
          !["draft", "approved"].includes(latest.status)) throw new Error("The server returned invalid code metadata.");
      code = latest;
      const data = await api(`/api/runs?codeId=${encodeURIComponent(id)}`);
      if (token !== epoch) return;
      if (!Array.isArray(data?.runs)) throw new Error("The execution service returned invalid history.");
      runs = data.runs.map(validateRun);
      available = true;
      status(code.status !== "approved" ? "Approve this code version in Test code (G2) before running."
        : !code.validation?.ok ? "This version has validation errors. Review the code before running."
        : runs.some(active) ? "An execution is already in progress."
        : "Review the code version, then approve one execution.");
      render(); schedule(token);
    } catch (error) {
      if (token !== epoch) return;
      available = false;
      status([404, 501].includes(error.status) && code
        ? "Execution unavailable: this server does not provide the run service yet. No tests have been started here."
        : error.message, "error");
    } finally {
      if (token === epoch) { busy = false; sync(); }
    }
  }
  $("execution-load").addEventListener("submit", e => {
    e.preventDefault();
    if (!busy) load($("execution-code-id").value.trim());
  });
  $("execution-code-id").addEventListener("input", () => {
    available = false;
    status("Load the entered code ID before approving a run.");
    sync();
  });
  $("execution-consent").addEventListener("change", sync);
  const dialog = $("execution-dialog");
  $("execution-run").addEventListener("click", () => {
    $("execution-target").textContent = code.codeId + " · version " + code.version;
    $("execution-source").textContent = code.source;
    dialog.returnValue = "cancel";
    dialog.showModal();
  });
  dialog.addEventListener("close", async () => {
    if (dialog.returnValue !== "run") {
      $("execution-consent").checked = false;
      sync();
      return;
    }
    if ($("execution-run").disabled) return;
    const token = epoch;
    const request = { codeId: code.codeId, codeVersion: code.version, approved: true };
    busy = true; $("execution-consent").checked = false; sync();
    status("Submitting your approval for one execution…");
    try {
      const url = selected ? `/api/runs/${selected.runId}/rerun` : "/api/runs";
      const value = await api(url, { method: "POST", headers: {
        "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID(),
      }, body: JSON.stringify(request) });
      if (token !== epoch) return;
      const run = validateRun(value);
      if (run.codeVersion !== request.codeVersion) throw new Error("The service returned a different code version.");
      runs = [run, ...runs.filter(r => r.runId !== run.runId)]; selected = run;
      render(); status(active(run) ? "Execution in progress…" : "Execution finished. Review the results.");
      schedule(token);
    } catch (error) {
      if (token !== epoch) return;
      uncertain = true;
      status(error.status === 409 ? "Run refused: the code or approval changed. Reload and review the latest version."
        : `Could not confirm execution: ${error.message} Refresh run history before trying again.`, "error");
    } finally {
      if (token === epoch) { busy = false; sync(); }
    }
  });
  $("execution-history").addEventListener("change", e => {
    selected = runs.find(r => r.runId === e.target.value); render();
  });
  async function saveFeedback() {
    const feedback = $("execution-note").value.trim();
    if (!feedback) { status("Enter feedback first.", "error"); return false; }
    const token = epoch;
    busy = true; sync();
    try {
      const result = await api(`/api/runs/${selected.runId}/feedback`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ feedback }),
      });
      if (epoch !== token) return false;
      selected.feedback = validateRun(result).feedback;
      status("Feedback saved.");
      return true;
    } catch (error) {
      if (epoch === token) status(error.message, "error");
      return false;
    } finally {
      if (epoch === token) { busy = false; sync(); }
    }
  }
  $("execution-save").addEventListener("click", saveFeedback);
  $("execution-feedback").addEventListener("click", async () => {
    if ($("execution-note").value.trim() && !await saveFeedback()) return;
    if ($("execution-feedback").disabled) return;
    document.dispatchEvent(new CustomEvent("code:run-feedback", { detail: {
      codeId: selected.codeId, version: selected.codeVersion, feedback: selected.feedback,
      failure: `Run ${selected.runId} · version ${selected.codeVersion}\n${failureText(selected)}`.slice(0, 4000),
    }}));
  });
  document.addEventListener("code:repaired", e => {
    if (editor?.code?.codeId !== e.detail) load(e.detail);
  });
  document.addEventListener("code:state", e => {
    editor = e.detail;
    const next = editor.code;
    const key = next ? `${next.codeId}:${next.version}:${next.status}:${editor.latest}` : "";
    const changed = key !== editorKey;
    editorKey = key;
    if (next && changed) {
      load(next.codeId, next);
    } else sync();
  });
  window.addEventListener("pagehide", () => { ++epoch; clearTimeout(timer); });
})();
