import {
  CARD_HEIGHT,
  CARD_WIDTH,
  clampZoom,
  defaultNodes,
  fitTransform,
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

export function mount({ root, store, api }) {
  if (!root || !store || !api?.command) throw new Error("Canvas mount requires root, store, and api.command");

  const shell = element("section", "canvas-board");
  shell.setAttribute("aria-label", "Spatial shot board");
  const toolbar = element("header", "canvas-toolbar");
  const titleWrap = element("div", "canvas-toolbar__title");
  titleWrap.append(element("h2", "canvas-toolbar__heading", "Canvas Board"));
  const count = element("span", "canvas-toolbar__count");
  titleWrap.append(count);

  const controls = element("div", "canvas-toolbar__controls");
  const fitButton = element("button", "canvas-button", "Fit content");
  fitButton.type = "button";
  const resetButton = element("button", "canvas-button", "Reset layout");
  resetButton.type = "button";
  const zoomLabel = element("output", "canvas-zoom", "100%");
  zoomLabel.setAttribute("aria-live", "polite");
  controls.append(fitButton, resetButton, zoomLabel);
  toolbar.append(titleWrap, controls);

  const viewport = element("div", "canvas-viewport");
  viewport.tabIndex = 0;
  viewport.setAttribute("aria-label", "Shot canvas. Drag background to pan and use the wheel to zoom.");
  const world = element("div", "canvas-world");
  viewport.append(world);

  const footer = element("footer", "canvas-footer");
  const legend = element("ul", "canvas-legend");
  legend.setAttribute("aria-label", "Shot status legend");
  STATUS_ORDER.forEach((status) => {
    const item = element("li", "canvas-legend__item");
    const dot = element("span", `canvas-status canvas-status--${status}`);
    dot.setAttribute("aria-hidden", "true");
    item.append(dot, document.createTextNode(status[0].toUpperCase() + status.slice(1)));
    legend.append(item);
  });
  footer.append(legend, element("p", "canvas-help", "Drag cards to arrange · Arrow keys nudge · Enter selects"));
  shell.append(toolbar, viewport, footer);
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
  const optimisticPositions = new Map();

  function applyTransform() {
    world.style.transform = `translate(${transform.x}px, ${transform.y}px) scale(${transform.scale})`;
    zoomLabel.value = `${Math.round(transform.scale * 100)}%`;
    zoomLabel.textContent = zoomLabel.value;
  }

  function fit() {
    transform = fitTransform(nodes, viewport.clientWidth, viewport.clientHeight);
    applyTransform();
  }

  function updateSelection() {
    const selection = selectionFrom(store);
    const selectedId = first(selection.shotId, selection.shot?.id, selection.selectedShotId);
    cards.forEach(({ card }, shotId) => {
      const selected = String(shotId) === String(selectedId);
      card.classList.toggle("is-selected", selected);
      card.setAttribute("aria-selected", String(selected));
    });
  }

  function createCard(shot, node, take, index) {
    const status = String(first(shot.status, take?.status, "draft")).toLowerCase();
    const card = element("article", "canvas-card");
    card.dataset.shotId = String(shot.id);
    card.dataset.nodeId = String(node.id);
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
      image.src = url;
      image.alt = "";
      image.loading = "lazy";
      image.decoding = "async";
      image.addEventListener("error", () => {
        image.remove();
        media.classList.add("is-missing");
        media.append(element("span", "canvas-card__placeholder", "Media unavailable"));
      }, { once: true });
      media.append(image);
    } else {
      media.classList.add("is-missing");
      media.append(element("span", "canvas-card__placeholder", "No media yet"));
    }

    const body = element("div", "canvas-card__body");
    const eyebrow = element("div", "canvas-card__eyebrow");
    eyebrow.append(
      element("span", "canvas-card__index", `SHOT ${String(index + 1).padStart(2, "0")}`),
      element("span", `canvas-card__status canvas-card__status--${status}`, status),
    );
    const title = element("h3", "canvas-card__title", first(shot.title, shot.name, `Shot ${index + 1}`));
    const meta = element("div", "canvas-card__meta");
    meta.append(
      element("span", "canvas-card__scene", first(shot.sceneTitle, shot.sceneName, shot.sceneId, "Scene")),
      element("span", "canvas-card__duration", formatDuration(first(shot.duration, take?.duration))),
    );
    body.append(eyebrow, title, meta);
    card.append(media, body);

    card.addEventListener("pointerdown", onCardPointerDown);
    card.addEventListener("keydown", onCardKeyDown);
    return card;
  }

  function render() {
    if (destroyed) return;
    const snapshot = snapshotFrom(store);
    shots = Array.isArray(snapshot.shots) ? snapshot.shots : Object.values(snapshot.shots ?? {});
    const takes = Array.isArray(snapshot.takes) ? snapshot.takes : Object.values(snapshot.takes ?? {});
    const savedNodes = Array.isArray(snapshot.canvas?.nodes)
      ? snapshot.canvas.nodes
      : Object.values(snapshot.canvas?.nodes ?? {});
    nodes = resolveNodes(shots, savedNodes).map((node) => {
      const optimistic = optimisticPositions.get(String(node.id));
      if (!optimistic) return node;
      if (node.x === optimistic.x && node.y === optimistic.y) {
        optimisticPositions.delete(String(node.id));
        return node;
      }
      return { ...node, ...optimistic };
    });
    count.textContent = `${shots.length} shot${shots.length === 1 ? "" : "s"}`;

    const fragment = document.createDocumentFragment();
    cards = new Map();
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
      requestAnimationFrame(fit);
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
    transform = {
      scale: clampZoom(nextScale),
      x: px - worldX * clampZoom(nextScale),
      y: py - worldY * clampZoom(nextScale),
    };
    applyTransform();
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

  async function resetLayout() {
    const defaults = defaultNodes(shots);
    const pending = [];
    defaults.forEach((position, index) => {
      const entry = cards.get(String(shots[index].id));
      moveVisual(entry, position.x, position.y);
      pending.push(persistMove(entry));
    });
    fit();
    await Promise.allSettled(pending);
  }

  viewport.addEventListener("pointerdown", onViewportPointerDown);
  viewport.addEventListener("pointermove", onPointerMove);
  viewport.addEventListener("pointerup", onPointerEnd);
  viewport.addEventListener("pointercancel", onPointerEnd);
  viewport.addEventListener("wheel", onWheel, { passive: false });
  fitButton.addEventListener("click", fit);
  resetButton.addEventListener("click", resetLayout);
  const unsubscribe = store.subscribe?.(render) ?? (() => {});
  render();

  return {
    destroy() {
      destroyed = true;
      unsubscribe();
      viewport.removeEventListener("pointerdown", onViewportPointerDown);
      viewport.removeEventListener("pointermove", onPointerMove);
      viewport.removeEventListener("pointerup", onPointerEnd);
      viewport.removeEventListener("pointercancel", onPointerEnd);
      viewport.removeEventListener("wheel", onWheel);
      fitButton.removeEventListener("click", fit);
      resetButton.removeEventListener("click", resetLayout);
      root.replaceChildren();
    },
  };
}

export default { mount };
