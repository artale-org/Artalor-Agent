// Environment-neutral helpers shared by Studio core and feature modules.

let requestSequence = 0;

/** Generate a collision-resistant id while remaining usable in non-DOM Node tests. */
export function createRequestId(prefix = 'studio') {
  const cryptoApi = globalThis.crypto;
  if (cryptoApi?.randomUUID) return `${prefix}-${cryptoApi.randomUUID()}`;
  requestSequence = (requestSequence + 1) % Number.MAX_SAFE_INTEGER;
  const random = Math.random().toString(36).slice(2);
  return `${prefix}-${Date.now().toString(36)}-${requestSequence.toString(36)}-${random}`;
}

/** Convert an unknown value to harmless HTML text for string templates. */
export function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>'"]/g, character => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    "'": '&#39;',
    '"': '&quot;',
  })[character]);
}

/** Set text without parsing markup. Works with HTMLElement and simple test doubles. */
export function setSafeText(node, value) {
  if (!node || !('textContent' in node)) throw new TypeError('A textContent-capable node is required');
  node.textContent = String(value ?? '');
  return node;
}

/** Parse a URL or query string without relying on window. */
export function getQueryParams(input = '') {
  if (input instanceof URLSearchParams) return new URLSearchParams(input);
  const source = String(input || '');
  if (source.startsWith('?')) return new URLSearchParams(source.slice(1));
  try {
    return new URL(source, 'http://studio.local').searchParams;
  } catch {
    return new URLSearchParams(source);
  }
}

/** Resolve the task/project identifier accepted by Studio entry points. */
export function getTaskId(input = globalThis.location?.href ?? '') {
  const params = getQueryParams(input);
  return params.get('taskId') || params.get('task') || params.get('projectId') || params.get('project');
}

/** Read recognized deep-link fields and leave entity validation to the store. */
export function getStudioQuery(input = globalThis.location?.href ?? '') {
  const params = getQueryParams(input);
  return {
    taskId: getTaskId(params),
    sceneId: params.get('sceneId') || null,
    shotId: params.get('shotId') || null,
    takeId: params.get('takeId') || null,
    clipId: params.get('clipId') || null,
    workspace: params.get('workspace') || null,
  };
}

/** Return a URL with supplied query values set; null removes a value. */
export function withQuery(url, values) {
  const result = new URL(String(url), 'http://studio.local');
  for (const [key, value] of Object.entries(values || {})) {
    if (value === null || value === undefined || value === '') result.searchParams.delete(key);
    else result.searchParams.set(key, String(value));
  }
  const isAbsolute = /^[a-z][a-z\d+.-]*:/i.test(String(url));
  return isAbsolute ? result.toString() : `${result.pathname}${result.search}${result.hash}`;
}

/** Stable JSON representation useful for selector keys and deterministic logs. */
export function stableStringify(value) {
  const stack = new WeakSet();
  const normalize = item => {
    if (item === null || typeof item !== 'object') return item;
    if (stack.has(item)) throw new TypeError('Cannot stringify a circular structure');
    stack.add(item);
    let output;
    if (Array.isArray(item)) output = item.map(normalize);
    else {
      output = {};
      for (const key of Object.keys(item).sort()) output[key] = normalize(item[key]);
    }
    stack.delete(item);
    return output;
  };
  return JSON.stringify(normalize(value));
}

/** Format milliseconds as HH:MM:SS.mmm (or MM:SS.mmm below one hour). */
export function formatDuration(milliseconds) {
  const total = Number.isFinite(Number(milliseconds)) ? Math.max(0, Math.round(Number(milliseconds))) : 0;
  const ms = total % 1000;
  const secondsTotal = Math.floor(total / 1000);
  const seconds = secondsTotal % 60;
  const minutesTotal = Math.floor(secondsTotal / 60);
  const minutes = minutesTotal % 60;
  const hours = Math.floor(minutesTotal / 60);
  const clock = `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}.${String(ms).padStart(3, '0')}`;
  return hours ? `${String(hours).padStart(2, '0')}:${clock}` : clock;
}

/** Deterministic UTC timestamp; invalid inputs return an em dash. */
export function formatTimestamp(value) {
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toISOString().replace('T', ' ').replace('.000Z', 'Z');
}
