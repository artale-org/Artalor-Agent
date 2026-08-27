import { configureImage, subscribeSlice } from "../../core/media.js";
import {
  clampZoom,
  defaultNodes,
  fitTransform,
  readableFitTransform,
  resolveNodes,
} from "./layout.js";

const STATUS_ORDER = ["draft", "generating", "ready", "approved", "error"];

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function first(value, ...fallbacks) {
  return [value, ...fallbacks].find((item) => item !== undefined && item !== null && item !== "");
}

function formatDuration(value) {
  const seconds = Number(value);
  if (!Number.isFinite(seconds) || seconds < 0) return "--:--";
  const minutes = Math.floor(seconds / 60);
  const remainder = Math.floor(seconds % 60);
  return `${minutes}:${String(remainder).padStart(2, "0")}`;
}

function snapshotFrom(store) {
  const state = store?.getState?.() ?? {};
  return state.snapshot ?? state;
}

function selectionFrom(store) {
  const state = store?.getState?.() ?? {};
  return state.selection ?? state.snapshot?.selection ?? {};
}

function selectShot(store, shotId) {
  const action = store?.actions?.selectShot ?? store?.selectShot;
  if (typeof action === "function") action.call(store.actions ?? store, shotId, "canvas");
}

function makeRequestId() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  return `canvas-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function statusFor(shot, take) {
  const value = String(first(shot.status, take?.status, "draft")).toLowerCase();
  return STATUS_ORDER.includes(value) ? value : "draft";
}

function sceneFor(shot) {
  const raw = String(first(shot.sceneTitle, shot.sceneName, shot.sceneId, shot.scene_id, "Main scene"));
  const label = raw.replace(/^scene[:/_-]*/i, "").replace(/[_-]+/g, " ").trim();
  if (!label || label.toLowerCase() === "main") return "Main scene";
  return label.replace(/\b\w/g, (letter) => letter.toUpperCase());
}

export function resolveCanvasTaskId(snapshot, location = globalThis.location) {
  const taskId = snapshot?.project?.taskId;
  if (taskId !== undefined && taskId !== null && String(taskId).trim()) {
    return String(taskId).trim();
  }

  const projectId = snapshot?.project?.id;
  if (projectId !== undefined && projectId !== null && String(projectId).trim()) {
    return String(projectId).trim().replace(/^project:/, "");
  }

  const query = new URLSearchParams(location?.search ?? "");
  return query.get("task_id") || null;
}

export async function dispatchCanvasCommand(api, store, type, payload) {
  const snapshot = snapshotFrom(store);
  const taskId = resolveCanvasTaskId(snapshot);
  if (!taskId) throw new Error("Cannot update Canvas without a project task id");
  return api.command(taskId, {
    requestId: makeRequestId(),
    expectedRevision: snapshot.revision,
    command: { type, payload },
  });
}

function takeForShot(shot, takes) {
  const matches = takes.filter((take) => String(first(take.shotId, take.shot_id)) === String(shot.id));
  const currentId = first(shot.currentTakeId, shot.current_take_id, shot.takeId);
  return (
    matches.find((take) => String(take.id) === String(currentId)) ??
    matches.find((take) => take.current || take.isCurrent || take.selected) ??
    matches.at(-1)
  );
}

function mediaUrl(shot, take) {
  return first(
    take?.thumbnailUrl,
    take?.thumbnail_url,
    take?.imageUrl,
    take?.image_url,
    take?.posterUrl,
    take?.url,
    shot.thumbnailUrl,
    shot.thumbnail_url,
  );
}

function laneDescriptors(shots, nodes) {
  if (!shots.length || shots.length > 18) return [];
  const groups = new Map();
  shots.forEach((shot, index) => {
    const label = sceneFor(shot);
    const key = String(first(shot.sceneId, shot.scene_id, label));
    const group = groups.get(key) ?? { key, label, nodes: [] };
    group.nodes.push(nodes[index]);
    groups.set(key, group);
  });
  // Lanes are useful only when a scene occupies a contiguous region. Dense
  // contact sheets remain clean rather than drawing overlapping scene boxes.
  return [...groups.values()].map((group) => {
    const left = Math.min(...group.nodes.map((node) => node.x));
    const top = Math.min(...group.nodes.map((node) => node.y));
    const right = Math.max(...group.nodes.map((node) => node.x + node.width));
    const bottom = Math.max(...group.nodes.map((node) => node.y + node.height));
    return { ...group, x: left - 16, y: top - 38, width: right - left + 32, height: bottom - top + 54 };
  });
}

export function mount({ root, store, api }) {
  if (!root || !store || !api?.command) throw new Error("Canvas mount requires root, store, and api.command");

  const shell = element("section", "canvas-board");
  shell.dataset.canvasBoard = "production";
  shell.setAttribute("aria-label", "Spatial shot board");

  const toolbar = element("header", "canvas-toolbar");
  toolbar.dataset.canvasToolbar = "primary";
  const titleWrap = element("div", "canvas-toolbar__title");
  const heading = element("h2", "canvas-toolbar__heading", "Canvas");
  const count = element("span", "canvas-toolbar__count");
  titleWrap.append(heading, count);

  const statusSummary = element("ul", "canvas-status-summary");
  statusSummary.setAttribute("aria-label", "Shot status summary");

  const controls = element("div", "canvas-toolbar__controls");
  const fitButton = element("button", "canvas-button canvas-button--primary", "Fit");
  fitButton.type = "button";
  fitButton.title = "Fit shots in the available canvas";
  const resetButton = element("button", "canvas-button", "Reset layout");
  resetButton.type = "button";
  const zoomGroup = element("div", "canvas-zoom-controls");
  zoomGroup.setAttribute("aria-label", "Canvas zoom controls");
  const zoomOutButton = element("button", "canvas-zoom-controls__button", "−");
  zoomOutButton.type = "button";
  zoomOutButton.setAttribute("aria-label", "Zoom out");
  const zoomLabel = element("output", "canvas-zoom", "100%");
  zoomLabel.setAttribute("aria-live", "polite");
  const zoomInButton = element("button", "canvas-zoom-controls__button", "+");
  zoomInButton.type = "button";
  zoomInButton.setAttribute("aria-label", "Zoom in");
  zoomGroup.append(zoomOutButton, zoomLabel, zoomInButton);
  controls.append(fitButton, resetButton, zoomGroup);
  toolbar.append(titleWrap, statusSummary, controls);

  const viewport = element("div", "canvas-viewport");
  viewport.tabIndex = 0;
  viewport.dataset.canvasViewport = "interactive";
  viewport.setAttribute("aria-label", "Shot canvas. Drag the background to pan and use the wheel to zoom.");
  const world = element("div", "canvas-world");
  const empty = element("div", "canvas-empty");
  empty.append(
    element("strong", "canvas-empty__title", "No shots on this canvas"),
    element("span", "canvas-empty__copy", "Shots appear here when they are added to the production."),
  );
  viewport.append(world, empty);

  const canvasHint = element("div", "canvas-hint", "Drag to arrange · Scroll to zoom");
  canvasHint.setAttribute("aria-hidden", "true");
  const selectionStatus = element("div", "canvas-selection-status");
  selectionStatus.setAttribute("aria-live", "polite");
  viewport.append(canvasHint, selectionStatus);
  shell.append(toolbar, viewport);
  root.replaceChildren(shell);

  let transform = { x: 42, y: 42, scale: 1 };
  let nodes = [];
  let shots = [];
  let cards = new Map();
  let destroyed = false;
  let initialized = false;
  let interaction = null;
  const activePointers = new Map();
  let pinch = null;
  let lastSelectedId = null;
  let zoomFeedbackTimer = 0;
  let fitMode = "readable";
  const optimisticPositions = new Map();

  function applyTransform(showFeedback = false) {
    world.style.transform = `translate(${transform.x}px, ${transform.y}px) scale(${transform.scale})`;
    zoomLabel.value = `${Math.round(transform.scale * 100)}%`;
    zoomLabel.textContent = zoomLabel.value;
    viewport.dataset.zoom = String(Math.round(transform.scale * 100));
    if (showFeedback) {
      zoomGroup.classList.add("is-adjusting");
      clearTimeout(zoomFeedbackTimer);
      zoomFeedbackTimer = setTimeout(() => zoomGroup.classList.remove("is-adjusting"), 420);
    }
  }

  function fit({ readable = false } = {}) {
    if (!nodes.length) return;
    const transformForView = readable ? readableFitTransform : fitTransform;
    transform = transformForView(nodes, viewport.clientWidth, viewport.clientHeight);
    fitMode = readable ? "readable" : "overview";
    applyTransform(true);
  }

  function zoomFromCenter(factor) {
    const rect = viewport.getBoundingClientRect();
    zoomAt(rect.left + rect.width / 2, rect.top + rect.height / 2, transform.scale * factor);
  }

  function revealCard(entry) {
    if (!entry) return;
    const view = viewport.getBoundingClientRect();
    const rect = entry.card.getBoundingClientRect();
    const inset = 18;
    let dx = 0;
    let dy = 0;
    if (rect.left < view.left + inset) dx = view.left + inset - rect.left;
    else if (rect.right > view.right - inset) dx = view.right - inset - rect.right;
    if (rect.top < view.top + inset) dy = view.top + inset - rect.top;
    else if (rect.bottom > view.bottom - inset) dy = view.bottom - inset - rect.bottom;
    if (!dx && !dy) return;
    transform.x += dx;
    transform.y += dy;
    fitMode = null;
    viewport.classList.add("is-navigating");
    applyTransform();
    setTimeout(() => viewport.classList.remove("is-navigating"), 260);
  }

  function updateSelection() {
    const selection = selectionFrom(store);
    const value = first(selection.shotId, selection.shot?.id, selection.selectedShotId);
    const selectedId = value === undefined || value === null ? null : String(value);
    cards.forEach(({ card }, shotId) => {
      const selected = String(shotId) === selectedId;
      card.classList.toggle("is-selected", selected);
      card.setAttribute("aria-selected", String(selected));
      card.dataset.selected = String(selected);
    });
    if (selectedId && lastSelectedId !== null && selectedId !== lastSelectedId) {
      const entry = cards.get(selectedId);
      selectionStatus.textContent = entry ? `Selected ${first(entry.shot.title, entry.shot.name, "shot")}` : "";
      requestAnimationFrame(() => revealCard(entry));
    }
    lastSelectedId = selectedId;
  }

  function createCard(shot, node, take, index) {
    const status = statusFor(shot, take);
    const scene = sceneFor(shot);
    const card = element("article", "canvas-card");
    card.dataset.shotId = String(shot.id);
    card.dataset.nodeId = String(node.id);
    card.dataset.shotIndex = String(index + 1);
    card.dataset.status = status;
    card.dataset.scene = scene;
    card.tabIndex = 0;
    card.setAttribute("role", "option");
    card.setAttribute("aria-label", `Shot ${index + 1}: ${first(shot.title, shot.name, "Untitled shot")}`);
    card.style.width = `${node.width}px`;
    card.style.height = `${node.height}px`;
    card.style.transform = `translate(${node.x}px, ${node.y}px)`;

    const media = element("div", "canvas-card__media");
    const url = mediaUrl(shot, take);
    if (url) {
      const image = element("img", "canvas-card__image");
      configureImage(image, {
        src: url,
        onError: () => {
          image.remove();
          media.classList.add("is-missing");
          media.append(element("span", "canvas-card__placeholder", "Media unavailable"));
        },
      });
      media.append(image);
    } else {
      media.classList.add("is-missing");
      media.append(element("span", "canvas-card__placeholder", "No media yet"));
    }

    const frameIndex = element("span", "canvas-card__frame-index", String(index + 1).padStart(2, "0"));
    frameIndex.setAttribute("aria-hidden", "true");
    const duration = element("span", "canvas-card__duration", formatDuration(first(shot.duration, take?.duration)));
    media.append(frameIndex, duration);

    const body = element("div", "canvas-card__body");
    const titleRow = element("div", "canvas-card__title-row");
    const title = element("h3", "canvas-card__title", first(shot.title, shot.name, `Shot ${index + 1}`));
    const statusBadge = element("span", `canvas-card__status canvas-card__status--${status}`, status);
    titleRow.append(title, statusBadge);
    const meta = element("div", "canvas-card__meta");
    meta.append(
      element("span", "canvas-card__index", `SHOT ${String(index + 1).padStart(2, "0")}`),
      element("span", "canvas-card__scene", scene),
    );
    body.append(titleRow, meta);
    card.append(media, body);

    card.addEventListener("pointerdown", onCardPointerDown);
    card.addEventListener("keydown", onCardKeyDown);
    return card;
  }

  function renderStatusSummary(takes) {
    const totals = new Map(STATUS_ORDER.map((status) => [status, 0]));
    shots.forEach((shot) => {
      const status = statusFor(shot, takeForShot(shot, takes));
      totals.set(status, totals.get(status) + 1);
    });
    const fragment = document.createDocumentFragment();
    STATUS_ORDER.forEach((status) => {
      const total = totals.get(status);
      if (!total) return;
      const item = element("li", "canvas-status-summary__item", String(total));
      item.dataset.status = status;
      item.title = `${total} ${status}`;
      item.setAttribute("aria-label", `${total} ${status}`);
      item.prepend(element("span", `canvas-status canvas-status--${status}`));
      fragment.append(item);
    });
    statusSummary.replaceChildren(fragment);
  }

  function renderLanes(fragment) {
    laneDescriptors(shots, nodes).forEach((lane, index) => {
      const section = element("section", "canvas-lane");
      section.dataset.sceneId = lane.key;
      section.dataset.sceneIndex = String(index + 1);
      section.dataset.shotCount = String(lane.nodes.length);
      section.setAttribute("aria-label", `${lane.label}, ${lane.nodes.length} shots`);
      section.style.width = `${lane.width}px`;
      section.style.height = `${lane.height}px`;
      section.style.transform = `translate(${lane.x}px, ${lane.y}px)`;
      const label = element("div", "canvas-lane__label");
      label.append(
        element("span", "canvas-lane__eyebrow", "Scene"),
        element("span", "canvas-lane__name", lane.label),
        element("span", "canvas-lane__count", `${lane.nodes.length} shot${lane.nodes.length === 1 ? "" : "s"}`),
      );
      section.append(label);
      fragment.append(section);
    });
  }

  function render() {
    if (destroyed) return;
    const snapshot = snapshotFrom(store);
    shots = Array.isArray(snapshot.shots) ? snapshot.shots : Object.values(snapshot.shots ?? {});
    const takes = Array.isArray(snapshot.takes) ? snapshot.takes : Object.values(snapshot.takes ?? {});
    const savedNodes = Array.isArray(snapshot.canvas?.nodes)
      ? snapshot.canvas.nodes
      : Object.values(snapshot.canvas?.nodes ?? {});
    const layoutOptions = { viewportWidth: viewport.clientWidth, viewportHeight: viewport.clientHeight };
    nodes = resolveNodes(shots, savedNodes, layoutOptions).map((node) => {
      const optimistic = optimisticPositions.get(String(node.id));
      if (!optimistic) return node;
      if (node.x === optimistic.x && node.y === optimistic.y) {
        optimisticPositions.delete(String(node.id));
        return node;
      }
      return { ...node, ...optimistic };
    });
    count.textContent = `${shots.length} shot${shots.length === 1 ? "" : "s"}`;
    shell.dataset.shotCount = String(shots.length);
    shell.dataset.layoutMode = shots.length > 12 ? "contact-sheet" : "filmstrip";
    empty.hidden = shots.length > 0;
    renderStatusSummary(takes);

    const fragment = document.createDocumentFragment();
    cards = new Map();
    if (shots.length) renderLanes(fragment);
    shots.forEach((shot, index) => {
      const node = nodes[index];
      const card = createCard(shot, node, takeForShot(shot, takes), index);
      cards.set(String(shot.id), { card, node, shot });
      fragment.append(card);
    });
    world.replaceChildren(fragment);
    updateSelection();
    if (!initialized && shots.length) {
      initialized = true;
      requestAnimationFrame(() => fit({ readable: true }));
    } else {
      applyTransform();
    }
  }

  function moveVisual(entry, x, y) {
    entry.node.x = x;
    entry.node.y = y;
    optimisticPositions.set(String(entry.node.id), { x, y });
    entry.card.style.transform = `translate(${x}px, ${y}px)`;
  }

  function onCardPointerDown(event) {
    if (event.button !== 0 || activePointers.size > 1) return;
    const entry = cards.get(event.currentTarget.dataset.shotId);
    interaction = {
      type: "card",
      pointerId: event.pointerId,
      entry,
      startX: event.clientX,
      startY: event.clientY,
      originX: entry.node.x,
      originY: entry.node.y,
      moved: false,
    };
    event.currentTarget.setPointerCapture(event.pointerId);
    event.currentTarget.classList.add("is-dragging");
    event.stopPropagation();
  }

  async function persistMove(entry) {
    try {
      await dispatchCanvasCommand(api, store, "canvas.node.move", {
        nodeId: entry.node.id,
        x: Math.round(entry.node.x),
        y: Math.round(entry.node.y),
      });
    } catch (error) {
      optimisticPositions.delete(String(entry.node.id));
      entry.card.classList.add("has-command-error");
      entry.card.setAttribute("title", `Could not save position: ${error.message}`);
      render();
    }
  }

  function onCardKeyDown(event) {
    const entry = cards.get(event.currentTarget.dataset.shotId);
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      selectShot(store, entry.shot.id);
      return;
    }
    const directions = {
      ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1],
    };
    if (!directions[event.key]) return;
    event.preventDefault();
    const step = event.shiftKey ? 10 : 2;
    const [dx, dy] = directions[event.key];
    moveVisual(entry, entry.node.x + dx * step, entry.node.y + dy * step);
    persistMove(entry);
  }

  function onViewportPointerDown(event) {
    activePointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    viewport.setPointerCapture(event.pointerId);
    if (activePointers.size === 2) {
      const points = [...activePointers.values()];
      pinch = {
        distance: Math.hypot(points[1].x - points[0].x, points[1].y - points[0].y),
        scale: transform.scale,
        center: { x: (points[0].x + points[1].x) / 2, y: (points[0].y + points[1].y) / 2 },
        transform: { ...transform },
      };
      interaction = null;
      viewport.classList.remove("is-panning");
    } else if (event.target === viewport || event.target === world) {
      interaction = { type: "pan", pointerId: event.pointerId, x: event.clientX, y: event.clientY, origin: { ...transform } };
      viewport.classList.add("is-panning");
    }
  }

  function zoomAt(clientX, clientY, nextScale, origin = transform) {
    const rect = viewport.getBoundingClientRect();
    const px = clientX - rect.left;
    const py = clientY - rect.top;
    const worldX = (px - origin.x) / origin.scale;
    const worldY = (py - origin.y) / origin.scale;
    const scale = clampZoom(nextScale);
    transform = {
      scale,
      x: px - worldX * scale,
      y: py - worldY * scale,
    };
    fitMode = null;
    applyTransform(true);
  }

  function onPointerMove(event) {
    if (activePointers.has(event.pointerId)) activePointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (pinch && activePointers.size >= 2) {
      const points = [...activePointers.values()];
      const distance = Math.hypot(points[1].x - points[0].x, points[1].y - points[0].y);
      zoomAt(pinch.center.x, pinch.center.y, pinch.scale * distance / Math.max(1, pinch.distance), pinch.transform);
      return;
    }
    if (!interaction || interaction.pointerId !== event.pointerId) return;
    if (interaction.type === "pan") {
      transform.x = interaction.origin.x + event.clientX - interaction.x;
      transform.y = interaction.origin.y + event.clientY - interaction.y;
      fitMode = null;
      applyTransform();
      return;
    }
    const dx = (event.clientX - interaction.startX) / transform.scale;
    const dy = (event.clientY - interaction.startY) / transform.scale;
    interaction.moved ||= Math.abs(dx) + Math.abs(dy) > 2;
    moveVisual(interaction.entry, interaction.originX + dx, interaction.originY + dy);
  }

  function onPointerEnd(event) {
    activePointers.delete(event.pointerId);
    if (activePointers.size < 2) pinch = null;
    if (!interaction || interaction.pointerId !== event.pointerId) return;
    const completed = interaction;
    interaction = null;
    viewport.classList.remove("is-panning");
    if (completed.type === "card") {
      completed.entry.card.classList.remove("is-dragging");
      if (completed.moved) persistMove(completed.entry);
      else selectShot(store, completed.entry.shot.id);
    }
  }

  function onWheel(event) {
    event.preventDefault();
    const speed = event.ctrlKey ? 0.012 : 0.002;
    zoomAt(event.clientX, event.clientY, transform.scale * Math.exp(-event.deltaY * speed));
  }

  function onViewportKeyDown(event) {
    if (event.target !== viewport) return;
    if (event.key === "+" || event.key === "=") {
      event.preventDefault();
      zoomFromCenter(1.16);
    } else if (event.key === "-" || event.key === "_") {
      event.preventDefault();
      zoomFromCenter(1 / 1.16);
    } else if (event.key.toLowerCase() === "f" || event.key === "0") {
      event.preventDefault();
      fit();
    }
  }

  async function resetLayout() {
    const defaults = defaultNodes(shots, {
      viewportWidth: viewport.clientWidth,
      viewportHeight: viewport.clientHeight,
    });
    const pending = [];
    defaults.forEach((position, index) => {
      const entry = cards.get(String(shots[index].id));
      moveVisual(entry, position.x, position.y);
      pending.push(persistMove(entry));
    });
    fit();
    await Promise.allSettled(pending);
  }

  const zoomOut = () => zoomFromCenter(1 / 1.16);
  const zoomIn = () => zoomFromCenter(1.16);
  viewport.addEventListener("pointerdown", onViewportPointerDown);
  viewport.addEventListener("pointermove", onPointerMove);
  viewport.addEventListener("pointerup", onPointerEnd);
  viewport.addEventListener("pointercancel", onPointerEnd);
  viewport.addEventListener("wheel", onWheel, { passive: false });
  viewport.addEventListener("keydown", onViewportKeyDown);
  const fitOverview = () => fit();
  fitButton.addEventListener("click", fitOverview);
  resetButton.addEventListener("click", resetLayout);
  zoomOutButton.addEventListener("click", zoomOut);
  zoomInButton.addEventListener("click", zoomIn);
  const resizeObserver = new ResizeObserver(() => {
    if (initialized && fitMode) {
      const readable = fitMode === "readable";
      requestAnimationFrame(() => fit({ readable }));
    }
  });
  resizeObserver.observe(viewport);
  const unsubscribeSnapshot = subscribeSlice(store, state => state.snapshot ?? state, render);
  const unsubscribeSelection = subscribeSlice(store, state => state.selection, updateSelection);
  render();

  return {
    destroy() {
      destroyed = true;
      clearTimeout(zoomFeedbackTimer);
      resizeObserver.disconnect();
      unsubscribeSnapshot();
      unsubscribeSelection();
      viewport.removeEventListener("pointerdown", onViewportPointerDown);
      viewport.removeEventListener("pointermove", onPointerMove);
      viewport.removeEventListener("pointerup", onPointerEnd);
      viewport.removeEventListener("pointercancel", onPointerEnd);
      viewport.removeEventListener("wheel", onWheel);
      viewport.removeEventListener("keydown", onViewportKeyDown);
      fitButton.removeEventListener("click", fitOverview);
      resetButton.removeEventListener("click", resetLayout);
      zoomOutButton.removeEventListener("click", zoomOut);
      zoomInButton.removeEventListener("click", zoomIn);
      root.replaceChildren();
    },
  };
}

export default { mount };
