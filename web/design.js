// Slice A. The tester works on a saved snapshot, reviews all changes, and approves a version.
(() => {
  const $ = (id) => document.getElementById(id);
  const createForm = $("plan-create");
  const loadForm = $("plan-load");
  const caseList = $("plan-cases");
  const questionBox = $("plan-questions");
  const requirements = $("plan-requirements-edit");
  const actions = { fill: "Fill", select: "Select", click: "Click", check: "Check", navigate: "Navigate" };
  let current = null;
  let draft = null;
  let snapshot = null;
  let observed = [];
  let busy = false;
  let dirty = false;
  let fieldNumber = 0;
  const path = () => "/api/plans/" + encodeURIComponent(current.planId);

  function action(label, handler) {
    const button = element("button", label, "button secondary");
    button.type = "button";
    button.addEventListener("click", handler);
    return button;
  }

  function field(label, control) {
    const wrapper = element("div");
    const caption = element("label", label, "field-label");
    control.id = "plan-field-" + ++fieldNumber;
    caption.htmlFor = control.id;
    wrapper.append(caption, control);
    return wrapper;
  }

  function text(label, value, setter, limit, multiline = false) {
    const input = document.createElement(multiline ? "textarea" : "input");
    if (multiline) input.rows = 2;
    else input.type = "text";
    input.maxLength = limit;
    input.value = value ?? "";
    input.addEventListener("input", () => {
      setter(input.value);
      changed();
    });
    return field(label, input);
  }

  function choices(options, selected, setter) {
    const select = document.createElement("select");
    select.replaceChildren(...options.map(([value, label]) => new Option(label, value)));
    select.value = selected;
    select.addEventListener("change", () => {
      setter(select.value);
      changed();
    });
    return select;
  }

  function flag(label, checked, setter) {
    const wrapper = element("label", null, "plan-flag");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = checked;
    input.addEventListener("change", () => setter(input.checked));
    wrapper.append(input, label);
    return wrapper;
  }

  function status(message, tone) {
    showStatus("plan-status", message, tone);
  }

  function sync() {
    const count = selectedIds().length;
    $("plan-generate").disabled = busy || !liveInspectionId || !count;
    $("plan-selection").textContent = liveInspectionId
      ? (count ? count + " selected for the next draft." : "Select the elements you want to use.")
      : "Inspect a page and select the elements you want to use.";
    for (const form of [createForm, loadForm]) form.querySelector("fieldset").disabled = busy;
    $("plan-editor").disabled = busy;
    $("plan-add-case").disabled = !draft || draft.testCases.length >= 12;
    $("plan-save").disabled = !dirty;
    const ready = draft?.testCases.length && !draft.openQuestions.length && draft.testCases.every((testCase) =>
      testCase.expectedResult.trim() && !testCase.needsClarification && testCase.steps.every((s) => !s.needsClarification));
    $("plan-approve").disabled = !ready || dirty || current?.status === "approved";
    $("plan-to-code").hidden = dirty || current?.status !== "approved";
    const clarify = $("plan-clarify");
    if (clarify) clarify.disabled = dirty;
  }

  function changed() {
    dirty = true;
    sync();
  }

  function canDiscard() {
    return !busy && (!dirty || window.confirm("Discard your unsaved plan edits?"));
  }

  function showUsage(usage) {
    const line = $("plan-usage");
    line.hidden = !usage;
    if (!usage) return;
    const source = usage.provider === "mock" ? "Offline mock · manual draft" : usage.provider + " / " + usage.model;
    line.textContent = source + " · " + formatTime(usage.responseTimeMs) + " model time · " +
      formatTokens(usage.inputTokens) + " in / " + formatTokens(usage.outputTokens) + " out" +
      (usage.tokenCountsEstimated ? " (estimated)" : "") + (usage.fallbackUsed ? " · fallback used" : "");
    document.dispatchEvent(new Event("model:usage"));
  }

  async function run(label, work) {
    if (busy) return;
    busy = true;
    sync();
    status(label);
    try {
      await work();
    } catch (error) {
      if (error.data?.usage) showUsage(error.data.usage);
      status(error.message, "error");
    } finally {
      busy = false;
      sync();
    }
  }

  function defaultStep() {
    return { action: "click", elementId: observed[0]?.id || "", value: null, expectedResult: "", needsClarification: false };
  }

  function renderStep(testCase, step, index) {
    const row = element("fieldset", null, "plan-step");
    row.append(element("legend", "Step " + (index + 1)));
    const grid = element("div", null, "plan-step-grid");
    const needsValue = () => ["fill", "select", "navigate"].includes(step.action);
    const clearAssertions = () => { testCase.assertions = []; };
    const value = text("Input or destination", step.value, (next) => {
      clearAssertions();
      step.value = next;
    }, 2000);
    value.hidden = !needsValue();
    grid.append(field("Action", choices(Object.entries(actions), step.action, (next) => {
      clearAssertions();
      step.action = next;
      value.hidden = !needsValue();
      step.value = needsValue() ? value.querySelector("input").value : null;
    })), field("Observed element", choices(observed.map((item) =>
      [item.id, item.id + " · " + (item.label || item.role)]), step.elementId, (id) => {
      clearAssertions();
      step.elementId = id;
    })), value, text("Expected step result (optional)", step.expectedResult, (next) => {
      clearAssertions();
      step.expectedResult = next;
    }, 300));
    row.append(grid, flag("This step needs clarification", step.needsClarification, (checked) => {
      step.needsClarification = checked;
      changed();
    }));
    const remove = action("Remove step " + (index + 1), () => {
      clearAssertions();
      testCase.steps.splice(index, 1);
      renderCases();
      changed();
    });
    remove.disabled = testCase.steps.length <= 1;
    row.append(remove);
    return row;
  }

  function renderCases() {
    caseList.replaceChildren();
    if (!draft.testCases.length) caseList.append(element("p", "No test cases yet.", "hint"));
    draft.testCases.forEach((testCase, index) => {
      const card = element("article", null, "plan-card");
      card.append(element("h4", testCase.id), text("Case title", testCase.title, (value) => {
        testCase.title = value;
      }, 800), text("Preconditions (one per line)", testCase.preconditions.join("\n"), (value) => {
        testCase.preconditions = value.split("\n").map((line) => line.trim()).filter(Boolean);
      }, 9600, true), ...testCase.steps.map((step, i) => renderStep(testCase, step, i)));
      const addStep = action("Add step", () => {
        testCase.steps.push(defaultStep());
        testCase.assertions = [];
        renderCases();
        changed();
      });
      addStep.disabled = testCase.steps.length >= 20 || !observed.length;
      card.append(addStep, text("Expected result", testCase.expectedResult, (value) => {
        testCase.expectedResult = value;
        testCase.assertions = [];
      }, 300, true), flag("This case needs clarification", testCase.needsClarification, (checked) => {
        testCase.needsClarification = checked;
        changed();
      }));
      if (testCase.requirementSource) {
        card.append(element("p", "Requirement source · " + testCase.requirementSource, "hint"));
      }
      if (testCase.assertions?.length) {
        const entry = element("details");
        entry.append(element("summary", "Structured assertions"),
          element("pre", JSON.stringify(testCase.assertions, null, 2), "history-diff"));
        card.append(entry);
      }
      card.append(action("Remove case " + testCase.id, () => {
        draft.testCases.splice(index, 1);
        renderCases();
        changed();
      }));
      caseList.append(card);
    });
  }

  function renderQuestions() {
    questionBox.replaceChildren();
    questionBox.hidden = !draft.openQuestions.length && !Object.keys(current.answers).length;
    if (questionBox.hidden) return;
    questionBox.className = "plan-questions";
    if (Object.keys(current.answers).length) {
      const log = element("dl");
      for (const [question, answer] of Object.entries(current.answers)) {
        log.append(element("dt", question), element("dd", answer));
      }
      const entry = element("details");
      entry.append(element("summary", "Recorded answers"), log);
      questionBox.append(entry);
    }
    if (!draft.openQuestions.length) return;
    questionBox.append(element("h4", "Questions to resolve"));
    const fields = draft.openQuestions.map((question) => {
      const answer = document.createElement("textarea");
      answer.rows = 2;
      answer.maxLength = 800;
      questionBox.append(field(question, answer));
      return [question, answer];
    });
    const clarify = action("Update draft with answers", () => {
      const answers = Object.fromEntries(fields.map(([question, input]) => [question, input.value.trim()])
        .filter(([, answer]) => answer));
      if (!Object.keys(answers).length) {
        status("Answer at least one question.", "error");
        return;
      }
      run("Updating the draft with your answers…", async () => {
        const plan = await workflowRequest(path() + "/clarify", "POST", { baseVersion: current.version, answers });
        await showPlan(plan);
        status("Draft updated. Review the cases and any remaining questions.", "success");
      });
    });
    clarify.id = "plan-clarify";
    const resolve = flag("Resolve these questions with my edits", false, changed);
    resolve.querySelector("input").id = "plan-resolve";
    questionBox.append(clarify, resolve);
  }

  async function showPlan(plan) {
    if (snapshot?.inspectionId !== plan.inspectionId) {
      snapshot = await workflowRequest("/api/inspections/" + encodeURIComponent(plan.inspectionId));
    }
    observed = snapshot.elements.filter((item) => plan.elementIds.includes(item.id));
    current = plan;
    draft = structuredClone(plan);
    dirty = false;
    $("plan-results").hidden = false;
    $("plan-load-id").value = plan.planId;
    $("plan-version-title").textContent = "Version " + plan.version;
    $("plan-badge").textContent = plan.status === "approved" ? "Approved" : "Draft";
    $("plan-badge").dataset.status = plan.status;
    $("plan-identity").textContent = "Plan ID · " + plan.planId;
    requirements.value = plan.requirements;
    const codeInput = $("code-plan-id");
    if (plan.status === "approved") codeInput.value = plan.planId;
    else if (codeInput.value === plan.planId) codeInput.value = "";
    showUsage(plan.usage);
    renderCases();
    renderQuestions();
    mountArtifactHistory($("plan-history"), {
      type: "testcases", artifactId: plan.planId, canAct: canDiscard,
      onRestore: async (restored) => {
        await showPlan(restored);
        status("Version " + restored.version + " restored as a draft. Review it before approving.", "success");
      },
    });
    sync();
  }

  createForm.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!canDiscard() || $("plan-generate").disabled) return;
    const body = { requirements: $("plan-requirements").value.trim(), inspectionId: liveInspectionId, elementIds: selectedIds() };
    if (!body.requirements) {
      status("Enter the testing requirements.", "error");
      return;
    }
    run("Drafting test cases…", async () => {
      const plan = await workflowRequest("/api/plans", "POST", body);
      await showPlan(plan);
      status(plan.usage.provider === "mock" ? "Offline draft opened. Add cases manually or configure a real model."
        : "Draft saved. Review the cases and confirm their expected results.", "success");
    });
  });
  loadForm.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!canDiscard()) return;
    const id = $("plan-load-id").value.trim();
    run("Opening saved plan…", async () => {
      await showPlan(await workflowRequest("/api/plans/" + encodeURIComponent(id)));
      status("Plan opened.", "success");
    });
  });
  requirements.addEventListener("input", changed);
  $("plan-add-case").addEventListener("click", () => {
    const existing = new Set(draft.testCases.map((item) => item.id));
    let n = 1;
    while (existing.has("TC-" + n)) n += 1;
    draft.testCases.push({ id: "TC-" + n, title: "", preconditions: [], steps: [defaultStep()],
      expectedResult: "", needsClarification: false, requirementSource: "", assertions: [] });
    renderCases();
    changed();
  });
  $("plan-save").addEventListener("click", () => run("Saving a new draft…", async () => {
    const body = { baseVersion: current.version, requirements: requirements.value.trim(), testCases: draft.testCases,
      openQuestions: $("plan-resolve")?.checked ? [] : draft.openQuestions };
    if (body.testCases.some((item) => !item.title.trim())) throw new Error("Give each test case a title.");
    if (!body.requirements) throw new Error("Enter the plan requirements.");
    await showPlan(await workflowRequest(path(), "PUT", body));
    status("Saved as draft version " + current.version + ".", "success");
  }));
  $("plan-approve").addEventListener("click", () => run("Approving the reviewed plan…", async () => {
    await showPlan(await workflowRequest(path() + "/approve", "POST", { baseVersion: current.version }));
    status("Plan approved. You can now generate test code.", "success");
  }));
  document.addEventListener("inspection:selection", sync);
  sync();
})();
