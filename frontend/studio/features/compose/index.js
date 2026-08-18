import {
  activeClipsAtTime,
  buildRuler,
  findClip,
  formatTime,
  moveOperation,
  normalizeComposition,
  pixelsPerSecond,
  timeToX,
  trimOperation,
  visibleClips,
  visibleWindow,
  xToTime,
} from './timeline-model.js';

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = String(text);
  return element;
}

function action(store, name, ...args) {
  const owner = typeof store?.actions?.[name] === 'function' ? store.actions : store;
  const handler = owner?.[name];
  return typeof handler === 'function' ? handler.apply(owner, args) : undefined;
}

function hasAction(store, name) {
  return typeof store?.actions?.[name] === 'function' || typeof store?.[name] === 'function';
}

function snapshotFrom(state) {
  return state?.snapshot || state || null;
}

function selectionFrom(state) {
  return state?.selection || {};
}

function requestId() {
  return globalThis.crypto?.randomUUID?.() || `compose-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export function resolveTaskId(snapshot, location = globalThis.location) {
  const explicit = snapshot?.project?.taskId;
  if (explicit !== undefined && explicit !== null && String(explicit).trim()) return String(explicit).trim();

  const projectId = snapshot?.project?.id ?? snapshot?.project?._id;
  if (projectId !== undefined && projectId !== null && String(projectId).trim()) {
    return String(projectId).trim().replace(/^project:/, '');
  }

  const query = new URLSearchParams(location?.search || '');
  return query.get('task_id') || null;
}

export function dispatchAdapter(store, api, type, payload) {
  const state = store.getState();
  const snapshot = snapshotFrom(state);
  const taskId = resolveTaskId(snapshot);
  if (!taskId || !api?.command) return Promise.reject(new Error('Cannot edit without a project task id and command API'));
  const envelope = {
    requestId: requestId(),
    expectedRevision: snapshot.revision,
    command: { type, payload },
  };
  return Promise.resolve(api.command(taskId, envelope)).then(response => {
    const nextSnapshot = response?.snapshot || response?.data?.snapshot;
    if (nextSnapshot) {
      const applied = action(store, 'replaceSnapshot', nextSnapshot)
        ?? action(store, 'setSnapshot', nextSnapshot)
        ?? action(store, 'hydrate', nextSnapshot);
      void applied;
    }
    return response;
  });
}

function clipLabel(clip, track) {
  return clip.name || clip.label || clip.title || clip.shotId || clip.takeId || `${track.name} clip`;
}

function iconButton(className, label, text) {
  const button = node('button', className, text);
  button.type = 'button';
  button.setAttribute('aria-label', label);
  button.title = label;
  return button;
}

/** Mount the editable Compose workspace. */
export function mount({ root, store, api }) {
  if (!root || !store?.getState || !store?.subscribe) throw new TypeError('Compose requires root and a subscribable store');

  root.classList.add('compose');
  const playerPanel = node('section', 'compose__player-panel');
  const playerFrame = node('div', 'compose__player-frame');
  const video = node('video', 'compose__video');
  video.controls = true;
  video.preload = 'metadata';
  video.playsInline = true;
  const noVideo = node('div', 'compose__video-empty', 'Final video is not available yet. Timeline edits are still available.');
  playerFrame.append(video, noVideo);

  const transport = node('div', 'compose__transport');
  const timeReadout = node('output', 'compose__time', '00:00.00 / 00:00.00');
  timeReadout.setAttribute('aria-live', 'off');
  const zoomWrap = node('label', 'compose__zoom');
  zoomWrap.append(node('span', '', 'Timeline zoom'));
  const zoomInput = document.createElement('input');
  zoomInput.type = 'range';
  zoomInput.min = '0.2';
  zoomInput.max = '8';
  zoomInput.step = '0.1';
  zoomInput.value = '1';
  zoomWrap.append(zoomInput);
  transport.append(timeReadout, zoomWrap);
  playerPanel.append(playerFrame, transport);

  const timeline = node('section', 'compose__timeline');
  const headerCorner = node('div', 'compose__corner', 'Tracks');
  const scroller = node('div', 'compose__scroller');
  scroller.tabIndex = 0;
  scroller.setAttribute('aria-label', 'Composition timeline. Use left and right arrows to change selected clips.');
  const canvas = node('div', 'compose__canvas');
  const ruler = node('div', 'compose__ruler');
  ruler.setAttribute('aria-label', 'Time ruler');
  const tracksHost = node('div', 'compose__tracks');
  const playhead = node('div', 'compose__playhead');
  playhead.setAttribute('aria-hidden', 'true');
  canvas.append(ruler, tracksHost, playhead);
  scroller.append(canvas);
  const headers = node('div', 'compose__headers');
  timeline.append(headerCorner, headers, scroller);
  root.replaceChildren(playerPanel, timeline);

  let state = store.getState();
  let composition = null;
  let renderedRevision = null;
  let zoom = 1;
  let playheadTime = 0;
  let activeIds = new Set();
  let renderFrame = 0;
  let drag = null;
  let destroyed = false;
  let commandPending = false;

  function reportError(error) {
    root.dispatchEvent(new CustomEvent('compose:error', { detail: error }));
  }

  function selectClip(clip) {
    if (!clip) return;
    action(store, 'setWorkspace', 'compose');
    if (hasAction(store, 'selectClip')) action(store, 'selectClip', clip.id);
    else {
      if (clip.shotId) action(store, 'selectShot', clip.shotId);
      if (clip.takeId) action(store, 'selectTake', clip.takeId);
    }
  }

  function dispatch(type, payload) {
    if (commandPending) return Promise.resolve(null);
    commandPending = true;
    root.classList.add('compose--saving');
    return dispatchAdapter(store, api, type, payload)
      .catch(error => {
        reportError(error);
        throw error;
      })
      .finally(() => {
        commandPending = false;
        root.classList.remove('compose--saving');
      });
  }

  function updatePlayhead(time, fromVideo = false) {
    playheadTime = Math.max(0, Math.min(Number(time) || 0, composition?.duration || 0));
    playhead.style.transform = `translateX(${timeToX(playheadTime, zoom)}px)`;
    const duration = Number.isFinite(video.duration) ? video.duration : composition?.duration || 0;
    timeReadout.value = `${formatTime(playheadTime, true)} / ${formatTime(duration, true)}`;
    timeReadout.textContent = timeReadout.value;
    const nextActive = new Set(activeClipsAtTime(composition, playheadTime).map(item => item.clip.id));
    if (nextActive.size !== activeIds.size || [...nextActive].some(id => !activeIds.has(id))) {
      activeIds = nextActive;
      tracksHost.querySelectorAll('.compose-clip').forEach(element => {
        element.classList.toggle('compose-clip--active', activeIds.has(element.dataset.clipId));
      });
    }
    if (!fromVideo && Math.abs(video.currentTime - playheadTime) > 0.03 && Number.isFinite(video.duration)) video.currentTime = playheadTime;
  }

  function seekFromPointer(event) {
    if (event.target.closest('.compose-clip, button, input')) return;
    const rect = canvas.getBoundingClientRect();
    updatePlayhead(xToTime(event.clientX - rect.left, zoom));
  }

  function beginDrag(event, clip, side = null) {
    if (event.button !== 0) return;
    const found = findClip(composition, clip.id);
    if (!found || found.track.locked || commandPending) return;
    event.preventDefault();
    event.stopPropagation();
    selectClip(clip);
    const clipElement = event.currentTarget.closest('.compose-clip');
    drag = {
      pointerId: event.pointerId,
      side,
      clip,
      clipElement,
      originX: event.clientX,
      proposedTime: side === 'right' ? clip.end : clip.start,
    };
    clipElement.classList.add('compose-clip--dragging');
    document.addEventListener('pointermove', onDragMove);
    document.addEventListener('pointerup', finishDrag, { once: true });
    document.addEventListener('pointercancel', cancelDrag, { once: true });
  }

  function onDragMove(event) {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const deltaTime = (event.clientX - drag.originX) / pixelsPerSecond(zoom);
    if (!drag.side) {
      drag.proposedTime = Math.max(0, drag.clip.start + deltaTime);
      drag.clipElement.style.transform = `translateX(${(drag.proposedTime - drag.clip.start) * pixelsPerSecond(zoom)}px)`;
    } else if (drag.side === 'left') {
      drag.proposedTime = drag.clip.start + deltaTime;
      const deltaPixels = Math.max(-drag.clip.sourceIn * pixelsPerSecond(zoom), Math.min(
        drag.clip.duration * pixelsPerSecond(zoom) - 4,
        (drag.proposedTime - drag.clip.start) * pixelsPerSecond(zoom),
      ));
      drag.clipElement.style.left = `${timeToX(drag.clip.start, zoom) + deltaPixels}px`;
      drag.clipElement.style.width = `${Math.max(4, timeToX(drag.clip.duration, zoom) - deltaPixels)}px`;
    } else {
      drag.proposedTime = drag.clip.end + deltaTime;
      drag.clipElement.style.width = `${Math.max(4, (drag.proposedTime - drag.clip.start) * pixelsPerSecond(zoom))}px`;
    }
  }

  function releaseDragListeners() {
    document.removeEventListener('pointermove', onDragMove);
    document.removeEventListener('pointerup', finishDrag);
    document.removeEventListener('pointercancel', cancelDrag);
  }

  function clearDrag() {
    if (!drag) return;
    drag.clipElement.classList.remove('compose-clip--dragging');
    drag.clipElement.style.transform = '';
    drag.clipElement.style.left = `${timeToX(drag.clip.start, zoom)}px`;
    drag.clipElement.style.width = `${Math.max(4, timeToX(drag.clip.duration, zoom))}px`;
    drag = null;
  }

  function cancelDrag() {
    releaseDragListeners();
    clearDrag();
  }

  function finishDrag(event) {
    if (!drag || event.pointerId !== drag.pointerId) return;
    releaseDragListeners();
    const current = drag;
    const threshold = 8 / pixelsPerSecond(zoom);
    const payload = current.side
      ? trimOperation(composition, current.clip.id, current.side, current.proposedTime, threshold)
      : moveOperation(composition, current.clip.id, current.proposedTime, threshold);
    clearDrag();
    if (payload) dispatch(current.side ? 'clip.trim' : 'clip.move', payload).catch(() => {});
  }

  function makeClip(clip, track) {
    const element = node('div', `compose-clip compose-clip--${track.kind}`);
    element.dataset.clipId = clip.id;
    element.dataset.shotId = clip.shotId || '';
    element.tabIndex = selectionFrom(state).clipId === clip.id ? 0 : -1;
    element.setAttribute('role', 'button');
    element.setAttribute('aria-label', `${clipLabel(clip, track)}, ${formatTime(clip.start, true)}, duration ${clip.duration.toFixed(2)} seconds`);
    element.setAttribute('aria-pressed', selectionFrom(state).clipId === clip.id ? 'true' : 'false');
    element.style.left = `${timeToX(clip.start, zoom)}px`;
    element.style.width = `${Math.max(4, timeToX(clip.duration, zoom))}px`;
    element.classList.toggle('compose-clip--selected', selectionFrom(state).clipId === clip.id);
    element.classList.toggle('compose-clip--active', activeIds.has(clip.id));

    const leftHandle = node('span', 'compose-clip__handle compose-clip__handle--left');
    leftHandle.setAttribute('aria-hidden', 'true');
    const content = node('span', 'compose-clip__content');
    content.append(node('strong', 'compose-clip__label', clipLabel(clip, track)));
    content.append(node('small', 'compose-clip__duration', `${clip.duration.toFixed(1)}s`));
    const rightHandle = node('span', 'compose-clip__handle compose-clip__handle--right');
    rightHandle.setAttribute('aria-hidden', 'true');
    element.append(leftHandle, content, rightHandle);

    element.addEventListener('click', event => {
      event.stopPropagation();
      selectClip(clip);
      updateSelection();
    });
    element.addEventListener('dblclick', () => updatePlayhead(clip.start));
    element.addEventListener('pointerdown', event => {
      if (!event.target.closest('.compose-clip__handle')) beginDrag(event, clip);
    });
    leftHandle.addEventListener('pointerdown', event => beginDrag(event, clip, 'left'));
    rightHandle.addEventListener('pointerdown', event => beginDrag(event, clip, 'right'));
    element.addEventListener('keydown', event => onClipKey(event, clip, track));
    return element;
  }

  function onClipKey(event, clip, track) {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      selectClip(clip);
      return;
    }
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const index = track.clips.findIndex(item => item.id === clip.id);
    const nextIndex = event.key === 'Home' ? 0 : event.key === 'End' ? track.clips.length - 1 :
      Math.max(0, Math.min(track.clips.length - 1, index + (event.key === 'ArrowLeft' ? -1 : 1)));
    const next = track.clips[nextIndex];
    selectClip(next);
    scheduleRender();
    requestAnimationFrame(() => {
      [...tracksHost.querySelectorAll('.compose-clip')].find(element => element.dataset.clipId === next.id)?.focus();
    });
  }

  function renderRuler(window) {
    ruler.replaceChildren();
    for (const tick of buildRuler(composition.duration, zoom, window.start, window.end)) {
      const tickNode = node('span', `compose__tick${tick.major ? ' compose__tick--major' : ''}`);
      tickNode.style.left = `${tick.x}px`;
      if (tick.major) tickNode.append(node('span', 'compose__tick-label', formatTime(tick.time)));
      ruler.append(tickNode);
    }
  }

  function renderTracks() {
    if (!composition) return;
    const window = visibleWindow(scroller.scrollLeft, scroller.clientWidth, zoom);
    const width = Math.max(scroller.clientWidth, timeToX(composition.duration, zoom));
    canvas.style.width = `${width}px`;
    renderRuler(window);
    tracksHost.replaceChildren();
    for (const track of composition.tracks) {
      const lane = node('div', `compose__track compose__track--${track.kind}`);
      lane.dataset.trackId = track.id;
      lane.classList.toggle('compose__track--locked', track.locked);
      lane.classList.toggle('compose__track--muted', track.muted);
      for (const clip of visibleClips(track.clips, window.start, window.end)) lane.append(makeClip(clip, track));
      lane.addEventListener('pointerdown', seekFromPointer);
      tracksHost.append(lane);
    }
    updatePlayhead(playheadTime, true);
  }

  function renderHeaders() {
    headers.replaceChildren();
    for (const track of composition?.tracks || []) {
      const header = node('div', `compose-track-header compose-track-header--${track.kind}`);
      const identity = node('span', 'compose-track-header__identity');
      identity.append(node('span', 'compose-track-header__kind', track.kind), node('strong', '', track.name));
      const status = node('span', 'compose-track-header__status');
      const lock = iconButton('compose-track-header__status-button', track.locked ? 'Track locked' : 'Track unlocked', track.locked ? 'Locked' : 'Unlocked');
      lock.disabled = true;
      const mute = iconButton('compose-track-header__status-button', track.muted ? 'Track muted' : 'Track audible', track.muted ? 'Muted' : 'Audible');
      mute.disabled = true;
      status.append(lock, mute);
      header.append(identity, status);
      headers.append(header);
    }
  }

  function updateSelection() {
    const selectedId = selectionFrom(store.getState()).clipId;
    tracksHost.querySelectorAll('.compose-clip').forEach(element => {
      const selected = element.dataset.clipId === selectedId;
      element.classList.toggle('compose-clip--selected', selected);
      element.setAttribute('aria-pressed', String(selected));
      element.tabIndex = selected ? 0 : -1;
    });
  }

  function renderFromState(nextState) {
    state = nextState || store.getState();
    const snapshot = snapshotFrom(state);
    const nextComposition = normalizeComposition(snapshot);
    const revisionKey = `${snapshot?.revision ?? 'none'}:${nextComposition?.id ?? 'none'}`;
    if (!nextComposition) {
      composition = null;
      video.hidden = true;
      noVideo.hidden = false;
      headers.replaceChildren();
      tracksHost.replaceChildren(node('div', 'compose__empty', 'No composition in this snapshot.'));
      ruler.replaceChildren();
      return;
    }
    composition = nextComposition;
    video.hidden = !composition.finalVideoUrl;
    noVideo.hidden = Boolean(composition.finalVideoUrl);
    if (composition.finalVideoUrl && video.getAttribute('src') !== composition.finalVideoUrl) video.src = composition.finalVideoUrl;
    if (renderedRevision !== revisionKey) {
      renderedRevision = revisionKey;
      renderHeaders();
      renderTracks();
    } else updateSelection();
  }

  function scheduleRender() {
    cancelAnimationFrame(renderFrame);
    renderFrame = requestAnimationFrame(() => renderTracks());
  }

  video.addEventListener('timeupdate', () => updatePlayhead(video.currentTime, true));
  video.addEventListener('loadedmetadata', () => updatePlayhead(video.currentTime, true));
  video.addEventListener('durationchange', () => updatePlayhead(video.currentTime, true));
  ruler.addEventListener('pointerdown', seekFromPointer);
  scroller.addEventListener('scroll', () => {
    headers.style.transform = `translateY(${-scroller.scrollTop}px)`;
    scheduleRender();
  }, { passive: true });
  zoomInput.addEventListener('input', () => {
    const rect = scroller.getBoundingClientRect();
    const centerTime = xToTime(scroller.scrollLeft + rect.width / 2, zoom);
    zoom = Number(zoomInput.value);
    renderTracks();
    scroller.scrollLeft = Math.max(0, timeToX(centerTime, zoom) - rect.width / 2);
    scheduleRender();
  });

  const unsubscribe = store.subscribe(next => renderFromState(next?.snapshot ? next : store.getState()));
  renderFromState(state);

  return {
    destroy() {
      if (destroyed) return;
      destroyed = true;
      unsubscribe?.();
      cancelAnimationFrame(renderFrame);
      cancelDrag();
      video.pause();
      video.removeAttribute('src');
      root.replaceChildren();
      root.classList.remove('compose', 'compose--saving');
    },
  };
}

export const mountCompose = mount;
export default mount;
