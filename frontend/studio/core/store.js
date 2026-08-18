import { assertSnapshot, WORKSPACES } from './contracts.js';
import {
  EMPTY_SELECTION,
  normalizeSelection,
  reconcileSelection,
  selectClipInSnapshot,
  selectShotInSnapshot,
  selectTakeInSnapshot,
} from './selection.js';

const identity = value => value;
const sameSelection = (a, b) => a.projectId === b.projectId
  && a.sceneId === b.sceneId
  && a.shotId === b.shotId
  && a.takeId === b.takeId
  && a.clipId === b.clipId
  && a.workspace === b.workspace;

/** Normalize thrown/API values into the serializable error exposed by state. */
export function toErrorState(error, defaults = {}) {
  if (!error) return null;
  return Object.freeze({
    message: String(error.message || defaults.message || 'Studio request failed'),
    code: error.code || defaults.code || 'STUDIO_ERROR',
    status: Number.isFinite(error.status) ? error.status : (defaults.status ?? null),
    recoverable: error.recoverable ?? defaults.recoverable ?? true,
    requestId: error.requestId || defaults.requestId || null,
    at: error.at || defaults.at || new Date().toISOString(),
  });
}

/**
 * Tiny immutable subscription store. subscribe supports either:
 *   subscribe(listener)
 *   subscribe(selector, listener, { equalityFn, fireImmediately })
 * Every call returns an idempotent cleanup function.
 */
export function createStudioStore(options = {}) {
  let state = Object.freeze({
    snapshot: options.snapshot ? assertSnapshot(options.snapshot) : null,
    selection: Object.freeze(options.snapshot
      ? reconcileSelection(options.snapshot, options.selection)
      : normalizeSelection(options.selection || EMPTY_SELECTION)),
    error: null,
    commandPending: false,
  });
  const subscriptions = new Set();

  function publish(next) {
    if (next === state) return state;
    const previous = state;
    state = Object.freeze(next);
    for (const subscription of [...subscriptions]) {
      const selected = subscription.selector(state);
      if (!subscription.equality(selected, subscription.value)) {
        const oldValue = subscription.value;
        subscription.value = selected;
        subscription.listener(selected, oldValue, state, previous);
      }
    }
    return state;
  }

  function patch(values) {
    return publish({ ...state, ...values });
  }

  function subscribe(selectorOrListener, listenerOrOptions, maybeOptions) {
    const selectorMode = typeof listenerOrOptions === 'function';
    const selector = selectorMode ? selectorOrListener : identity;
    const listener = selectorMode ? listenerOrOptions : selectorOrListener;
    const optionsValue = (selectorMode ? maybeOptions : listenerOrOptions) || {};
    if (typeof selector !== 'function' || typeof listener !== 'function') {
      throw new TypeError('subscribe requires a listener, or selector and listener');
    }
    const subscription = {
      selector,
      listener,
      equality: optionsValue.equalityFn || Object.is,
      value: selector(state),
    };
    subscriptions.add(subscription);
    if (optionsValue.fireImmediately) listener(subscription.value, undefined, state, undefined);
    let active = true;
    return () => {
      if (!active) return;
      active = false;
      subscriptions.delete(subscription);
    };
  }

  function setSelection(nextSelection) {
    const next = state.snapshot
      ? reconcileSelection(state.snapshot, nextSelection)
      : normalizeSelection(nextSelection);
    if (!sameSelection(next, state.selection)) patch({ selection: Object.freeze(next) });
    return state.selection;
  }

  const actions = Object.freeze({
    selectShot(shotId) {
      return setSelection(selectShotInSnapshot(state.snapshot, state.selection, shotId));
    },
    selectTake(takeId) {
      return setSelection(selectTakeInSnapshot(state.snapshot, state.selection, takeId));
    },
    selectClip(clipId) {
      return setSelection(selectClipInSnapshot(state.snapshot, state.selection, clipId));
    },
    setWorkspace(workspace) {
      if (!WORKSPACES.includes(workspace)) throw new RangeError(`Unknown Studio workspace: ${workspace}`);
      return setSelection({ ...state.selection, workspace });
    },
    replaceSnapshot(snapshot, selectionOverride) {
      const validSnapshot = assertSnapshot(snapshot);
      const selection = reconcileSelection(validSnapshot, selectionOverride || state.selection);
      publish({ ...state, snapshot: validSnapshot, selection: Object.freeze(selection), commandPending: false });
      return validSnapshot;
    },
    applyCommandResult(result) {
      if (!result || typeof result !== 'object') throw new TypeError('Command result must be an object');
      const payload = result.result && typeof result.result === 'object' ? result.result : result;
      const snapshot = payload.snapshot || (Object.prototype.hasOwnProperty.call(payload, 'schemaVersion') ? payload : null);
      if (snapshot) {
        actions.replaceSnapshot(snapshot, payload.selection);
      } else if (payload.selection) {
        setSelection({ ...state.selection, ...payload.selection });
      }
      if (payload.error) actions.setRecoverableError(payload.error);
      else if (state.error || state.commandPending) patch({ error: null, commandPending: false });
      return state;
    },
    setCommandPending(commandPending) {
      if (state.commandPending !== Boolean(commandPending)) patch({ commandPending: Boolean(commandPending) });
    },
    setRecoverableError(error) {
      patch({ error: toErrorState(error, { recoverable: true }), commandPending: false });
      return state.error;
    },
    clearError() {
      if (state.error) patch({ error: null });
    },
  });

  return Object.freeze({
    getState: () => state,
    subscribe,
    actions,
    // Action aliases make mount({ store }) integrations concise while retaining
    // the explicit store.actions namespace as the canonical interface.
    ...actions,
  });
}
