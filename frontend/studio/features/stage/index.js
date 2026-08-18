import { getTakeSourceUrl, renderPreview } from "./preview.js";

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function appendFact(list, label, value) {
  if (value === undefined || value === null || value === "") return;
  list.append(el("dt", "", label), el("dd", "", value));
}

function asArray(value) {
  if (Array.isArray(value)) return value;
  return value && typeof value === "object" ? Object.values(value) : [];
}

function sameId(left, right) {
  return left !== undefined && left !== null && right !== undefined && right !== null && String(left) === String(right);
}

function stateParts(store) {
  const state = store?.getState?.() || {};
  return {
    state,
    snapshot: state.snapshot || {},
    selection: state.selection || {},
  };
}

function selectedEntities(store, optimisticTakeId) {
  const { snapshot, selection } = stateParts(store);
  const shots = asArray(snapshot.shots);
  const takes = asArray(snapshot.takes);
  const shot = shots.find((item) => sameId(item.id, selection.shotId)) || null;
  const shotTakes = shot ? takes.filter((item) => sameId(item.shotId, shot.id)) : [];
  const requestedTakeId = optimisticTakeId || selection.takeId;
  const take = shotTakes.find((item) => sameId(item.id, requestedTakeId)) ||
    shotTakes.find((item) => item.current) ||
    shotTakes.find((item) => item.available !== false) ||
    shotTakes[0] || null;
  return { snapshot, selection, shot, shotTakes, take };
}

function action(store, name) {
  const owner = typeof store?.actions?.[name] === "function" ? store.actions : store;
  const candidate = owner?.[name];
  return typeof candidate === "function" ? candidate.bind(owner) : null;
}

function selectTakeLocally(store, shotId, takeId) {
  const select = action(store, "selectTake");
  if (!select) return;
  // The canonical store takes a take id; older integrations used two ids.
  if (select.length >= 2) select(shotId, takeId);
  else select(takeId);
}

function requestId() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  return `stage-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function taskIdFor(snapshot, selection) {
  const project = snapshot.project && typeof snapshot.project === "object" ? snapshot.project : {};
  const candidate = project.taskId || snapshot.taskId || snapshot.projectId || snapshot.id || project.id || selection.projectId || null;
  return typeof candidate === "string" && candidate.startsWith("project:") ? candidate.slice("project:".length) : candidate;
}

function applySnapshot(store, result) {
  if (!result || typeof result !== "object") return;
  const applyResult = action(store, "applyCommandResult");
  if (applyResult) {
    applyResult(result);
    return;
  }
  const snapshot = result.snapshot || result.data?.snapshot || result.data;
  if (!snapshot || typeof snapshot !== "object") return;
  const apply = action(store, "replaceSnapshot") || action(store, "setSnapshot") || action(store, "hydrate");
  apply?.(snapshot);
}

/** All persisted Stage writes pass through this one integration point. */
async function sendCommand({ api, store, type, payload }) {
  if (typeof api?.command !== "function") throw new Error("Stage command API is unavailable.");
  const { snapshot, selection } = stateParts(store);
  const id = requestId();
  const expectedRevision = snapshot.revision;
  let result;
  if (api.command.length <= 1) {
    // createStudioApi(command, options)
    result = await api.command({ type, payload }, { requestId: id, expectedRevision });
  } else {
    // Frozen host adapter: command(taskId, envelope)
    result = await api.command(taskIdFor(snapshot, selection), {
      requestId: id,
      expectedRevision,
      command: { type, payload },
    });
  }
  applySnapshot(store, result);
  return result;
}

function readable(value) {
  if (value === undefined || value === null || value === "") return "—";
  if (typeof value === "object") {
    try { return JSON.stringify(value, null, 2); } catch { return String(value); }
  }
  return String(value);
}

function versionLabel(take) {
  return take.version === undefined || take.version === null || take.version === "" ? "Unversioned" : `Version ${take.version}`;
}

function takeSort(a, b) {
  const versions = String(a.version ?? "").localeCompare(String(b.version ?? ""), undefined, { numeric: true });
  return versions || String(a.id).localeCompare(String(b.id));
}

function safeOpenUrl(raw) {
  if (!raw) return "";
  try {
    const url = new URL(raw, document.baseURI);
    return ["http:", "https:", "blob:"].includes(url.protocol) ? url.href : "";
  } catch {
    return "";
  }
}

async function copyText(text) {
  if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(text);
  const input = el("textarea");
  input.value = text;
  input.setAttribute("readonly", "");
  input.style.position = "fixed";
  input.style.opacity = "0";
  document.body.append(input);
  input.select();
  document.execCommand("copy");
  input.remove();
}

function renderEmpty(root) {
  const empty = el("section", "stage-empty");
  empty.setAttribute("aria-labelledby", "stage-empty-title");
  const icon = el("div", "stage-empty__icon", "▶");
  icon.setAttribute("aria-hidden", "true");
  const title = el("h2", "", "Nothing selected");
  title.id = "stage-empty-title";
  empty.append(icon, title, el("p", "", "Select a shot in Board or Compose to preview its media, compare takes, and inspect provenance."));
  root.replaceChildren(empty);
}

function renderTakeButton(take, active, onChoose) {
  const button = el("button", `stage-take${active ? " is-active" : ""}`);
  button.type = "button";
  button.dataset.takeId = take.id;
  button.setAttribute("aria-pressed", String(active));
  button.setAttribute("aria-label", `${active ? "Selected: " : "Select "}${take.role || "take"}, ${versionLabel(take)}, ${take.kind || "placeholder"}`);

  const thumb = el("span", "stage-take__thumb");
  const url = getTakeSourceUrl(take);
  if (take.kind === "image" && url && take.available !== false) {
    const image = el("img");
    image.alt = "";
    image.loading = "lazy";
    image.src = url;
    image.addEventListener("error", () => thumb.replaceChildren(el("span", "stage-take__kind", "Missing")), { once: true });
    thumb.append(image);
  } else {
    thumb.append(el("span", "stage-take__kind", take.available === false ? "Missing" : take.kind || "Take"));
  }

  const text = el("span", "stage-take__text");
  text.append(el("strong", "", take.name || take.id), el("small", "", take.current ? "Current take" : (take.available === false ? "Unavailable" : take.kind || "placeholder")));
  button.append(thumb, text);
  button.addEventListener("click", onChoose);
  return button;
}

function renderContactSheet(container, takes, activeId, onChoose) {
  container.replaceChildren();
  const roles = new Map();
  for (const take of [...takes].sort(takeSort)) {
    const role = take.role || "Other";
    if (!roles.has(role)) roles.set(role, new Map());
    const versions = roles.get(role);
    const version = versionLabel(take);
    if (!versions.has(version)) versions.set(version, []);
    versions.get(version).push(take);
  }

  for (const [role, versions] of roles) {
    const roleSection = el("section", "stage-contact__role");
    roleSection.append(el("h3", "stage-contact__role-title", role));
    for (const [version, versionTakes] of versions) {
      const group = el("div", "stage-contact__version");
      group.append(el("h4", "stage-contact__version-title", version));
      const grid = el("div", "stage-contact__grid");
      grid.setAttribute("role", "list");
      for (const take of versionTakes) {
        const wrapper = el("div");
        wrapper.setAttribute("role", "listitem");
        wrapper.append(renderTakeButton(take, take.id === activeId, () => onChoose(take)));
        grid.append(wrapper);
      }
      group.append(grid);
      roleSection.append(group);
    }
    container.append(roleSection);
  }
}

function renderDetails(container, take) {
  container.replaceChildren();
  const facts = el("dl", "stage-facts");
  appendFact(facts, "Take ID", take.id);
  appendFact(facts, "Role", take.role || "Other");
  appendFact(facts, "Kind", take.kind || "placeholder");
  appendFact(facts, "Version", take.version ?? "Unversioned");
  appendFact(facts, "Availability", take.available === false ? "Unavailable" : "Available");
  appendFact(facts, "Current", take.current ? "Yes" : "No");
  container.append(facts);

  const technical = el("details", "stage-details");
  const technicalSummary = el("summary", "", "Technical metadata");
  technical.append(technicalSummary, el("pre", "stage-details__json", readable(take.metadata)));

  const provenance = el("details", "stage-details");
  const provenanceSummary = el("summary", "", "Source and provenance");
  provenance.append(provenanceSummary, el("pre", "stage-details__json", readable(take.source)));
  container.append(technical, provenance);
}

export function mount({ root, store, api }) {
  if (!root || !store) throw new Error("Stage requires root and store.");

  let destroyed = false;
  let optimisticTakeId = null;
  let operationMessage = "";
  let operationError = false;

  const render = () => {
    if (destroyed) return;
    const { snapshot, selection, shot, shotTakes, take } = selectedEntities(store, optimisticTakeId);
    if (!shot) {
      optimisticTakeId = null;
      renderEmpty(root);
      return;
    }
    if (optimisticTakeId && selection.takeId === optimisticTakeId) optimisticTakeId = null;

    const page = el("section", "stage");
    page.setAttribute("aria-label", "Stage preview and take inspector");

    const header = el("header", "stage-header");
    const heading = el("div");
    heading.append(el("p", "stage-eyebrow", "Stage"), el("h2", "stage-title", shot.metadata?.title || shot.title || shot.name || `Shot ${shot.id}`));
    const context = el("p", "stage-header__context", [selection.sceneId, shot.id].filter(Boolean).join(" · "));
    header.append(heading, context);

    const layout = el("div", "stage-layout");
    const main = el("div", "stage-main");
    const preview = el("div", "stage-preview");
    preview.setAttribute("aria-live", "polite");
    renderPreview(preview, take);

    const transport = el("div", "stage-transport");
    const previous = el("button", "stage-button", "Previous take");
    previous.type = "button";
    const next = el("button", "stage-button", "Next take");
    next.type = "button";
    const activeIndex = take ? shotTakes.findIndex((item) => item.id === take.id) : -1;
    previous.disabled = activeIndex <= 0;
    next.disabled = activeIndex < 0 || activeIndex >= shotTakes.length - 1;
    const choose = async (chosen) => {
      if (!chosen || chosen.id === take?.id) return;
      optimisticTakeId = chosen.id;
      operationMessage = "Saving take choice…";
      operationError = false;
      selectTakeLocally(store, shot.id, chosen.id);
      render();
      try {
        await sendCommand({ api, store, type: "take.select", payload: { shotId: shot.id, takeId: chosen.id } });
        operationMessage = "Take choice saved.";
      } catch (error) {
        optimisticTakeId = null;
        operationMessage = error?.message || "Could not save take choice.";
        operationError = true;
      }
      render();
    };
    previous.addEventListener("click", () => choose(shotTakes[activeIndex - 1]));
    next.addEventListener("click", () => choose(shotTakes[activeIndex + 1]));
    const position = el("span", "stage-transport__position", take ? `${activeIndex + 1} of ${shotTakes.length} · ${take.role || "Take"} · ${versionLabel(take)}` : "No takes");
    position.setAttribute("aria-live", "polite");
    transport.append(previous, position, next);
    main.append(preview, transport);

    const inspector = el("aside", "stage-inspector");
    inspector.setAttribute("aria-label", "Shot inspector");
    inspector.append(el("h3", "stage-panel-title", "Shot notes"));
    const form = el("form", "stage-form");
    const metadata = shot.metadata && typeof shot.metadata === "object" ? shot.metadata : {};
    const fields = [
      ["Title", "title", metadata.title || shot.title || shot.name || "", "input"],
      ["Narration", "narration", metadata.narration || shot.narration || "", "textarea"],
      ["Notes", "notes", metadata.notes || "", "textarea"],
    ];
    const controls = {};
    for (const [labelText, name, value, tag] of fields) {
      const label = el("label", "stage-field");
      label.append(el("span", "stage-field__label", labelText));
      const control = el(tag, "stage-field__control");
      control.name = name;
      control.value = value;
      if (tag === "textarea") control.rows = name === "narration" ? 5 : 3;
      label.append(control);
      form.append(label);
      controls[name] = control;
    }
    const save = el("button", "stage-button stage-button--primary", "Save shot notes");
    save.type = "submit";
    form.append(save);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      save.disabled = true;
      operationMessage = "Saving shot notes…";
      operationError = false;
      const patch = { metadata: {
        title: controls.title.value.trim(),
        narration: controls.narration.value.trim(),
        notes: controls.notes.value.trim(),
      } };
      try {
        await sendCommand({ api, store, type: "shot.update", payload: { shotId: shot.id, patch } });
        operationMessage = "Shot notes saved.";
      } catch (error) {
        operationMessage = error?.message || "Could not save shot notes.";
        operationError = true;
      }
      render();
    });
    inspector.append(form);

    if (take) {
      inspector.append(el("h3", "stage-panel-title", "Take details"));
      const details = el("div");
      renderDetails(details, take);
      inspector.append(details);
      const sourceUrl = getTakeSourceUrl(take);
      const sourceActions = el("div", "stage-source-actions");
      const copy = el("button", "stage-button", "Copy source");
      copy.type = "button";
      copy.disabled = !sourceUrl;
      copy.addEventListener("click", async () => {
        try {
          await copyText(sourceUrl);
          operationMessage = "Source copied.";
          operationError = false;
        } catch {
          operationMessage = "Could not copy source.";
          operationError = true;
        }
        render();
      });
      const open = el("button", "stage-button", "Open source");
      open.type = "button";
      const openUrl = safeOpenUrl(sourceUrl);
      open.disabled = !openUrl;
      open.addEventListener("click", () => window.open(openUrl, "_blank", "noopener,noreferrer"));
      sourceActions.append(copy, open);
      inspector.append(sourceActions);
    }

    const status = el("p", `stage-status${operationError ? " is-error" : ""}`, operationMessage);
    status.setAttribute("role", operationError ? "alert" : "status");
    inspector.append(status);
    layout.append(main, inspector);

    const browser = el("section", "stage-browser");
    browser.setAttribute("aria-labelledby", "stage-browser-title");
    const browserTitle = el("h2", "stage-panel-title", "Takes and versions");
    browserTitle.id = "stage-browser-title";
    browser.append(browserTitle);
    const contact = el("div", "stage-contact");
    if (shotTakes.length) renderContactSheet(contact, shotTakes, take?.id, choose);
    else contact.append(el("p", "stage-contact__empty", "No takes exist for this shot yet."));
    browser.append(contact);

    page.append(header, layout, browser);
    root.replaceChildren(page);
  };

  const unsubscribe = typeof store.subscribe === "function" ? store.subscribe(render) : null;
  render();

  return {
    destroy() {
      if (destroyed) return;
      destroyed = true;
      if (typeof unsubscribe === "function") unsubscribe();
      root.replaceChildren();
    },
  };
}
