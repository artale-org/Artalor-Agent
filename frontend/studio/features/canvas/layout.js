export const CARD_WIDTH = 264;
export const CARD_HEIGHT = 244;
export const CARD_GAP = 28;
export const MIN_ZOOM = 0.28;
export const MAX_ZOOM = 2.4;

const finite = (value, fallback = 0) =>
  Number.isFinite(Number(value)) ? Number(value) : fallback;

export function defaultNodes(shots, columns = 5) {
  const safeColumns = Math.max(1, columns);
  return shots.map((shot, index) => ({
    id: `shot-${shot.id}`,
    shotId: shot.id,
    x: (index % safeColumns) * (CARD_WIDTH + CARD_GAP),
    y: Math.floor(index / safeColumns) * (CARD_HEIGHT + CARD_GAP),
    width: CARD_WIDTH,
    height: CARD_HEIGHT,
  }));
}

export function resolveNodes(shots, nodes = []) {
  const byShot = new Map(nodes.map((node) => [String(node.shotId), node]));
  const defaults = defaultNodes(shots);

  return defaults.map((fallback) => {
    const saved = byShot.get(String(fallback.shotId));
    if (!saved) return fallback;
    return {
      ...fallback,
      ...saved,
      id: saved.id ?? fallback.id,
      shotId: saved.shotId ?? fallback.shotId,
      x: finite(saved.x, fallback.x),
      y: finite(saved.y, fallback.y),
      width: Math.max(180, finite(saved.width, fallback.width)),
      height: Math.max(180, finite(saved.height, fallback.height)),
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

export function fitTransform(nodes, viewportWidth, viewportHeight, padding = 56) {
  const bounds = contentBounds(nodes);
  const availableWidth = Math.max(1, viewportWidth - padding * 2);
  const availableHeight = Math.max(1, viewportHeight - padding * 2);
  const scale = Math.min(
    1.15,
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
