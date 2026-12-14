// Maintenance panel (slice D): rescan, change list, evidence-backed repairs, gate G4.
// Self-contained: it only reads app.js's liveInspectionId when it exists (pre-fill).
// Add ?mock=1 to the page URL to build and demo the screens from web/sample-diff.json.
(() => {
  const $ = (id) => document.getElementById(id);
  const form = $("rescan-form");
  if (!form) return;
  const inspectionField = $("rescan-inspection-id");
  const codeField = $("rescan-code-id");
  const rescanButton = $("rescan-button");
  const statusLine = $("maintenance-status");
  const results = $("maintenance-results");
  const mock = new URLSearchParams(location.search).get("mock") === "1";

  let diff = null;
  let repairs = [];
  let busy = false;
  let historyCodeId = "";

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

  function describe(locator) {
    return locator.strategy + ": " + locator.value + (locator.name ? " (name \"" + locator.name + "\")" : "");
  }

  async function request(url, payload) {
    if (mock) return mockRequest(url, payload);
    const options = payload === undefined ? {} : {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
    };
    let response;
    try {
      response = await fetch(url, options);
    } catch {
      throw new Error("Could not reach the server. Check the connection and try again.");
    }
    const data = await response.json().catch(() => null);
    if (!response.ok) throw new Error((data && data.error) || "Request failed (HTTP " + response.status + ").");
    return data;
  }

  // ---- Mock mode: same responses the API gives, kept in memory. ----
  let mockRepairs = null;
  async function mockRequest(url, payload) {
    if (url === "/api/rescan") {
      const sample = await (await fetch("/web/sample-diff.json")).json();
      mockRepairs = sample.repairs;
      return { newInspectionId: "sample-rescan", diff: sample.diff, repairs: mockRepairs };
    }
    const match = url.match(/^\/api\/repairs\/([^/]+)\/(approve|reject|answer)$/);
    const repair = mockRepairs.find((r) => r.repairId === match[1]);
    if (match[2] === "reject") repair.status = "rejected";
    if (match[2] === "answer") {
      repair.candidates = repair.candidates.filter((c) => c.newElementId === payload.chosenElementId);
      repair.chosenElementId = payload.chosenElementId;
      repair.status = "proposed";
    }
    if (match[2] === "approve") {
      repair.status = "applied";
      repair.locatorAfter = repair.candidates[0].locator;
      repair.appliedCodeVersion = 2;
    }
    return repair;
  }

  // ---- Rendering ----
  function changeList() {
    const box = node("div", null, "change-list");
    const counts = diff.changed.length + " changed, " + diff.added.length + " added, "
      + diff.removed.length + " removed, " + diff.unchangedCount + " unchanged";
    box.append(node("h3", "What changed"), node("p", counts, "hint"));
    const list = node("ul", null, "change-items");
    diff.changed.forEach((item) => {
      const li = node("li");
      li.append(node("strong", item.oldElementId + " (matched by " + item.matchedBy + ")"));
      item.changes.forEach((c) => li.append(node("div", c.field + ": " + c.before + " → " + c.after, "change-row")));
      list.append(li);
    });
    [["Removed", diff.removed], ["Added", diff.added]].forEach(([label, items]) => items.forEach((el) => {
      const li = node("li");
      li.append(node("strong", label + " " + el.id), node("div", el.role + " “" + el.label + "”", "change-row"));
      list.append(li);
    }));
    if (!list.children.length) list.append(node("li", "No differences found."));
    box.append(list);
    return box;
  }

  function candidateBlock(repair, candidate, choosable) {
    const wrap = node("div", null, "candidate");
    const head = node("div", null, "candidate-head");
    if (choosable) {
      const radio = node("input");
      radio.type = "radio";
      radio.name = "choice-" + repair.repairId;
      radio.value = candidate.newElementId;
      radio.id = "choice-" + repair.repairId + "-" + candidate.newElementId;
      const label = node("label", describe(candidate.locator));
      label.htmlFor = radio.id;
      head.append(radio, label);
    } else {
      head.append(node("span", describe(candidate.locator), "locator"));
    }
    head.append(node("span", "score " + candidate.score.toFixed(2), "badge"));
    const evidence = node("ul", null, "repair-evidence");
    candidate.evidence.forEach((line) => evidence.append(node("li", line)));
    wrap.append(head, evidence);
    return wrap;
  }

  function repairCard(repair) {
    const card = node("article", null, "repair-card");
    const head = node("div", null, "repair-head");
    head.append(node("h4", "Element " + repair.oldElementId), node("span", repair.status.replace("_", " "), "badge status-" + repair.status));
    card.append(head, node("p", "Old locator: " + describe(repair.locatorBefore), "locator"));

    const clarify = repair.status === "needs_clarification";
    if (clarify) card.append(node("p", repair.question, "question"));
    if (repair.status === "no_candidate") {
      card.append(node("p", "The element is gone. No repair is proposed; the test needs a manual change.", "hint"));
    }
    repair.candidates.forEach((c) => card.append(candidateBlock(repair, c, clarify)));

    const actions = node("div", null, "repair-actions");
    const status = node("p", null, "status");
    status.setAttribute("role", "status");
    if (clarify) {
      actions.append(button("Use selected answer", "secondary", repair, () => {
        const picked = card.querySelector("input[type=radio]:checked");
        if (!picked) throw new Error("Choose one of the candidates first.");
        return act(repair, "answer", { chosenElementId: picked.value });
      }, status));
    }
    if (repair.status === "proposed") {
      actions.append(button("Approve repair", "primary", repair, () => act(repair, "approve"), status));
    }
    if (["proposed", "needs_clarification"].includes(repair.status)) {
      actions.append(button("Reject", "secondary", repair, () => act(repair, "reject"), status));
    }
    if (repair.status === "applied") {
      card.append(node("p", "Applied: new locator " + describe(repair.locatorAfter) + ". Saved as code version "
        + repair.appliedCodeVersion + ". Assertions were not changed."
        + (repair.appliedCodeStatus === "draft"
          ? " That version is a draft because it does not pass validation yet (for example, another element"
            + " still needs a repair); see its validation report in the code panel."
          : ""), "applied"));
    }
    card.append(actions, status);
    return card;
  }

  function button(label, kind, repair, handler, status) {
    const b = node("button", label, "button " + kind);
    b.type = "button";
    b.setAttribute("aria-label", label + " for " + repair.oldElementId);
    b.addEventListener("click", async () => {
      if (busy) return;
      busy = true;
      b.disabled = true;
      status.dataset.tone = "";
      status.textContent = "Working…";
      try {
        await handler();
      } catch (error) {
        status.textContent = error.message;
        status.dataset.tone = "error";
        b.disabled = false;
      } finally {
        busy = false;
      }
    });
    return b;
  }

  async function act(repair, action, payload) {
    const updated = await request("/api/repairs/" + repair.repairId + "/" + action, payload || {});
    if (updated.status === "applied") {
      document.dispatchEvent(new CustomEvent("code:repaired", { detail: updated.codeId }));
    }
    repairs = repairs.map((r) => (r.repairId === updated.repairId ? updated : r));
    render();
  }

  function render() {
    results.replaceChildren();
    if (!diff) return;
    results.hidden = false;
    results.append(changeList());
    const section = node("div", null, "repairs");
    section.append(node("h3", "Proposed repairs"));
    if (!repairs.length) {
      section.append(node("p", codeField.value.trim()
        ? "No locator in this code needs repairing." : "Enter a code ID to get repair proposals.", "hint"));
    }
    repairs.forEach((r) => section.append(repairCard(r)));
    results.append(section);
    if (!mock && historyCodeId) {
      mountArtifactHistory($("repair-history"), {
        type: "code", artifactId: historyCodeId,
        canAct: () => !busy && document.dispatchEvent(new CustomEvent("code:restore-request", {
          cancelable: true, detail: { codeId: historyCodeId },
        })),
        onRestore: (restored) => {
          document.dispatchEvent(new CustomEvent("code:restored", { detail: restored }));
          setStatus("Code version " + restored.version + " restored as a draft. Rescan to refresh repair proposals.", "success");
        },
      });
    } else {
      $("repair-history").replaceChildren();
    }
  }

  // ---- Rescan (always an explicit tester action) ----
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy) return;
    busy = true;
    rescanButton.disabled = true;
    setStatus("Rescanning the page…");
    try {
      const body = { inspectionId: inspectionField.value.trim() };
      if (codeField.value.trim()) body.codeId = codeField.value.trim();
      const data = await request("/api/rescan", body);
      diff = data.diff;
      repairs = data.repairs;
      historyCodeId = body.codeId || "";
      render();
      setStatus("Rescan complete. The previous snapshot is kept." + (data.note ? " " + data.note : ""), "success");
    } catch (error) {
      setStatus(error.message, "error");
    } finally {
      busy = false;
      rescanButton.disabled = false;
    }
  });

  // Pre-fill the inspection ID from app.js when it is available; never required.
  // Only an empty (or still auto-filled) field is filled, and the ID is selected
  // so typing or pasting replaces it instead of landing inside it.
  let keepSelection = false;
  function prefill(event) {
    if (inspectionField.dataset.manual) return;
    if (typeof liveInspectionId === "undefined" || !liveInspectionId) return;
    if (inspectionField.value && inspectionField.value !== inspectionField.dataset.auto) return;
    inspectionField.value = inspectionField.dataset.auto = liveInspectionId;
    if (event.target === inspectionField) {
      inspectionField.select();
      keepSelection = true;
    }
  }
  // The mouseup that ends the focusing click would clear the selection.
  inspectionField.addEventListener("mouseup", (event) => {
    if (keepSelection) event.preventDefault();
    keepSelection = false;
  });
  ["keydown", "blur"].forEach((type) => inspectionField.addEventListener(type, () => { keepSelection = false; }));
  inspectionField.addEventListener("input", () => { inspectionField.dataset.manual = "1"; });
  $("maintenance-panel").addEventListener("focusin", prefill);
  if (mock) {
    inspectionField.value = "sample";
    codeField.value = "code-sample";
    $("maintenance-mock").hidden = false;
  }
})();
