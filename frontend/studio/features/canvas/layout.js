export const CARD_WIDTH = 320;
export const CARD_HEIGHT = 250;
export const CARD_GAP = 24;
export const ROW_GAP = 30;
export const MIN_ZOOM = 0.2;
export const MAX_ZOOM = 2.4;

const finite = (value, fallback = 0) =>
  Number.isFinite(Number(value)) ? Number(value) : fallback;

function automaticColumns(count, viewportWidth = 0, viewportHeight = 0) {
  if (count <= 1) return 1;
  const width = Math.max(560, finite(viewportWidth, 960));
  const height = Math.max(420, finite(viewportHeight, 640));
  const viewportRatio = width / height;
  const cardRatio = (CARD_WIDTH + CARD_GAP) / (CARD_HEIGHT + ROW_GAP);
  const balanced = Math.round(Math.sqrt((count * viewportRatio) / cardRatio));
  // Dense productions stay close to the viewport's aspect ratio. Seven columns
  // gives a 40-shot contact sheet enough thumbnail width without creating a tall,
  // narrow stack; smaller boards use the genuinely balanced result.
  const densityColumns = count >= 32 ? 7 : count >= 18 ? 6 : count >= 10 ? 5 : balanced;
  return Math.max(2, Math.min(count, 7, Math.max(balanced, densityColumns)));
}

export function defaultNodes(shots, options = {}) {
  const config = typeof options === "number" ? { columns: options } : options;
  const columns = Math.max(
    1,
    finite(
      config.columns,
      automaticColumns(shots.length, config.viewportWidth, config.viewportHeight),
    ),
  );
  return shots.map((shot, index) => ({
    id: `shot-${shot.id}`,
    shotId: shot.id,
    x: (index % columns) * (CARD_WIDTH + CARD_GAP),
    y: Math.floor(index / columns) * (CARD_HEIGHT + ROW_GAP),
    width: CARD_WIDTH,
    height: CARD_HEIGHT,
  }));
}

export function resolveNodes(shots, nodes = [], options = {}) {
  const byShot = new Map(nodes.map((node) => [String(node.shotId), node]));
  const defaults = defaultNodes(shots, options);

  return defaults.map((fallback) => {
    const saved = byShot.get(String(fallback.shotId));
    if (!saved) return fallback;
    // The pre-contact-sheet board stored 320×180 nodes in a four-column strip.
    // Reusing those coordinates with taller cards creates overlaps and tiny fits,
    // so migrate that legacy geometry to the current responsive grid. Positions
    // saved by this Canvas (including deliberate drag arrangements) are preserved.
    const hasCurrentDimensions =
      finite(saved.width, CARD_WIDTH) === CARD_WIDTH &&
      finite(saved.height, CARD_HEIGHT) === CARD_HEIGHT;
    return {
      ...fallback,
      id: saved.id ?? fallback.id,
      shotId: saved.shotId ?? fallback.shotId,
      x: hasCurrentDimensions ? finite(saved.x, fallback.x) : fallback.x,
      y: hasCurrentDimensions ? finite(saved.y, fallback.y) : fallback.y,
      width: CARD_WIDTH,
      height: CARD_HEIGHT,
    };
  });
}

export function contentBounds(nodes) {
  if (!nodes.length) return { x: 0, y: 0, width: CARD_WIDTH, height: CARD_HEIGHT };
  const left = Math.min(...nodes.map((node) => node.x));
  const top = Math.min(...nodes.map((node) => node.y));
  const right = Math.max(...nodes.map((node) => node.x + node.width));
  const bottom = Math.max(...nodes.map((node) => node.y + node.height));
  return { x: left, y: top, width: right - left, height: bottom - top };
}

function fitWithFloor(nodes, viewportWidth, viewportHeight, padding, scaleFloor) {
  const bounds = contentBounds(nodes);
  const availableWidth = Math.max(1, viewportWidth - padding * 2);
  const availableHeight = Math.max(1, viewportHeight - padding * 2);
  const exactFit = Math.min(availableWidth / bounds.width, availableHeight / bounds.height);
  const scale = Math.min(1.12, MAX_ZOOM, Math.max(scaleFloor, exactFit));
  const scaledWidth = bounds.width * scale;
  const scaledHeight = bounds.height * scale;
  return {
    x: (scaledWidth <= availableWidth ? (viewportWidth - scaledWidth) / 2 : padding) - bounds.x * scale,
    y: (scaledHeight <= availableHeight ? (viewportHeight - scaledHeight) / 2 : padding) - bounds.y * scale,
    scale,
  };
}

export function fitTransform(nodes, viewportWidth, viewportHeight, padding = 24) {
  // Explicit Fit is an overview contract: every card must be inside the viewport,
  // even when a compact workspace requires thumbnails below the readable floor.
  return fitWithFloor(nodes, viewportWidth, viewportHeight, padding, MIN_ZOOM);
}

export function readableFitTransform(nodes, viewportWidth, viewportHeight, padding = 24) {
  // Initial dense boards favour legibility and leave the rest reachable by pan or
  // selection-driven navigation. The Fit control can always request a true overview.
  const readableFloor = nodes.length >= 24 ? 0.44 : MIN_ZOOM;
  return fitWithFloor(nodes, viewportWidth, viewportHeight, padding, readableFloor);
}

export function clampZoom(value) {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, value));
}
