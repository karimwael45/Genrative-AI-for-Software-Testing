// Version history shared by the plan, code, and maintenance panels.
async function workflowRequest(url, method = "GET", body) {
  const options = { method };
  if (body !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw new Error("Could not reach the server. Check the connection and try again.");
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {
    const error = new Error(data?.error || "Request failed (HTTP " + response.status + ").");
    error.data = data;
    throw error;
  }
  return data;
}

function mountArtifactHistory(container, { type, artifactId, onRestore, onView, canAct }) {
  const wasOpen = container.firstElementChild?.open;
  const panel = element("details", null, "artifact-history");
  const list = element("ol", null, "history-list");
  const controls = element("fieldset", null, "history-actions plan-fields");
  controls.hidden = true;
  controls.append(element("legend", "Choose versions", "visually-hidden"));
  const from = document.createElement("select");
  const to = document.createElement("select");
  for (const [label, select] of [["Earlier version", from], ["Compare with", to]]) {
    const wrapper = element("label", label);
    select.setAttribute("aria-label", label);
    wrapper.append(select);
    controls.append(wrapper);
  }
  const compare = element("button", "Compare versions", "button secondary");
  const restore = element("button", "Restore earlier version as draft", "button secondary");
  const view = element("button", "View selected version", "button secondary");
  for (const button of [compare, restore, view]) button.type = "button";
  controls.append(compare, restore);
  if (onView) controls.append(view);

  const status = element("p", null, "status");
  status.setAttribute("role", "status");
  const diff = element("pre", null, "history-diff");
  diff.setAttribute("aria-label", "Version differences");
  diff.tabIndex = 0;
  diff.hidden = true;
  panel.append(element("summary", "Version history"), list, controls, status, diff);
  container.replaceChildren(panel);

  const params = new URLSearchParams({ type, artifactId });
  let latest = 0;
  let busy = false;

  function sync() {
    compare.disabled = from.value === to.value;
    restore.disabled = Number(from.value) >= latest;
  }

  async function run(work) {
    if (busy) return;
    busy = true;
    controls.disabled = true;
    status.textContent = "Loading…";
    status.dataset.tone = "";
    try {
      status.textContent = await work() || "";
    } catch (error) {
      status.textContent = error.message;
      status.dataset.tone = "error";
    } finally {
      controls.disabled = false;
      busy = false;
      sync();
    }
  }

  function load() {
    return run(async () => {
      const result = await workflowRequest("/api/versions?" + params);
      const versions = result.versions;
      latest = versions.at(-1)?.version || 0;
      const options = () => versions.map((entry) => new Option("Version " + entry.version, entry.version));
      from.replaceChildren(...options());
      to.replaceChildren(...options());
      from.value = String(versions.at(-2)?.version || latest);
      to.value = String(latest);
      list.replaceChildren(...versions.map((entry) =>
        element("li", "Version " + entry.version + (entry.note ? " · " + entry.note : ""))));
      controls.hidden = !latest || (!onView && versions.length < 2);
      diff.hidden = true;
      if (!latest) return "No versions saved.";
      if (versions.length === 1) return "Save another version to compare changes.";
    });
  }

  panel.addEventListener("toggle", () => {
    if (panel.open) load();
  });
  if (wasOpen) panel.open = true;
  for (const select of [from, to]) {
    select.addEventListener("change", () => {
      diff.hidden = true;
      sync();
    });
  }

  compare.addEventListener("click", () => run(async () => {
    const query = new URLSearchParams(params);
    query.set("a", from.value);
    query.set("b", to.value);
    const result = await workflowRequest("/api/versions/diff?" + query);
    diff.replaceChildren();
    diff.hidden = !result.diff;
    for (const line of result.diff.match(/[^\n]*\n|[^\n]+/g) || []) {
      const span = element("span", line);
      if (line[0] === "+") span.dataset.change = "add";
      if (line[0] === "-") span.dataset.change = "remove";
      diff.append(span);
    }
    return result.diff ? "Showing version differences." : "These versions have identical content.";
  }));
  restore.addEventListener("click", async () => {
    if (canAct && !canAct()) return;
    let restored;
    await run(async () => {
      restored = await workflowRequest("/api/versions/restore", "POST", {
        type, artifactId, version: Number(from.value), baseVersion: latest,
      });
      await onRestore(restored.payload);
      return "Restored as version " + restored.version + ".";
    });
    if (restored && panel.isConnected) await load();
  });
  view.addEventListener("click", () => {
    if (canAct && !canAct()) return;
    run(() => onView(Number(from.value)));
  });
}
