(() => {
  const nav = document.querySelector(".workspace-nav");
  const track = nav.querySelector(".workspace-nav-track");
  const tabs = [...track.querySelectorAll("a")];
  const panels = [...document.querySelectorAll("[data-workspace-panel]")];
  const scrollPositions = new Map();
  let activePanel;
  history.scrollRestoration = "manual";

  function positionPill() {
    const active = track.querySelector('[aria-current="page"]');
    track.style.setProperty("--pill-left", active.offsetLeft + "px");
    track.style.setProperty("--pill-width", active.offsetWidth + "px");
    track.dataset.pill = "";
    const left = active.offsetLeft - 6;
    const right = active.offsetLeft + active.offsetWidth + 6;
    if (left < nav.scrollLeft || right > nav.scrollLeft + nav.clientWidth) {
      nav.scrollLeft = left - (nav.clientWidth - active.offsetWidth) / 2;
    }
  }

  function showPanel(id) {
    if (activePanel && activePanel !== id) scrollPositions.set(activePanel, window.scrollY);
    panels.forEach(panel => { panel.hidden = panel.id !== id; });
    tabs.forEach(tab => {
      if (tab.hash === "#" + id) tab.setAttribute("aria-current", "page");
      else tab.removeAttribute("aria-current");
    });
    positionPill();
    activePanel = id;
  }

  function openPanel(id) {
    if (location.hash !== "#" + id) history.pushState(null, "", "#" + id);
    showPanel(id);
    window.scrollTo(0, scrollPositions.get(id) ?? 0);
  }

  function restorePanel() {
    const fragment = location.hash.slice(1);
    const target = document.getElementById(fragment);
    const panel = target?.closest("[data-workspace-panel]");
    showPanel(panel?.id || "inspection-panel");
    if (target && target !== panel) target.scrollIntoView();
    else window.scrollTo(0, scrollPositions.get(activePanel) ?? 0);
  }

  document.addEventListener("click", event => {
    const link = event.target.closest('a[href^="#"]');
    if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const panel = panels.find(item => link.hash === "#" + item.id);
    if (!panel) return;
    event.preventDefault();
    openPanel(panel.id);
    if (!nav.contains(link)) {
      const heading = panel.querySelector("h1, h2");
      heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
    }
  });
  document.addEventListener("code:show-revision", () => openPanel("code-panel"));
  window.addEventListener("hashchange", restorePanel);
  const resize = new ResizeObserver(positionPill);
  resize.observe(nav);
  resize.observe(track);
  document.fonts.ready.then(positionPill);
  restorePanel();

  const elements = document.getElementById("elements");
  const toolbar = document.getElementById("element-filters");
  const search = document.getElementById("element-search");
  const clear = document.getElementById("clear-elements");
  const filters = [...toolbar.querySelectorAll("[data-element-filter]")];
  const empty = document.getElementById("element-filter-empty");
  let filter = "all";

  function applyFilters() {
    const query = search.value.trim().toLowerCase();
    let visible = 0;
    for (const entry of elements.children) {
      const row = entry.querySelector(".element-row");
      entry.hidden = (filter !== "all" && row.dataset.kind !== filter) ||
        !row.textContent.toLowerCase().includes(query);
      if (!entry.hidden) visible++;
    }
    toolbar.hidden = clear.hidden = !elements.children.length;
    empty.hidden = toolbar.hidden || visible > 0;
    clear.disabled = !elements.querySelector("input:checked");
  }

  function selectFilter(button) {
    filter = button.dataset.elementFilter;
    filters.forEach(item => item.setAttribute("aria-pressed", String(item === button)));
    applyFilters();
  }
  filters.forEach(button => button.addEventListener("click", () => selectFilter(button)));
  search.addEventListener("input", applyFilters);
  elements.addEventListener("change", applyFilters);
  clear.addEventListener("click", () => {
    elements.querySelectorAll("input:checked").forEach(input => input.click());
  });
  new MutationObserver(() => {
    search.value = "";
    selectFilter(filters[0]);
  }).observe(elements, { childList: true });
})();
