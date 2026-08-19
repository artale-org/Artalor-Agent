const IMAGE_FIELDS = ['thumbnailUrl', 'thumbnail_url', 'imageUrl', 'image_url', 'posterUrl', 'poster', 'url'];
const VIDEO_FIELDS = ['videoUrl', 'video_url', 'url'];
const AUDIO_FIELDS = ['audioUrl', 'audio_url', 'url'];
const SAFE_PROTOCOLS = new Set(['http:', 'https:', 'blob:', 'data:']);

function nonEmpty(value) {
  return typeof value === 'string' && value.trim() ? value.trim() : '';
}

function versionKey(value) {
  if (value === undefined || value === null || value === '') return '';
  return String(value).trim().replace(/^v/i, '');
}

function sourceUrl(value, kind) {
  if (typeof value === 'string') return nonEmpty(value);
  if (!value || typeof value !== 'object' || value.available === false) return '';
  const fields = kind === 'video' ? VIDEO_FIELDS : kind === 'audio' ? AUDIO_FIELDS : IMAGE_FIELDS;
  for (const field of fields) {
    const candidate = nonEmpty(value[field]);
    if (candidate) return candidate;
  }
  return '';
}

function explicitVersions(media) {
  const versions = media?.versions ?? media?.sources ?? media?.variants;
  if (Array.isArray(versions)) return versions;
  if (!versions || typeof versions !== 'object') return [];
  return Object.entries(versions).map(([version, value]) => (
    typeof value === 'string' ? { version, url: value } : { version, ...value }
  ));
}

/**
 * Resolve only URLs explicitly supplied by the snapshot. In particular this
 * never guesses `_v1`/unversioned filenames, which avoids expected 404 probes.
 */
export function resolveMediaSource(media, { kind = 'image', expectedVersion } = {}) {
  if (typeof media === 'string') return safeMediaUrl(media);
  if (!media || typeof media !== 'object' || media.available === false) return '';

  const expected = versionKey(expectedVersion);
  const versions = explicitVersions(media).filter(value => value?.available !== false);
  if (expected) {
    const exact = versions.find(value => versionKey(value.version ?? value.id ?? value.name) === expected);
    const exactUrl = sourceUrl(exact, kind);
    if (exactUrl) return safeMediaUrl(exactUrl);
    if (versionKey(media.version ?? media.currentVersion ?? media.current_version) === expected) {
      const currentUrl = sourceUrl(media, kind);
      if (currentUrl) return safeMediaUrl(currentUrl);
    }
  }

  const currentVersion = versionKey(media.currentVersion ?? media.current_version ?? media.version);
  const current = versions.find(value => value.current === true || value.selected === true)
    ?? versions.find(value => currentVersion && versionKey(value.version ?? value.id ?? value.name) === currentVersion);
  const direct = sourceUrl(current, kind) || sourceUrl(media, kind) || sourceUrl(versions.at(-1), kind);
  return safeMediaUrl(direct);
}

/** Reject executable URL schemes while preserving relative project assets. */
export function safeMediaUrl(value, baseUrl = globalThis.document?.baseURI) {
  const candidate = nonEmpty(value);
  if (!candidate) return '';
  try {
    const parsed = new URL(candidate, baseUrl || 'http://studio.invalid/');
    if (!SAFE_PROTOCOLS.has(parsed.protocol)) return '';
  } catch {
    return '';
  }
  return candidate;
}

/** Configure an image consistently and return an idempotent listener cleanup. */
export function configureImage(image, {
  src,
  fallbackSrc = '',
  alt = '',
  lazy = true,
  decoding = 'async',
  fetchPriority = 'low',
  onError,
} = {}) {
  if (!image) return () => {};
  const primary = safeMediaUrl(src);
  const fallback = safeMediaUrl(fallbackSrc);
  image.alt = String(alt ?? '');
  image.loading = lazy ? 'lazy' : 'eager';
  image.decoding = decoding;
  if ('fetchPriority' in image) image.fetchPriority = fetchPriority;

  let active = true;
  let usedFallback = false;
  const fail = event => {
    if (!active) return;
    if (!usedFallback && fallback && fallback !== primary) {
      usedFallback = true;
      image.src = fallback;
      return;
    }
    onError?.(event, image);
  };
  image.addEventListener?.('error', fail);
  if (primary) image.src = primary;
  else onError?.(null, image);

  return () => {
    if (!active) return;
    active = false;
    image.removeEventListener?.('error', fail);
  };
}

/** Configure lightweight video/audio loading without downloading full media. */
export function configureMediaElement(media, { src, poster = '', preload = 'metadata' } = {}) {
  if (!media) return media;
  media.preload = preload;
  if ('playsInline' in media) media.playsInline = true;
  const source = safeMediaUrl(src);
  const posterUrl = safeMediaUrl(poster);
  if (posterUrl && 'poster' in media) media.poster = posterUrl;
  if (source) media.src = source;
  return media;
}

const ownedObjectUrls = new WeakMap();

/** Create a blob URL whose ownership is tied to a media element or scope. */
export function createOwnedObjectUrl(blob, owner) {
  const url = globalThis.URL?.createObjectURL?.(blob) || '';
  if (url && owner && (typeof owner === 'object' || typeof owner === 'function')) {
    const urls = ownedObjectUrls.get(owner) || new Set();
    urls.add(url);
    ownedObjectUrls.set(owner, urls);
  }
  return url;
}

export function revokeOwnedObjectUrls(owner) {
  const urls = ownedObjectUrls.get(owner);
  if (!urls) return;
  for (const url of urls) globalThis.URL?.revokeObjectURL?.(url);
  urls.clear();
  ownedObjectUrls.delete(owner);
}

/** Stop decoding/network activity and release blob URLs before removing media. */
export function releaseMediaElement(media) {
  if (!media) return;
  try { media.pause?.(); } catch { /* A detached media implementation may throw. */ }
  media.removeAttribute?.('src');
  media.removeAttribute?.('poster');
  media.querySelectorAll?.('source').forEach(source => source.removeAttribute('src'));
  try { media.load?.(); } catch { /* load() is advisory during teardown. */ }
  revokeOwnedObjectUrls(media);
}

/**
 * A small teardown scope for feature mounts. Its signal can be passed to fetch,
 * and all registered listeners, controllers, object URLs, and media are cleaned.
 */
export function createDisposalScope() {
  const rootController = new AbortController();
  const cleanups = new Set();
  const controllers = new Map();
  let disposed = false;

  const add = cleanup => {
    if (typeof cleanup !== 'function') return cleanup;
    if (disposed) cleanup();
    else cleanups.add(cleanup);
    return cleanup;
  };

  const listen = (target, type, listener, options) => {
    target?.addEventListener?.(type, listener, options);
    add(() => target?.removeEventListener?.(type, listener, options));
    return listener;
  };

  const renewController = (key = 'default') => {
    controllers.get(key)?.abort();
    const controller = new AbortController();
    controllers.set(key, controller);
    add(() => controller.abort());
    return controller;
  };

  const ownMedia = media => add(() => releaseMediaElement(media));
  const ownObjectUrl = blob => {
    const url = createOwnedObjectUrl(blob, rootController);
    if (url) add(() => revokeOwnedObjectUrls(rootController));
    return url;
  };

  const dispose = () => {
    if (disposed) return;
    disposed = true;
    rootController.abort();
    for (const cleanup of [...cleanups].reverse()) {
      try { cleanup(); } catch { /* Continue releasing sibling resources. */ }
    }
    cleanups.clear();
    controllers.clear();
  };

  return Object.freeze({
    get disposed() { return disposed; },
    signal: rootController.signal,
    add,
    listen,
    renewController,
    ownMedia,
    ownObjectUrl,
    dispose,
  });
}

/** Return an overscanned index window for fixed-size contact sheets/timelines. */
export function visibleIndexRange({ count, offset = 0, viewport = 0, itemSize, overscan = 2 }) {
  const total = Math.max(0, Math.floor(Number(count) || 0));
  const size = Number(itemSize);
  if (!total || !Number.isFinite(size) || size <= 0) return { start: 0, end: 0 };
  const padding = Math.max(0, Math.floor(Number(overscan) || 0));
  const start = Math.max(0, Math.floor(Math.max(0, Number(offset) || 0) / size) - padding);
  const visibleEnd = Math.ceil((Math.max(0, Number(offset) || 0) + Math.max(0, Number(viewport) || 0)) / size);
  return { start, end: Math.min(total, Math.max(start, visibleEnd + padding)) };
}

/** Subscribe to a state slice so selection-only updates do not rebuild media DOM. */
export function subscribeSlice(store, selector, listener, options = {}) {
  if (typeof store?.subscribe !== 'function') return () => {};
  return store.subscribe(selector, listener, { equalityFn: Object.is, ...options });
}
