import { assertSnapshot, createCommandEnvelope } from './contracts.js';
import { createRequestId } from './utils.js';

export class StudioApiError extends Error {
  constructor(message, options = {}) {
    super(message);
    this.name = 'StudioApiError';
    this.code = options.code || 'STUDIO_API_ERROR';
    this.status = options.status ?? null;
    this.recoverable = options.recoverable ?? true;
    this.requestId = options.requestId || null;
    this.details = options.details ?? null;
    if (options.cause) this.cause = options.cause;
  }
}

function joinUrl(baseUrl, path) {
  if (/^https?:\/\//i.test(path)) return path;
  return `${String(baseUrl || '').replace(/\/$/, '')}/${String(path).replace(/^\//, '')}`;
}

function abortContext(signal, timeoutMs) {
  const controller = new AbortController();
  let timedOut = false;
  const abort = () => controller.abort(signal?.reason);
  if (signal?.aborted) abort();
  else signal?.addEventListener?.('abort', abort, { once: true });
  const timer = timeoutMs > 0 ? setTimeout(() => {
    timedOut = true;
    controller.abort(new Error('Request timed out'));
  }, timeoutMs) : null;
  return {
    signal: controller.signal,
    didTimeout: () => timedOut,
    cleanup() {
      if (timer) clearTimeout(timer);
      signal?.removeEventListener?.('abort', abort);
    },
  };
}

async function readResponse(response) {
  if (response.status === 204) return null;
  const contentType = response.headers?.get?.('content-type') || '';
  const text = await response.text();
  if (!text) return null;
  if (!contentType.includes('json')) {
    throw new StudioApiError('Studio API returned a non-JSON response', {
      status: response.status,
      code: 'INVALID_RESPONSE',
      details: text.slice(0, 500),
    });
  }
  try {
    return JSON.parse(text);
  } catch (cause) {
    throw new StudioApiError('Studio API returned invalid JSON', {
      status: response.status,
      code: 'INVALID_JSON',
      details: text.slice(0, 500),
      cause,
    });
  }
}

function responseError(response, body, requestId) {
  const serverMessage = body?.message || body?.error?.message || body?.error;
  return new StudioApiError(serverMessage || `Studio API request failed (${response.status})`, {
    status: response.status,
    code: body?.code || body?.error?.code || 'HTTP_ERROR',
    recoverable: response.status < 500,
    requestId,
    details: body,
  });
}

/**
 * Create the Studio transport. Supplying a store enables automatic snapshot
 * application, pending state, and recoverable error reporting.
 */
export function createStudioApi({
  baseUrl = '',
  snapshotPath = '/api/studio/snapshot',
  commandsPath = '/api/studio/commands',
  timeoutMs = 15000,
  fetchImpl = globalThis.fetch,
  store = null,
  requestIdFactory = createRequestId,
  defaultHeaders = {},
} = {}) {
  if (typeof fetchImpl !== 'function') throw new TypeError('A fetch implementation is required');

  async function request(path, options = {}) {
    const context = abortContext(options.signal, options.timeoutMs ?? timeoutMs);
    try {
      return await fetchImpl(joinUrl(baseUrl, path), {
        ...options,
        signal: context.signal,
        headers: { Accept: 'application/json', ...defaultHeaders, ...options.headers },
      });
    } catch (cause) {
      if (context.didTimeout()) {
        throw new StudioApiError('Studio API request timed out', { code: 'TIMEOUT', recoverable: true, cause });
      }
      if (context.signal.aborted) {
        throw new StudioApiError('Studio API request was aborted', { code: 'ABORTED', recoverable: true, cause });
      }
      throw new StudioApiError('Studio API request failed', { code: 'NETWORK_ERROR', recoverable: true, cause });
    } finally {
      context.cleanup();
    }
  }

  async function getSnapshot({ signal, apply = true } = {}) {
    const response = await request(snapshotPath, { method: 'GET', cache: 'no-store', signal });
    const body = await readResponse(response);
    if (!response.ok) throw responseError(response, body, null);
    const snapshot = assertSnapshot(body?.snapshot || body);
    if (apply) {
      store?.actions?.replaceSnapshot(snapshot);
      store?.actions?.clearError();
    }
    return snapshot;
  }

  async function command(commandValue, options = {}) {
    const requestId = options.requestId || requestIdFactory('studio-command');
    const expectedRevision = options.expectedRevision ?? store?.getState?.().snapshot?.revision;
    const envelope = createCommandEnvelope({ requestId, expectedRevision, command: commandValue });
    store?.actions?.setCommandPending(true);
    store?.actions?.clearError();

    try {
      const response = await request(commandsPath, {
        method: 'POST',
        cache: 'no-store',
        signal: options.signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(envelope),
      });
      const body = await readResponse(response);

      if (response.status === 409) {
        let refreshed = null;
        let refreshFailure = null;
        try {
          refreshed = await getSnapshot({ signal: options.signal, apply: true });
        } catch (cause) {
          refreshFailure = cause;
        }
        const conflict = new StudioApiError(
          refreshFailure
            ? 'Studio changed elsewhere; refresh failed, so the last snapshot was preserved'
            : 'Studio changed elsewhere; the latest snapshot was loaded',
          {
            status: 409,
            code: 'REVISION_CONFLICT',
            recoverable: true,
            requestId,
            details: { response: body, refreshed, refreshFailure },
          },
        );
        store?.actions?.setRecoverableError(conflict);
        throw conflict;
      }

      if (!response.ok) throw responseError(response, body, requestId);
      if (!body || typeof body !== 'object') {
        throw new StudioApiError('Studio command returned no result', {
          status: response.status,
          code: 'INVALID_COMMAND_RESULT',
          requestId,
        });
      }
      store?.actions?.applyCommandResult(body);
      return body;
    } catch (error) {
      const apiError = error instanceof StudioApiError
        ? error
        : new StudioApiError(error?.message || 'Studio command failed', { requestId, cause: error });
      if (apiError.code !== 'REVISION_CONFLICT') store?.actions?.setRecoverableError(apiError);
      throw apiError;
    } finally {
      store?.actions?.setCommandPending(false);
    }
  }

  return Object.freeze({
    getSnapshot,
    command,
    // Semantic aliases support features that prefer transport-oriented naming.
    postCommand: command,
    sendCommand: command,
  });
}
