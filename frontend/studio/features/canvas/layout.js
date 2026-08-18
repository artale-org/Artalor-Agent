export const CARD_WIDTH = 320;
export const CARD_HEIGHT = 250;
export const CARD_GAP = 24;
export const ROW_GAP = 30;
export const MIN_ZOOM = 0.34;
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
  // Dense productions deliberately use a wider contact sheet. This keeps 40-shot
  // fits near half scale rather than shrinking a narrow stack below readability.
  const densityColumns = count >= 32 ? 8 : count >= 18 ? 7 : count >= 10 ? 5 : balanced;
  return Math.max(2, Math.min(count, 8, Math.max(balanced, densityColumns)));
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
    return {
      ...fallback,
      id: saved.id ?? fallback.id,
      shotId: saved.shotId ?? fallback.shotId,
      x: finite(saved.x, fallback.x),
      y: finite(saved.y, fallback.y),
      // Canvas cards intentionally keep one production contact-sheet size. Legacy
      // snapshots may contain dimensions from the earlier compact-card design.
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

export function fitTransform(nodes, viewportWidth, viewportHeight, padding = 38) {
  const bounds = contentBounds(nodes);
  const availableWidth = Math.max(1, viewportWidth - padding * 2);
  const availableHeight = Math.max(1, viewportHeight - padding * 2);
  const scale = Math.min(
    1.12,
    MAX_ZOOM,
    Math.max(MIN_ZOOM, Math.min(availableWidth / bounds.width, availableHeight / bounds.height)),
  );
  return {
    x: (viewportWidth - bounds.width * scale) / 2 - bounds.x * scale,
    y: (viewportHeight - bounds.height * scale) / 2 - bounds.y * scale,
    scale,
  };
}

export function clampZoom(value) {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, value));
}
