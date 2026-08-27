import { configureImage, subscribeSlice } from "../../core/media.js";
import { getTakeSourceUrl, releasePreview, renderPreview } from "./preview.js";

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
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
  return { state, snapshot: state.snapshot || {}, selection: state.selection || {} };
}

function selectedEntities(store, optimisticTakeId) {
  const { state, snapshot, selection } = stateParts(store);
  const shots = asArray(snapshot.shots);
  const takes = asArray(snapshot.takes);
  const shot = shots.find((item) => sameId(item.id, selection.shotId)) || null;
  const shotTakes = shot ? takes.filter((item) => sameId(item.shotId, shot.id)) : [];
  const requestedTakeId = optimisticTakeId || selection.takeId;
  const take = shotTakes.find((item) => sameId(item.id, requestedTakeId)) ||
    shotTakes.find((item) => item.current) ||
    shotTakes.find((item) => item.available !== false) ||
    shotTakes[0] || null;
  return { state, snapshot, selection, shot, shotTakes, take };
}

function action(store, name) {
  const owner = typeof store?.actions?.[name] === "function" ? store.actions : store;
  const candidate = owner?.[name];
  return typeof candidate === "function" ? candidate.bind(owner) : null;
}

function selectTakeLocally(store, shotId, takeId) {
  const select = action(store, "selectTake");
  if (!select) return;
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
  const apply = snapshot && (action(store, "replaceSnapshot") || action(store, "setSnapshot") || action(store, "hydrate"));
  apply?.(snapshot);
}

async function sendCommand({ api, store, type, payload }) {
  if (typeof api?.command !== "function") throw new Error("Stage command API is unavailable.");
  const { snapshot, selection } = stateParts(store);
  const id = requestId();
  const expectedRevision = snapshot.revision;
  const result = api.command.length <= 1
    ? await api.command({ type, payload }, { requestId: id, expectedRevision })
    : await api.command(taskIdFor(snapshot, selection), { requestId: id, expectedRevision, command: { type, payload } });
  applySnapshot(store, result);
  return result;
}

function firstValue(...values) {
  return values.find((value) => value !== undefined && value !== null && value !== "");
}

function versionLabel(take) {
  return take?.version === undefined || take?.version === null || take?.version === "" ? "Unversioned" : `v${take.version}`;
}

function humanizeLabel(value) {
  return String(value).replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function displayValue(value, label = "") {
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number" && /duration/i.test(label)) return `${value.toFixed(value % 1 ? 2 : 0)} s`;
  return value;
}

function takeSort(a, b) {
  const versions = String(a.version ?? "").localeCompare(String(b.version ?? ""), undefined, { numeric: true });
  return versions || String(a.id).localeCompare(String(b.id));
}

function shotLabel(shot, snapshot) {
  const explicit = firstValue(shot.metadata?.shotLabel, shot.metadata?.label, shot.label, shot.code);
  if (explicit) return String(explicit).toUpperCase().startsWith("SHOT") ? String(explicit) : `SHOT ${explicit}`;
  const index = asArray(snapshot.shots).findIndex((item) => sameId(item.id, shot.id));
  return `SHOT ${String(Math.max(0, index) + 1).padStart(2, "0")}A`;
}

function shotTitle(shot) {
  return firstValue(shot.metadata?.title, shot.title, shot.name, shot.metadata?.scene_summary, shot.scene_summary, `Shot ${shot.id}`);
}

function shotStatus(shot, take) {
  return firstValue(shot.status, shot.metadata?.status, take?.available === false ? "Missing media" : take ? "Ready" : "No takes");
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

function iconButton(label, glyph) {
  const button = el("button", "stage-icon-button", glyph);
  button.type = "button";
  button.setAttribute("aria-label", label);
  button.title = label;
  return button;
}

function renderEmpty(root) {
  const empty = el("section", "stage-empty");
  empty.setAttribute("aria-labelledby", "stage-empty-title");
  const icon = el("div", "stage-empty__icon", "□");
  icon.setAttribute("aria-hidden", "true");
  const title = el("h2", "", "Select a shot to begin");
  title.id = "stage-empty-title";
  empty.append(icon, title, el("p", "", "Choose a shot in Board or Compose to review its intent, compare takes, and inspect source details."));
  root.replaceChildren(empty);
}

function renderTakeButton(take, active, onChoose) {
  const button = el("button", `stage-take${active ? " is-active" : ""}`);
  button.type = "button";
  button.dataset.takeId = take.id;
  button.setAttribute("role", "radio");
  button.setAttribute("aria-checked", String(active));
  button.setAttribute("aria-pressed", String(active));
  button.tabIndex = active ? 0 : -1;
  const stateLabel = [active ? "selected" : "", take.current ? "current" : ""].filter(Boolean).join(" and ");
  button.setAttribute("aria-label", `${take.name || take.role || "Take"}, ${versionLabel(take)}${stateLabel ? `, ${stateLabel}` : ""}`);

  const thumb = el("span", "stage-take__thumb");
  const url = getTakeSourceUrl(take);
  const poster = firstValue(take.metadata?.poster, take.poster);
  if ((take.kind === "image" && url) || (take.kind === "video" && poster)) {
    const image = el("img");
    configureImage(image, {
      src: take.kind === "image" ? url : poster,
      onError: () => thumb.replaceChildren(el("span", "stage-take__kind", "Missing")),
    });
    thumb.append(image);
  } else {
    const kind = take.available === false ? "Missing" : take.kind || "Take";
    thumb.append(el("span", "stage-take__kind", kind));
  }

  const overlay = el("span", "stage-take__overlay");
  if (active) overlay.append(el("span", "stage-take__badge", take.current ? "Selected · Current" : "Selected"));
  else if (take.current) overlay.append(el("span", "stage-take__badge stage-take__badge--current", "Current"));
  thumb.append(overlay);

  const text = el("span", "stage-take__text");
  const name = el("strong", "", take.name || take.role || "Untitled take");
  name.title = take.name || take.role || "Untitled take";
  const metadata = take.available === false ? "Unavailable" : humanizeLabel(take.kind || "placeholder");
  text.append(name, el("small", "", `${versionLabel(take)} · ${metadata}`));
  button.append(thumb, text);
  button.addEventListener("click", onChoose);
  return button;
}

function renderFilmstrip(container, takes, activeId, onChoose) {
  container.replaceChildren();
  container.setAttribute("role", "radiogroup");
  container.setAttribute("aria-label", "Take variants");
  if (!takes.length) {
    const empty = el("div", "stage-filmstrip__empty");
    empty.append(el("strong", "", "No takes yet"), el("span", "", "Generate or attach media to compare variants here."));
    container.append(empty);
    return;
  }
  const ordered = [...takes].sort(takeSort);
  for (const take of ordered) container.append(renderTakeButton(take, sameId(take.id, activeId), () => onChoose(take)));
  container.addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    const focused = event.target.closest("[data-take-id]");
    if (!focused) return;
    event.preventDefault();
    const index = ordered.findIndex((item) => sameId(item.id, focused.dataset.takeId));
    const nextIndex = event.key === "Home" ? 0 : event.key === "End" ? ordered.length - 1 :
      (index + (event.key === "ArrowRight" ? 1 : -1) + ordered.length) % ordered.length;
    const chosen = ordered[nextIndex];
    onChoose(chosen, { restoreFocus: true });
  });
}

function addRow(list, label, value, { code = false, actions = null } = {}) {
  if (value === undefined || value === null || value === "") return;
  const row = el("div", "stage-property");
  const term = el("dt", "", label);
  const detail = el("dd", code ? "stage-property__value stage-property__value--code" : "stage-property__value");
  const formatted = displayValue(value, label);
  const valueNode = el("span", "stage-property__truncate", formatted);
  valueNode.title = String(formatted);
  detail.append(valueNode);
  if (actions) detail.append(actions);
  row.append(term, detail);
  list.append(row);
}

function primitiveEntries(value, excluded = []) {
  if (!value || typeof value !== "object") return [];
  const hidden = new Set(excluded);
  return Object.entries(value).filter(([key, item]) => !hidden.has(key) && ["string", "number", "boolean"].includes(typeof item) && item !== "");
}

function section(title, rows, { open = true } = {}) {
  const details = el("details", "stage-inspector-section");
  details.open = open;
  const summary = el("summary", "stage-inspector-section__title");
  summary.append(el("span", "", title), el("span", "stage-inspector-section__chevron", "⌄"));
  details.append(summary, rows);
  return details;
}

function narrationBlock(value) {
  const details = el("details", "stage-narration");
  details.open = Boolean(value);
  const summary = el("summary", "", "Narration script");
  const text = el("p", "", value || "No narration has been written for this shot.");
  if (!value) text.classList.add("is-empty");
  details.append(summary, text);
  return details;
}

function renderInspector(root, { shot, take, snapshot, operationMessage, operationError, onEdit, onCopy }) {
  if (!root) return;
  root.replaceChildren();
  root.classList.add("stage-selected-inspector");

  const header = el("div", "stage-inspector-header");
  const titleWrap = el("div", "stage-inspector-header__title");
  titleWrap.append(el("span", "stage-inspector-kicker", shotLabel(shot, snapshot)), el("h2", "", shotTitle(shot)));
  const headerActions = el("div", "stage-inspector-header__actions");
  const status = el("span", "stage-status-pill", shotStatus(shot, take));
  const edit = el("button", "stage-button stage-button--quiet", "Edit metadata");
  edit.type = "button";
  edit.addEventListener("click", onEdit);
  headerActions.append(status, edit);
  header.append(titleWrap, headerActions);
  root.append(header);

  const metadata = shot.metadata && typeof shot.metadata === "object" ? shot.metadata : {};
  const overview = el("dl", "stage-properties");
  addRow(overview, "Shot ID", shot.id, { code: true });
  addRow(overview, "Duration", firstValue(shot.duration, metadata.duration));
  addRow(overview, "Shot type", firstValue(shot.shotType, shot.shot_type, metadata.shotType, metadata.shot_type));
  addRow(overview, "Selected take", take ? `${take.name || take.role || "Take"} · ${versionLabel(take)}` : "None");
  root.append(section("Overview", overview));

  const creative = el("div", "stage-creative");
  const intent = firstValue(metadata.intent, metadata.prompt, metadata.video_description, metadata.description, shot.prompt, shot.description);
  if (intent) {
    creative.append(el("span", "stage-inspector-label", "Shot intent"), el("p", "stage-intent", intent));
  } else {
    const missing = el("p", "stage-section-empty", "No creative direction has been added.");
    creative.append(missing);
  }
  const creativeFacts = el("dl", "stage-properties");
  addRow(creativeFacts, "Camera", firstValue(metadata.camera_movement, metadata.cameraMovement, shot.camera_movement));
  addRow(creativeFacts, "Framing", firstValue(metadata.framing, metadata.shot_type, shot.shot_type));
  addRow(creativeFacts, "Overlay", firstValue(metadata.text_overlay, metadata.textOverlay));
  addRow(creativeFacts, "Transition", firstValue(metadata.transition, shot.transition));
  creative.append(creativeFacts, narrationBlock(firstValue(metadata.narration, shot.narration)));
  root.append(section("Creative", creative));

  const technical = el("dl", "stage-properties");
  if (take) {
    addRow(technical, "Media", take.kind || "placeholder");
    addRow(technical, "Availability", take.available === false ? "Unavailable" : "Available");
    addRow(technical, "Role", take.role || "Other");
    addRow(technical, "Version", versionLabel(take));
    for (const [key, value] of primitiveEntries(take.metadata, ["url", "title", "text", "description", "prompt", "alt", "poster"]).slice(0, 6)) addRow(technical, humanizeLabel(key), value);
  } else addRow(technical, "Take", "No take selected");
  root.append(section("Technical", technical, { open: false }));

  const source = el("dl", "stage-properties");
  if (take) {
    const takeActions = el("span", "stage-property__actions");
    const copyId = iconButton("Copy take ID", "Copy");
    copyId.addEventListener("click", () => onCopy(String(take.id), "Take ID copied."));
    takeActions.append(copyId);
    addRow(source, "Take ID", take.id, { code: true, actions: takeActions });
    const sourceUrl = getTakeSourceUrl(take);
    if (sourceUrl) {
      const urlActions = el("span", "stage-property__actions");
      const copy = iconButton("Copy source URL", "Copy");
      copy.addEventListener("click", () => onCopy(sourceUrl, "Source URL copied."));
      const openUrl = safeOpenUrl(sourceUrl);
      const open = iconButton("Open source in new tab", "Open");
      open.disabled = !openUrl;
      open.addEventListener("click", () => window.open(openUrl, "_blank", "noopener,noreferrer"));
      urlActions.append(copy, open);
      addRow(source, "URL", sourceUrl, { code: true, actions: urlActions });
    } else addRow(source, "URL", "No source URL");
    for (const [key, value] of primitiveEntries(take.source, ["url"]).slice(0, 5)) addRow(source, humanizeLabel(key), value, { code: true });
  } else addRow(source, "Source", "No source available");
  root.append(section("Source", source, { open: false }));

  const message = el("p", `stage-operation${operationError ? " is-error" : ""}`, operationMessage);
  message.setAttribute("role", operationError ? "alert" : "status");
  root.append(message);
}

function renderDrawer(page, shot, onClose, onSave) {
  const metadata = shot.metadata && typeof shot.metadata === "object" ? shot.metadata : {};
  const backdrop = el("div", "stage-drawer-backdrop");
  const drawer = el("aside", "stage-drawer");
  drawer.setAttribute("aria-label", "Edit shot metadata");
  const header = el("header", "stage-drawer__header");
  header.append(el("div", "", "Edit shot metadata"));
  const close = iconButton("Close metadata editor", "×");
  close.addEventListener("click", onClose);
  header.append(close);
  const form = el("form", "stage-form");
  const fields = [
    ["Title", "title", firstValue(metadata.title, shot.title, shot.name, ""), "input"],
    ["Narration", "narration", firstValue(metadata.narration, shot.narration, ""), "textarea"],
    ["Notes", "notes", firstValue(metadata.notes, ""), "textarea"],
  ];
  const controls = {};
  for (const [labelText, name, value, tag] of fields) {
    const label = el("label", "stage-field");
    label.append(el("span", "stage-field__label", labelText));
    const control = el(tag, "stage-field__control");
    control.name = name;
    control.value = value;
    if (tag === "textarea") control.rows = name === "narration" ? 6 : 4;
    label.append(control);
    form.append(label);
    controls[name] = control;
  }
  const actions = el("div", "stage-drawer__actions");
  const cancel = el("button", "stage-button", "Cancel");
  cancel.type = "button";
  cancel.addEventListener("click", onClose);
  const save = el("button", "stage-button stage-button--primary", "Save changes");
  save.type = "submit";
  actions.append(cancel, save);
  form.append(actions);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    save.disabled = true;
    onSave({ ...metadata, title: controls.title.value.trim(), narration: controls.narration.value.trim(), notes: controls.notes.value.trim() });
  });
  drawer.append(header, form);
  backdrop.addEventListener("click", onClose);
  page.append(backdrop, drawer);
  requestAnimationFrame(() => drawer.querySelector("input")?.focus());
}

export function mount({ root, store, api }) {
  if (!root || !store) throw new Error("Stage requires root and store.");
  let destroyed = false;
  let optimisticTakeId = null;
  let operationMessage = "";
  let operationError = false;
  let drawerOpen = false;
  let pendingFocusTakeId = null;
  let selectionCommandPending = false;
  const shellInspector = document.getElementById("studio-inspector");

  const render = () => {
    if (destroyed || selectionCommandPending) return;
    const focusedTake = root.contains(document.activeElement)
      ? document.activeElement.closest?.("[data-take-id]")
      : null;
    const focusTakeId = pendingFocusTakeId ?? focusedTake?.dataset.takeId ?? null;
    root.querySelectorAll(".stage-preview").forEach(releasePreview);
    const entities = selectedEntities(store, optimisticTakeId);
    const { state, snapshot, selection, shot, shotTakes, take } = entities;
    const activeWorkspace = selection.workspace || state.workspace || "board";
    if (!shot) {
      optimisticTakeId = null;
      renderEmpty(root);
      return;
    }
    if (optimisticTakeId && sameId(selection.takeId, optimisticTakeId)) optimisticTakeId = null;

    const choose = async (chosen, { restoreFocus = false } = {}) => {
      if (!chosen) return;
      if (sameId(chosen.id, take?.id)) {
        if (restoreFocus) {
          [...root.querySelectorAll("[data-take-id]")]
            .find((button) => sameId(button.dataset.takeId, chosen.id))?.focus();
        }
        return;
      }
      if (restoreFocus) pendingFocusTakeId = chosen.id;
      optimisticTakeId = chosen.id;
      operationMessage = "Saving take choice…";
      operationError = false;
      selectionCommandPending = true;
      selectTakeLocally(store, shot.id, chosen.id);
      selectionCommandPending = false;
      render();
      if (sameId(pendingFocusTakeId, chosen.id)) pendingFocusTakeId = null;
      selectionCommandPending = true;
      try {
        await sendCommand({ api, store, type: "take.select", payload: { shotId: shot.id, takeId: chosen.id } });
        operationMessage = "Take choice saved.";
      } catch (error) {
        optimisticTakeId = null;
        operationMessage = error?.message || "Could not save take choice.";
        operationError = true;
        selectionCommandPending = false;
        render();
      } finally {
        selectionCommandPending = false;
      }
    };

    const copy = async (value, successMessage) => {
      try {
        await copyText(value);
        operationMessage = successMessage;
        operationError = false;
      } catch {
        operationMessage = "Could not copy this value.";
        operationError = true;
      }
      render();
    };

    const page = el("section", "stage");
    page.setAttribute("aria-label", "Selected shot workspace");
    const header = el("header", "stage-header");
    const heading = el("div", "stage-header__heading");
    const labelLine = el("div", "stage-header__label-line");
    labelLine.append(el("span", "stage-eyebrow", shotLabel(shot, snapshot)), el("span", "stage-status-pill", shotStatus(shot, take)));
    heading.append(labelLine, el("h1", "stage-title", shotTitle(shot)));
    const context = el("p", "stage-header__context", [selection.sceneId, shot.id].filter(Boolean).join(" · "));
    context.title = context.textContent;
    header.append(heading, context);

    const workspace = el("div", "stage-workspace");
    const preview = el("div", "stage-preview");
    preview.setAttribute("aria-live", "polite");
    renderPreview(preview, take);
    const transport = el("div", "stage-transport");
    const activeIndex = take ? shotTakes.findIndex((item) => sameId(item.id, take.id)) : -1;
    const previous = iconButton("Previous take", "←");
    const next = iconButton("Next take", "→");
    previous.disabled = activeIndex <= 0;
    next.disabled = activeIndex < 0 || activeIndex >= shotTakes.length - 1;
    previous.addEventListener("click", () => choose(shotTakes[activeIndex - 1]));
    next.addEventListener("click", () => choose(shotTakes[activeIndex + 1]));
    const current = el("div", "stage-transport__position");
    current.append(el("strong", "", take?.name || take?.role || "No take selected"), el("span", "", take ? `${activeIndex + 1} of ${shotTakes.length} · ${versionLabel(take)}` : "No variants"));
    transport.append(previous, current, next);
    const viewer = el("div", "stage-viewer");
    viewer.append(preview, transport);

    const browser = el("section", "stage-filmstrip");
    const browserHeader = el("header", "stage-filmstrip__header");
    const browserTitle = el("div", "stage-filmstrip__title");
    browserTitle.append(el("h2", "", "Take variants"), el("span", "", `${shotTakes.length} ${shotTakes.length === 1 ? "take" : "takes"}`));
    const scrollHint = el("span", "stage-filmstrip__hint", "Scroll to compare →");
    browserHeader.append(browserTitle, scrollHint);
    const contact = el("div", "stage-filmstrip__track");
    renderFilmstrip(contact, shotTakes, take?.id, choose);
    browser.append(browserHeader, contact);
    workspace.append(viewer, browser);
    page.append(header, workspace);

    const closeDrawer = () => { drawerOpen = false; render(); };
    if (drawerOpen) renderDrawer(page, shot, closeDrawer, async (metadata) => {
      operationMessage = "Saving shot metadata…";
      operationError = false;
      try {
        await sendCommand({ api, store, type: "shot.update", payload: { shotId: shot.id, patch: { metadata } } });
        operationMessage = "Shot metadata saved.";
        drawerOpen = false;
      } catch (error) {
        operationMessage = error?.message || "Could not save shot metadata.";
        operationError = true;
      }
      render();
    });
    root.replaceChildren(page);
    if (focusTakeId !== null) {
      const focusTarget = [...contact.querySelectorAll("[data-take-id]")]
        .find((button) => sameId(button.dataset.takeId, focusTakeId));
      focusTarget?.focus();
      focusTarget?.scrollIntoView({ block: "nearest", inline: "center" });
    }

    if (activeWorkspace === "stage") {
      renderInspector(shellInspector, {
        shot, take, snapshot, operationMessage, operationError,
        onEdit: () => { drawerOpen = true; render(); },
        onCopy: copy,
      });
    } else {
      shellInspector?.classList.remove("stage-selected-inspector");
    }
  };

  const stageRenderKey = state => {
    const snapshot = state?.snapshot ?? state ?? {};
    const selection = state?.selection ?? {};
    return [snapshot.revision, selection.shotId, selection.takeId, selection.workspace].join(":");
  };
  const unsubscribe = subscribeSlice(store, stageRenderKey, render);
  render();
  return {
    destroy() {
      if (destroyed) return;
      destroyed = true;
      unsubscribe();
      root.querySelectorAll(".stage-preview").forEach(releasePreview);
      shellInspector?.classList.remove("stage-selected-inspector");
      root.replaceChildren();
    },
  };
}
