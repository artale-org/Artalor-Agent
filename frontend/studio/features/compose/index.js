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

const TRACK_META = {
  visual: { icon: 'V', label: 'Video' },
  dialogue: { icon: 'A', label: 'Dialogue' },
  music: { icon: 'M', label: 'Music' },
  caption: { icon: 'CC', label: 'Captions' },
};

function trackMeta(track) {
  return TRACK_META[track.kind] || { icon: '•', label: track.kind || 'Track' };
}

function clipLabel(clip, track) {
  return clip.name || clip.label || clip.title || clip.text || clip.shotId || clip.takeId || `${track.name} clip`;
}

function iconButton(className, label, text) {
  const button = node('button', className, text);
  button.type = 'button';
  button.setAttribute('aria-label', label);
  button.title = label;
  return button;
}

function emptyState(title, description) {
  const empty = node('div', 'compose-empty');
  const icon = node('span', 'compose-empty__icon', '◇');
  icon.setAttribute('aria-hidden', 'true');
  empty.append(icon, node('strong', 'compose-empty__title', title), node('span', 'compose-empty__description', description));
  return empty;
}

function loadingState() {
  const loading = node('div', 'compose-loading');
  loading.setAttribute('aria-label', 'Loading composition');
  for (const width of ['72%', '46%', '84%']) {
    const line = node('span', 'compose-loading__line');
    line.style.width = width;
    loading.append(line);
  }
  return loading;
}

/** Mount the editable Compose workspace. */
export function mount({ root, store, api }) {
  if (!root || !store?.getState || !store?.subscribe) throw new TypeError('Compose requires root and a subscribable store');

  root.classList.add('compose');
  const playerPanel = node('section', 'compose__player-panel');
  const playerFrame = node('div', 'compose__player-frame');
  const viewerBadge = node('span', 'compose__viewer-badge', 'PROGRAM');
  const video = node('video', 'compose__video');
  video.controls = false;
  video.preload = 'metadata';
  video.playsInline = true;
  const noVideo = emptyState('Preview is being assembled', 'You can continue arranging and trimming the sequence below.');
  noVideo.classList.add('compose__video-empty');
  playerFrame.append(viewerBadge, video, noVideo);

  const transport = node('div', 'compose__transport');
  const currentTime = node('output', 'compose__time compose__time--current', '00:00.00');
  currentTime.setAttribute('aria-live', 'off');
  const transportControls = node('div', 'compose__transport-controls');
  const previousButton = iconButton('compose__transport-button', 'Step backward', '‹');
  const playButton = iconButton('compose__play-button', 'Play', '▶');
  const nextButton = iconButton('compose__transport-button', 'Step forward', '›');
  transportControls.append(previousButton, playButton, nextButton);
  const durationTime = node('output', 'compose__time compose__time--duration', '00:00.00');
  transport.append(currentTime, transportControls, durationTime);
  playerPanel.append(playerFrame, transport);

  const timeline = node('section', 'compose__timeline');
  const timelineToolbar = node('div', 'compose__timeline-toolbar');
  const sequenceIdentity = node('div', 'compose__sequence-identity');
  sequenceIdentity.append(node('span', 'compose__sequence-kicker', 'SEQUENCE'), node('strong', 'compose__sequence-name', 'Main timeline'));
  const timelineTools = node('div', 'compose__timeline-tools');
  const snapButton = iconButton('compose__tool-button compose__tool-button--active', 'Toggle snapping', '⌁ Snap');
  snapButton.setAttribute('aria-pressed', 'true');
  const fitButton = iconButton('compose__tool-button', 'Fit sequence to view', 'Fit');
  const zoomWrap = node('label', 'compose__zoom');
  zoomWrap.append(node('span', 'compose__zoom-icon', '−'));
  const zoomInput = document.createElement('input');
  zoomInput.type = 'range';
  zoomInput.min = '0.2';
  zoomInput.max = '8';
  zoomInput.step = '0.1';
  zoomInput.value = '1';
  zoomInput.setAttribute('aria-label', 'Timeline zoom');
  zoomWrap.append(zoomInput, node('span', 'compose__zoom-icon', '+'));
  timelineTools.append(snapButton, fitButton, zoomWrap);
  timelineToolbar.append(sequenceIdentity, timelineTools);

  const headerCorner = node('div', 'compose__corner');
  headerCorner.append(node('span', '', 'TRACKS'), node('small', '', '4 lanes'));
  const scroller = node('div', 'compose__scroller');
  scroller.tabIndex = 0;
  scroller.setAttribute('aria-label', 'Composition timeline. Use left and right arrows to change selected clips.');
  const canvas = node('div', 'compose__canvas');
  const ruler = node('div', 'compose__ruler');
  ruler.setAttribute('aria-label', 'Time ruler');
  const tracksHost = node('div', 'compose__tracks');
  const snapGuide = node('div', 'compose__snap-guide');
  snapGuide.hidden = true;
  snapGuide.append(node('span', 'compose__snap-label', 'SNAP'));
  const playhead = node('div', 'compose__playhead');
  playhead.setAttribute('aria-hidden', 'true');
  canvas.append(ruler, tracksHost, snapGuide, playhead);
  scroller.append(canvas);
  const headers = node('div', 'compose__headers');
  timeline.append(timelineToolbar, headerCorner, headers, scroller);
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
  let snapping = true;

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
    currentTime.value = formatTime(playheadTime, true);
    currentTime.textContent = currentTime.value;
    durationTime.value = formatTime(duration, true);
    durationTime.textContent = durationTime.value;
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

  function showSnapGuide(time) {
    snapGuide.hidden = !Number.isFinite(time);
    if (Number.isFinite(time)) snapGuide.style.transform = `translateX(${timeToX(time, zoom)}px)`;
  }

  function beginDrag(event, clip, side = null) {
    if (event.button !== 0) return;
    const found = findClip(composition, clip.id);
    if (!found || found.track.locked || commandPending) return;
    event.preventDefault();
    event.stopPropagation();
    selectClip(clip);
    updateSelection();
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
    const threshold = snapping ? 8 / pixelsPerSecond(zoom) : 0;
    if (!drag.side) {
      drag.proposedTime = Math.max(0, drag.clip.start + deltaTime);
      const operation = moveOperation(composition, drag.clip.id, drag.proposedTime, threshold);
      const displayTime = operation?.start ?? drag.proposedTime;
      drag.clipElement.style.transform = `translateX(${(displayTime - drag.clip.start) * pixelsPerSecond(zoom)}px)`;
      showSnapGuide(operation && Math.abs(operation.start - drag.proposedTime) > 0.0001 ? operation.start : NaN);
    } else if (drag.side === 'left') {
      drag.proposedTime = drag.clip.start + deltaTime;
      const operation = trimOperation(composition, drag.clip.id, 'left', drag.proposedTime, threshold);
      const displayTime = operation ? drag.clip.start + (operation.sourceIn - drag.clip.sourceIn) : drag.proposedTime;
      const deltaPixels = Math.max(-drag.clip.sourceIn * pixelsPerSecond(zoom), Math.min(
        drag.clip.duration * pixelsPerSecond(zoom) - 4,
        (displayTime - drag.clip.start) * pixelsPerSecond(zoom),
      ));
      drag.clipElement.style.left = `${timeToX(drag.clip.start, zoom) + deltaPixels}px`;
      drag.clipElement.style.width = `${Math.max(4, timeToX(drag.clip.duration, zoom) - deltaPixels)}px`;
      showSnapGuide(Math.abs(displayTime - drag.proposedTime) > 0.0001 ? displayTime : NaN);
    } else {
      drag.proposedTime = drag.clip.end + deltaTime;
      const operation = trimOperation(composition, drag.clip.id, 'right', drag.proposedTime, threshold);
      const displayTime = operation ? drag.clip.start + operation.duration : drag.proposedTime;
      drag.clipElement.style.width = `${Math.max(4, (displayTime - drag.clip.start) * pixelsPerSecond(zoom))}px`;
      showSnapGuide(Math.abs(displayTime - drag.proposedTime) > 0.0001 ? displayTime : NaN);
    }
  }

  function releaseDragListeners() {
    document.removeEventListener('pointermove', onDragMove);
    document.removeEventListener('pointerup', finishDrag);
    document.removeEventListener('pointercancel', cancelDrag);
  }

  function clearDrag() {
    showSnapGuide(NaN);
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
    const threshold = snapping ? 8 / pixelsPerSecond(zoom) : 0;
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
    const selected = selectionFrom(state).clipId === clip.id;
    element.tabIndex = selected ? 0 : -1;
    element.setAttribute('role', 'button');
    element.setAttribute('aria-label', `${clipLabel(clip, track)}, ${formatTime(clip.start, true)}, duration ${clip.duration.toFixed(2)} seconds`);
    element.setAttribute('aria-pressed', selected ? 'true' : 'false');
    element.style.left = `${timeToX(clip.start, zoom)}px`;
    element.style.width = `${Math.max(4, timeToX(clip.duration, zoom))}px`;
    element.classList.toggle('compose-clip--selected', selected);
    element.classList.toggle('compose-clip--active', activeIds.has(clip.id));

    const leftHandle = node('span', 'compose-clip__handle compose-clip__handle--left');
    leftHandle.setAttribute('aria-hidden', 'true');
    const content = node('span', 'compose-clip__content');
    if (clip.thumbnailUrl && track.kind === 'visual') {
      const thumbnail = node('img', 'compose-clip__thumbnail');
      thumbnail.alt = '';
      thumbnail.loading = 'lazy';
      thumbnail.src = clip.thumbnailUrl;
      content.append(thumbnail);
    } else {
      content.append(node('span', 'compose-clip__pattern', trackMeta(track).icon));
    }
    const copy = node('span', 'compose-clip__copy');
    copy.append(node('strong', 'compose-clip__label', clipLabel(clip, track)), node('small', 'compose-clip__duration', `${clip.duration.toFixed(1)}s`));
    content.append(copy);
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
      const meta = trackMeta(track);
      const header = node('div', `compose-track-header compose-track-header--${track.kind}`);
      const icon = node('span', 'compose-track-header__icon', meta.icon);
      icon.setAttribute('aria-hidden', 'true');
      const identity = node('span', 'compose-track-header__identity');
      identity.append(node('strong', '', track.name), node('span', 'compose-track-header__kind', meta.label));
      const status = node('span', 'compose-track-header__status');
      const mute = iconButton(`compose-track-header__status-button${track.muted ? ' is-active' : ''}`, track.muted ? 'Track muted' : 'Track audible', track.muted ? 'M' : '◖');
      mute.disabled = true;
      const lock = iconButton(`compose-track-header__status-button${track.locked ? ' is-active' : ''}`, track.locked ? 'Track locked' : 'Track unlocked', track.locked ? '●' : '○');
      lock.disabled = true;
      status.append(mute, lock);
      header.append(icon, identity, status);
      headers.append(header);
    }
    headerCorner.querySelector('small').textContent = `${composition?.tracks.length || 0} lanes`;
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
      tracksHost.replaceChildren(snapshot ? emptyState('No sequence yet', 'Generate or add shots to begin editing.') : loadingState());
      ruler.replaceChildren();
      return;
    }
    composition = nextComposition;
    sequenceIdentity.querySelector('.compose__sequence-name').textContent = composition.name || composition.title || 'Main timeline';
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

  function fitSequence() {
    if (!composition || !scroller.clientWidth) return;
    zoom = Math.max(0.2, Math.min(8, (scroller.clientWidth - 24) / Math.max(1, composition.duration * pixelsPerSecond(1))));
    zoomInput.value = String(zoom);
    scroller.scrollLeft = 0;
    renderTracks();
  }

  function togglePlayback() {
    if (!composition?.finalVideoUrl) return;
    if (video.paused) video.play().catch(reportError);
    else video.pause();
  }

  function updatePlaybackButton() {
    const playing = !video.paused;
    playButton.textContent = playing ? 'Ⅱ' : '▶';
    playButton.setAttribute('aria-label', playing ? 'Pause' : 'Play');
    playButton.title = playing ? 'Pause' : 'Play';
  }

  video.addEventListener('timeupdate', () => updatePlayhead(video.currentTime, true));
  video.addEventListener('loadedmetadata', () => updatePlayhead(video.currentTime, true));
  video.addEventListener('durationchange', () => updatePlayhead(video.currentTime, true));
  video.addEventListener('play', updatePlaybackButton);
  video.addEventListener('pause', updatePlaybackButton);
  video.addEventListener('ended', updatePlaybackButton);
  playerFrame.addEventListener('dblclick', togglePlayback);
  playButton.addEventListener('click', togglePlayback);
  previousButton.addEventListener('click', () => updatePlayhead(playheadTime - 1 / 24));
  nextButton.addEventListener('click', () => updatePlayhead(playheadTime + 1 / 24));
  ruler.addEventListener('pointerdown', seekFromPointer);
  scroller.addEventListener('scroll', () => {
    headers.style.transform = `translateY(${-scroller.scrollTop}px)`;
    scheduleRender();
  }, { passive: true });
  snapButton.addEventListener('click', () => {
    snapping = !snapping;
    snapButton.classList.toggle('compose__tool-button--active', snapping);
    snapButton.setAttribute('aria-pressed', String(snapping));
  });
  fitButton.addEventListener('click', fitSequence);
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
