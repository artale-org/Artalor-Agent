const TERMINAL_PROGRESS = new Set(['complete', 'completed', 'success', 'succeeded', 'error', 'failed', 'stopped', 'cancelled', 'canceled', 'not_found']);
const WORKSPACES = ['board', 'stage', 'compose'];
const WORKSPACE_COPY = {
  board: { title: 'Board', subtitle: 'Shape the story', announcement: 'Shot board' },
  stage: { title: 'Stage', subtitle: 'Review the cut', announcement: 'Take review' },
  compose: { title: 'Compose', subtitle: 'Finish the edit', announcement: 'Editorial timeline' },
};
const FEATURE_PATHS = {
  board: './features/canvas/index.js',
  stage: './features/stage/index.js',
  compose: './features/compose/index.js',
  copilot: './features/copilot/index.js',
  activity: './features/activity/index.js',
};
const ROOT_IDS = {
  board: ['workspace-board', 'board-mount'],
  stage: ['workspace-stage', 'stage-mount'],
  compose: ['workspace-compose', 'compose-mount'],
  copilot: ['studio-copilot', 'copilot-mount'],
  activity: ['studio-activity', 'activity-mount'],
};
const SHELL_IDS = {
  project: ['studio-project-select', 'project-picker-mount'],
  outline: ['studio-outline', 'navigator-mount'],
  inspector: ['studio-inspector', 'inspector-mount'],
  jobs: ['studio-jobs', 'jobs-mount'],
  loading: ['studio-loading'],
  empty: ['studio-empty'],
  error: ['studio-error', 'error-mount'],
  toast: ['studio-toast', 'toast-mount'],
};
const WORKSPACE_ROOTS = {
  board: ['canvas-mount', 'workspace-board'],
  stage: ['stage-panel', 'workspace-stage'],
  compose: ['compose-panel', 'workspace-compose'],
};

const byId = id => document.getElementById(id);
const firstNode = ids => (Array.isArray(ids) ? ids : [ids]).map(byId).find(Boolean) ?? null;
const shellNode = name => firstNode(SHELL_IDS[name] ?? name);
const workspaceNodes = workspace => {
  const candidates = (WORKSPACE_ROOTS[workspace] ?? []).map(byId).filter(Boolean);
  const mount = firstNode(ROOT_IDS[workspace]);
  const panel = mount?.closest?.('.workspace-panel, [role="tabpanel"]');
  return [...new Set([...candidates, panel, mount].filter(Boolean))];
};
const asList = value => Array.isArray(value) ? value : value && typeof value === 'object' ? Object.values(value) : [];
const entityId = value => value?.id ?? value?.shotId ?? value?.clipId ?? value?.task_id ?? value?.taskId ?? null;
const labelOf = (value, fallback = 'Untitled') => value?.name ?? value?.title ?? value?.label ?? value?.displayName ?? fallback;
const firstValue = (...values) => values.find(value => value !== undefined && value !== null && value !== '');
const sameId = (left, right) => left !== null && left !== undefined && right !== null && right !== undefined && String(left) === String(right);

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = String(text);
  return element;
}

function humanize(value, fallback = '') {
  const clean = String(value ?? '').replace(/^(project|scene|shot|take|clip):/i, '').replace(/[_-]+/g, ' ').trim();
  if (!clean) return fallback;
  return clean.replace(/\b\w/g, character => character.toUpperCase());
}

function formatDuration(value, options = {}) {
  const seconds = Number(value);
  if (!Number.isFinite(seconds) || seconds <= 0) return options.empty ?? '—';
  if (seconds < 60) return `${seconds.toFixed(seconds % 1 ? 1 : 0)}s`;
  const minutes = Math.floor(seconds / 60);
  const remainder = Math.round(seconds % 60);
  return `${minutes}:${String(remainder).padStart(2, '0')}`;
}

function formatDate(value) {
  if (!value) return '';
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return String(value);
  const elapsed = Date.now() - parsed.getTime();
  const days = Math.floor(elapsed / 86400000);
  if (days === 0) return 'Updated today';
  if (days === 1) return 'Updated yesterday';
  if (days < 7) return `Updated ${days} days ago`;
  return `Updated ${parsed.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}`;
}

function workflowLabel(value) {
  const workflow = String(value ?? '').toLowerCase();
  if (workflow === 'ad') return 'Advertisement';
  if (workflow === 'story') return 'Story';
  if (workflow === 'narrative') return 'Narrative';
  return humanize(workflow, 'Production');
}

function setVisible(id, visible) {
  const semantic = id.startsWith('studio-') ? id.slice(7) : null;
  const nodes = [semantic ? shellNode(semantic) : byId(id)].filter(Boolean);
  nodes.forEach(element => {
    element.hidden = !visible;
    element.setAttribute('aria-hidden', String(!visible));
    element.classList.toggle('is-active', visible);
  });
}

function setShellState(state) {
  const shell = document.querySelector('.studio-shell');
  if (shell) shell.dataset.studioState = state;
}

function renderLoading(title = 'Opening production', detail = 'Preparing your shots, takes, and timeline…') {
  const root = shellNode('loading');
  if (!root) return;
  const surface = node('div', 'studio-loading-surface');
  surface.append(node('span', 'eyebrow', 'Artalor Studio'), node('strong', 'studio-loading-title', title), node('span', 'studio-loading-detail', detail));
  const skeleton = node('div', 'studio-loading-skeleton');
  skeleton.setAttribute('aria-hidden', 'true');
  skeleton.append(node('span', 'skeleton skeleton-line'), node('span', 'skeleton skeleton-line is-short'));
  surface.append(skeleton);
  root.replaceChildren(surface);
  setShellState('loading');
  setVisible('studio-loading', true);
}

function showToast(message, tone = 'info', detail = '') {
  const root = shellNode('toast');
  if (!root || !message) return;
  root.hidden = false;
  const toast = node('div', 'toast');
  toast.dataset.tone = tone;
  toast.setAttribute('role', tone === 'error' ? 'alert' : 'status');
  toast.append(node('strong', 'toast-title', message));
  if (detail) toast.append(node('span', 'toast-detail', detail));
  root.append(toast);
  const dismiss = () => {
    toast.classList.add('is-dismissing');
    setTimeout(() => {
      toast.remove();
      if (!root.children.length) root.hidden = true;
    }, 220);
  };
  setTimeout(dismiss, tone === 'error' ? 5600 : 3600);
}

function renderError(message, options = {}) {
  const root = shellNode('error');
  if (root) {
    const surface = node('section', 'global-error');
    surface.dataset.fatal = String(Boolean(options.fatal));
    const copy = node('div', 'global-error-copy');
    copy.append(node('strong', 'global-error-title', options.title || 'We could not open this production'), node('span', 'global-error-detail', message || 'Studio could not load.'));
    surface.append(copy);
    if (typeof options.retry === 'function') {
      const retry = node('button', 'button button-secondary', 'Try again');
      retry.type = 'button';
      retry.addEventListener('click', options.retry, { once: true });
      surface.append(retry);
    }
    root.replaceChildren(surface);
  }
  setShellState('error');
  setVisible('studio-error', true);
  setVisible('studio-loading', false);
}

function clearError() {
  const root = shellNode('error');
  if (root) root.replaceChildren();
  setVisible('studio-error', false);
}

function snapshotFrom(state) {
  return state?.snapshot ?? state?.studio?.snapshot ?? state ?? {};
}

function selectionFrom(state) {
  return state?.selection ?? state?.studio?.selection ?? {};
}

function createStoreAdapter(store) {
  const actions = store?.actions ?? {};
  const invoke = (name, ...args) => {
    const fn = actions[name] ?? store?.[name];
    return typeof fn === 'function' ? fn.apply(actions[name] ? actions : store, args) : undefined;
  };
  return {
    raw: store,
    getState: () => typeof store?.getState === 'function' ? store.getState() : store?.state ?? store ?? {},
    subscribe(listener) {
      if (typeof store?.subscribe !== 'function') return () => {};
      const unsubscribe = store.subscribe(listener);
      return typeof unsubscribe === 'function' ? unsubscribe : () => {};
    },
    invoke,
  };
}

function createApiAdapter(api, store) {
  const request = async (path, options = {}) => {
    const response = await fetch(path, { headers: { Accept: 'application/json', ...options.headers }, ...options });
    const body = await response.json().catch(() => null);
    if (!response.ok) throw new Error(body?.message || body?.error?.message || body?.error || `Request failed (${response.status})`);
    return body;
  };
  return {
    raw: api,
    listProjects: options => typeof api?.listProjects === 'function' ? api.listProjects(options) : request('/api/projects', options),
    getSnapshot: (taskId, options = {}) => typeof api?.getSnapshotForProject === 'function'
      ? api.getSnapshotForProject(taskId, options)
      : request(`/api/studio/projects/${encodeURIComponent(taskId)}/snapshot`, { cache: 'no-store', ...options }),
    getProgress: (taskId, options = {}) => typeof api?.getProgress === 'function'
      ? api.getProgress(taskId, options)
      : request(`/api/progress/${encodeURIComponent(taskId)}`, { cache: 'no-store', ...options }),
    async command(taskId, envelope) {
      if (typeof api?.commandForProject === 'function') return api.commandForProject(taskId, envelope);
      const result = await request(`/api/studio/projects/${encodeURIComponent(taskId)}/commands`, {
        method: 'POST', cache: 'no-store', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(envelope),
      });
      store?.actions?.applyCommandResult?.(result);
      return result;
    },
  };
}

function unwrapSnapshot(result) {
  return result?.snapshot ?? result?.data?.snapshot ?? result?.data ?? result;
}

function canonicalProjectId(snapshot, fallback) {
  return snapshot?.project?.taskId ?? snapshot?.project?.task_id ?? snapshot?.project?.id ?? snapshot?.taskId ?? fallback;
}

function querySelection() {
  const query = new URLSearchParams(location.search);
  return {
    taskId: query.get('task_id') || query.get('taskId') || query.get('task') || query.get('project'),
    workspace: query.get('workspace'),
    shotId: query.get('shot_id') || query.get('shotId'),
    takeId: query.get('take_id') || query.get('takeId'),
    clipId: query.get('clip_id') || query.get('clipId'),
  };
}

function updateLocation(taskId) {
  const url = new URL(location.href);
  if (taskId) url.searchParams.set('task_id', taskId);
  else url.searchParams.delete('task_id');
  history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
}

function recentIds() {
  try {
    const ids = JSON.parse(localStorage.getItem('artalor.studio.recent') || '[]');
    return Array.isArray(ids) ? ids.map(String) : [];
  } catch {
    return [];
  }
}

function rememberProject(taskId) {
  if (!taskId) return;
  try {
    const next = [String(taskId), ...recentIds().filter(id => id !== String(taskId))].slice(0, 6);
    localStorage.setItem('artalor.studio.recent', JSON.stringify(next));
  } catch { /* Storage may be disabled. */ }
}

function projectTitle(project) {
  const id = entityId(project);
  const taskId = project?.taskId ?? project?.task_id;
  const supplied = labelOf(project, '');
  if (supplied && !sameId(supplied, id) && !sameId(supplied, taskId) && !String(id ?? '').endsWith(`:${supplied}`)) return supplied;
  return humanize(firstValue(taskId, supplied, id), 'Untitled production');
}

function renderProjectPicker(root, projects, onSelect) {
  if (!root) return { destroy() {}, setCurrent() {}, setBusy() {} };
  const normalized = projects.map(project => ({ ...project, _id: String(entityId(project) ?? '') })).filter(project => project._id);
  let currentId = '';
  let busy = false;
  let open = false;

  const trigger = node('button', 'project-picker studio-project-trigger');
  trigger.type = 'button';
  trigger.setAttribute('aria-haspopup', 'dialog');
  trigger.setAttribute('aria-expanded', 'false');
  const avatar = node('span', 'project-avatar', 'P');
  avatar.setAttribute('aria-hidden', 'true');
  const breadcrumb = node('span', 'breadcrumb');
  const parent = node('span', 'breadcrumb-parent', 'Projects');
  const separator = node('span', 'studio-project-separator', '›');
  separator.setAttribute('aria-hidden', 'true');
  const current = node('strong', 'studio-project-current', 'Choose a production');
  breadcrumb.append(parent, separator, current);
  const chevron = node('span', 'chevron studio-project-chevron', '⌄');
  chevron.setAttribute('aria-hidden', 'true');
  trigger.append(avatar, breadcrumb, chevron);

  const menu = node('section', 'studio-project-menu');
  menu.hidden = true;
  menu.setAttribute('role', 'dialog');
  menu.setAttribute('aria-label', 'Choose a production');
  const menuHeader = node('header', 'studio-project-menu-header');
  const menuTitle = node('div', 'studio-project-menu-title');
  menuTitle.append(node('span', 'eyebrow', 'Productions'), node('strong', '', 'Open a project'));
  const count = node('span', 'studio-project-count', `${normalized.length} total`);
  menuHeader.append(menuTitle, count);
  const searchWrap = node('label', 'studio-project-search-wrap');
  searchWrap.append(node('span', 'sr-only', 'Search projects'));
  const search = node('input', 'studio-project-search');
  search.type = 'search';
  search.placeholder = 'Search title, type, or task ID';
  search.autocomplete = 'off';
  searchWrap.append(search);
  const results = node('div', 'studio-project-results');
  menu.append(menuHeader, searchWrap, results);
  root.replaceChildren(trigger, menu);

  const matchesSearch = project => {
    const term = search.value.trim().toLowerCase();
    return !term || [projectTitle(project), project._id, project.description, project.workflow_type, project.workflowType]
      .filter(Boolean).join(' ').toLowerCase().includes(term);
  };

  const projectButton = (project, recent) => {
    const button = node('button', 'studio-project-option');
    button.type = 'button';
    button.dataset.projectId = project._id;
    button.setAttribute('aria-current', String(project._id === currentId));
    const media = node('span', 'studio-project-option-media');
    const thumbnailUrl = firstValue(project.thumbnail, project.thumbnailUrl, project.thumbnail_url);
    if (thumbnailUrl) {
      const image = node('img', 'studio-project-option-image');
      image.src = thumbnailUrl;
      image.alt = '';
      image.loading = 'lazy';
      image.addEventListener('error', () => media.replaceChildren(node('span', 'studio-project-option-fallback', projectTitle(project).slice(0, 1).toUpperCase() || 'P')), { once: true });
      media.append(image);
    } else {
      media.append(node('span', 'studio-project-option-fallback', projectTitle(project).slice(0, 1).toUpperCase() || 'P'));
    }
    const copy = node('span', 'studio-project-option-copy');
    copy.append(node('strong', '', projectTitle(project)));
    const metadata = [workflowLabel(firstValue(project.workflowType, project.workflow_type)), project.asset_count !== undefined ? `${project.asset_count} assets` : '', formatDate(firstValue(project.modifiedAt, project.modified))].filter(Boolean).join(' · ');
    copy.append(node('small', '', metadata));
    if (project.description) copy.append(node('span', 'studio-project-option-description', project.description));
    const state = node('span', 'studio-project-option-state', recent ? 'Recent' : humanize(project.status, 'Project'));
    button.append(media, copy, state);
    button.addEventListener('click', () => {
      if (busy || project._id === currentId) {
        closeMenu();
        return;
      }
      closeMenu();
      onSelect(project._id);
    });
    return button;
  };

  const renderResults = () => {
    const recents = recentIds();
    const recentSet = new Set(recents);
    const filtered = normalized.filter(matchesSearch);
    const ordered = [...filtered].sort((left, right) => {
      const leftIndex = recents.indexOf(left._id);
      const rightIndex = recents.indexOf(right._id);
      if (leftIndex >= 0 || rightIndex >= 0) return (leftIndex < 0 ? 999 : leftIndex) - (rightIndex < 0 ? 999 : rightIndex);
      return String(firstValue(right.modifiedAt, right.modified, '')).localeCompare(String(firstValue(left.modifiedAt, left.modified, '')));
    });
    results.replaceChildren();
    if (!ordered.length) {
      const empty = node('div', 'empty-state studio-project-empty');
      empty.append(node('span', 'empty-state-icon', '⌕'), node('strong', '', 'No matching productions'), node('span', '', 'Try a title, workflow, or task ID.'));
      results.append(empty);
      return;
    }
    const recentProjects = ordered.filter(project => recentSet.has(project._id));
    const otherProjects = ordered.filter(project => !recentSet.has(project._id));
    const appendGroup = (title, group) => {
      if (!group.length) return;
      const section = node('section', 'studio-project-group');
      section.append(node('h3', 'studio-project-group-title', title));
      const list = node('div', 'studio-project-list');
      group.forEach(project => list.append(projectButton(project, recentSet.has(project._id))));
      section.append(list);
      results.append(section);
    };
    appendGroup('Recent', recentProjects);
    appendGroup(recentProjects.length ? 'All productions' : 'Productions', otherProjects);
  };

  function closeMenu() {
    open = false;
    menu.hidden = true;
    trigger.setAttribute('aria-expanded', 'false');
    trigger.classList.remove('is-open');
  }

  function openMenu() {
    if (busy) return;
    open = true;
    menu.hidden = false;
    trigger.setAttribute('aria-expanded', 'true');
    trigger.classList.add('is-open');
    renderResults();
    requestAnimationFrame(() => search.focus());
  }

  const toggleMenu = event => {
    event.stopPropagation();
    if (open) closeMenu(); else openMenu();
  };
  const handleOutside = event => {
    if (open && !root.contains(event.target)) closeMenu();
  };
  const handleKeydown = event => {
    if (event.key === 'Escape' && open) {
      closeMenu();
      trigger.focus();
    }
  };
  trigger.addEventListener('click', toggleMenu);
  search.addEventListener('input', renderResults);
  document.addEventListener('click', handleOutside);
  document.addEventListener('keydown', handleKeydown);
  renderResults();

  return {
    setCurrent(projectOrId) {
      const id = typeof projectOrId === 'object' ? canonicalProjectId({ project: projectOrId }, entityId(projectOrId)) : projectOrId;
      currentId = String(id ?? '');
      const listed = normalized.find(project => project._id === currentId);
      const source = typeof projectOrId === 'object' ? projectOrId : listed;
      const title = source ? projectTitle(source) : humanize(currentId, 'Choose a production');
      current.textContent = title;
      avatar.textContent = title.slice(0, 1).toUpperCase() || 'P';
      trigger.setAttribute('aria-label', `${title}. Choose another production`);
      renderResults();
    },
    setBusy(value) {
      busy = Boolean(value);
      trigger.disabled = busy;
      trigger.setAttribute('aria-busy', String(busy));
      if (busy) closeMenu();
    },
    destroy() {
      trigger.removeEventListener('click', toggleMenu);
      search.removeEventListener('input', renderResults);
      document.removeEventListener('click', handleOutside);
      document.removeEventListener('keydown', handleKeydown);
    },
  };
}

function activeTakeForShot(shot, takes) {
  const shotTakes = takes.filter(take => sameId(take.shotId ?? take.shot_id, entityId(shot)));
  const activeIds = shot.activeTakeIds ?? shot.active_take_ids ?? {};
  const roles = ['image_first', 'video', 'image_last'];
  for (const role of roles) {
    const activeId = activeIds[role];
    const exact = shotTakes.find(take => sameId(entityId(take), activeId) && take.available !== false);
    if (exact) return exact;
    const current = shotTakes.find(take => take.role === role && take.available !== false && (take.current || take.selected || take.isCurrent));
    if (current) return current;
    const available = shotTakes.find(take => take.role === role && take.available !== false);
    if (available) return available;
  }
  return null;
}

function shotStatus(shot, take) {
  const explicit = firstValue(shot.status, take?.status);
  if (explicit) return humanize(explicit);
  const availability = shot.availability ?? {};
  if (availability.video || (take?.kind === 'video' && take.available !== false)) return 'Ready';
  if (availability.image_first || availability.imageFirst || take?.available) return 'In progress';
  return 'Draft';
}

function renderOutline(root, state, selectEntity) {
  if (!root) return;
  const snapshot = snapshotFrom(state);
  const selection = selectionFrom(state);
  const scenes = asList(snapshot.scenes).sort((left, right) => Number(left.index ?? 0) - Number(right.index ?? 0));
  const shots = asList(snapshot.shots).sort((left, right) => Number(left.index ?? 0) - Number(right.index ?? 0));
  const takes = asList(snapshot.takes);
  const totalDuration = shots.reduce((sum, shot) => sum + (Number(shot.duration) || 0), 0);
  const fragment = document.createDocumentFragment();

  const header = node('header', 'studio-outline-header');
  const headerCopy = node('div', 'studio-outline-title');
  headerCopy.append(node('span', 'eyebrow', 'Outline'), node('strong', '', `${shots.length} shot${shots.length === 1 ? '' : 's'}`));
  header.append(headerCopy, node('span', 'studio-outline-runtime', formatDuration(totalDuration, { empty: 'No runtime' })));
  fragment.append(header);

  const sceneGroups = scenes.map(scene => ({
    scene,
    shots: shots.filter(shot => sameId(shot.sceneId ?? shot.scene_id, entityId(scene)) || asList(scene.shotIds ?? scene.shot_ids).some(id => sameId(id, entityId(shot)))),
  }));
  const groupedIds = new Set(sceneGroups.flatMap(group => group.shots.map(shot => String(entityId(shot)))));
  const ungrouped = shots.filter(shot => !groupedIds.has(String(entityId(shot))));
  if (ungrouped.length || !sceneGroups.length) sceneGroups.push({ scene: null, shots: ungrouped.length ? ungrouped : shots });

  const sequence = node('div', 'studio-outline-sequence');
  sceneGroups.forEach((group, sceneIndex) => {
    if (!group.shots.length && sceneGroups.length > 1) return;
    const section = node('section', 'outline-scene');
    section.dataset.sceneId = String(entityId(group.scene) ?? 'ungrouped');
    const sceneDuration = group.shots.reduce((sum, shot) => sum + (Number(shot.duration) || 0), 0);
    const sceneHeading = node('header', 'outline-scene-heading navigator-section-label');
    const sceneIdentity = node('span', 'outline-scene-identity');
    sceneIdentity.append(node('span', 'scene-index', String(sceneIndex + 1).padStart(2, '0')), node('strong', '', group.scene ? labelOf(group.scene, `Scene ${sceneIndex + 1}`) : (scenes.length ? 'Additional shots' : 'Sequence')));
    sceneHeading.append(sceneIdentity, node('span', 'outline-scene-meta', `${group.shots.length} · ${formatDuration(sceneDuration)}`));
    section.append(sceneHeading);

    const list = node('ol', 'scene-list studio-shot-list');
    group.shots.forEach((shot, index) => {
      const id = entityId(shot);
      if (!id) return;
      const take = activeTakeForShot(shot, takes);
      const item = node('li', 'scene-item studio-shot-item');
      const selected = sameId(selection.shotId ?? selection.shot_id, id);
      item.classList.toggle('is-active', selected);
      const button = node('button', 'studio-shot-button');
      button.type = 'button';
      button.dataset.entityKind = 'shot';
      button.dataset.entityId = String(id);
      button.setAttribute('aria-current', String(selected));
      button.setAttribute('aria-label', `Shot ${index + 1}, ${labelOf(shot, 'Untitled shot')}`);

      const thumbnail = node('span', 'studio-shot-thumbnail');
      const mediaUrl = firstValue(take?.thumbnailUrl, take?.thumbnail_url, take?.imageUrl, take?.image_url, take?.posterUrl, take?.kind === 'image' ? take?.url : null, shot.thumbnailUrl, shot.thumbnail_url);
      if (mediaUrl) {
        const image = node('img', 'studio-shot-thumbnail-image');
        image.src = mediaUrl;
        image.alt = '';
        image.width = 48;
        image.height = 30;
        image.loading = 'lazy';
        image.decoding = 'async';
        image.addEventListener('error', () => thumbnail.replaceChildren(node('span', 'studio-shot-thumbnail-fallback', String(index + 1).padStart(2, '0'))), { once: true });
        thumbnail.append(image);
      } else {
        thumbnail.append(node('span', 'studio-shot-thumbnail-fallback', String(index + 1).padStart(2, '0')));
      }
      const copy = node('span', 'studio-shot-copy');
      copy.append(node('strong', '', labelOf(shot, `Shot ${index + 1}`)));
      const descriptor = firstValue(shot.shotType, shot.shot_type, shot.cameraMovement, shot.camera_movement);
      copy.append(node('small', '', [descriptor ? humanize(descriptor) : `Shot ${String(index + 1).padStart(2, '0')}`, formatDuration(shot.duration)].filter(Boolean).join(' · ')));
      const status = node('span', 'scene-status studio-shot-status', shotStatus(shot, take));
      status.dataset.status = shotStatus(shot, take).toLowerCase().replace(/\s+/g, '-');
      button.append(thumbnail, copy, status);
      item.append(button);
      list.append(item);
    });
    section.append(list);
    sequence.append(section);
  });

  if (!shots.length) {
    const empty = node('div', 'empty-state studio-outline-empty');
    empty.append(node('span', 'empty-state-icon', '+'), node('strong', '', 'No shots in this production'), node('span', '', 'Your generated shots will appear here.'));
    fragment.append(empty);
  } else {
    fragment.append(sequence);
  }
  root.replaceChildren(fragment);
  root.onclick = event => {
    const button = event.target.closest('[data-entity-kind][data-entity-id]');
    if (button) selectEntity(button.dataset.entityKind, button.dataset.entityId);
  };
}

function flattenClips(snapshot) {
  return asList(snapshot.compositions ?? snapshot.clips).flatMap(value => {
    if (value?.tracks) return asList(value.tracks).flatMap(track => asList(track.clips));
    return value?.clips ? asList(value.clips) : [value];
  });
}

function updateInspectorHeading(kind, title) {
  const panel = shellNode('inspector')?.closest?.('.inspector');
  const heading = panel?.querySelector('.panel-heading');
  const eyebrow = heading?.querySelector('.eyebrow');
  const titleNode = heading?.querySelector('h2');
  if (eyebrow) eyebrow.textContent = kind === 'project' ? 'Production' : `Selected ${kind}`;
  if (titleNode) titleNode.textContent = title;
}

function mediaForEntity(entity, kind, snapshot) {
  if (!entity) return null;
  if (kind === 'shot') return activeTakeForShot(entity, asList(snapshot.takes));
  if (kind === 'take') return entity;
  return null;
}

function appendProperty(section, label, value) {
  if (value === undefined || value === null || value === '') return;
  const row = node('div', 'property-row');
  row.append(node('span', '', label), node('strong', '', value));
  section.append(row);
}

function renderInspector(root, state) {
  if (!root) return;
  const snapshot = snapshotFrom(state);
  const selection = selectionFrom(state);
  const collections = {
    shot: asList(snapshot.shots),
    clip: flattenClips(snapshot),
    take: asList(snapshot.takes),
    scene: asList(snapshot.scenes),
  };
  let selected = null;
  let kind = 'project';
  for (const candidate of ['shot', 'clip', 'take', 'scene']) {
    const id = selection[`${candidate}Id`] ?? selection[`${candidate}_id`];
    selected = collections[candidate].find(item => sameId(entityId(item), id));
    if (selected) {
      kind = candidate;
      break;
    }
  }
  selected ??= snapshot.project;
  if (!selected) {
    updateInspectorHeading('project', 'Nothing selected');
    const empty = node('div', 'empty-state studio-inspector-empty');
    empty.append(node('span', 'empty-state-icon', '·'), node('strong', '', 'Select a shot'), node('span', '', 'Direction and readiness will appear here.'));
    root.replaceChildren(empty);
    return;
  }

  const title = kind === 'project' ? projectTitle(selected) : labelOf(selected, humanize(entityId(selected), `Untitled ${kind}`));
  updateInspectorHeading(kind, title);
  const fragment = document.createDocumentFragment();
  const media = mediaForEntity(selected, kind, snapshot);
  const mediaUrl = firstValue(media?.thumbnailUrl, media?.thumbnail_url, media?.imageUrl, media?.image_url, media?.posterUrl, media?.kind === 'image' ? media?.url : null, selected.thumbnailUrl, selected.thumbnail_url);
  if (mediaUrl) {
    const preview = node('div', 'inspector-preview studio-inspector-preview');
    const image = node('img', 'studio-inspector-preview-image');
    image.src = mediaUrl;
    image.alt = '';
    image.addEventListener('error', () => preview.remove(), { once: true });
    preview.append(image);
    if (kind === 'shot') preview.append(node('span', '', formatDuration(selected.duration)));
    fragment.append(preview);
  }

  const summary = firstValue(selected.summary, selected.description, selected.narration, kind === 'project' ? selected.description : '');
  if (summary) {
    const direction = node('section', 'inspector-section studio-inspector-summary');
    const heading = node('div', 'section-heading');
    heading.append(node('strong', '', kind === 'shot' ? 'Direction' : 'Overview'));
    direction.append(heading, node('p', 'field-placeholder studio-inspector-description', summary));
    if (kind === 'shot' && selected.narration && selected.narration !== summary) {
      const narrationLabel = node('span', 'studio-inspector-note-label', 'Narration');
      direction.append(narrationLabel, node('p', 'studio-inspector-note', selected.narration));
    }
    fragment.append(direction);
  }

  const details = node('section', 'inspector-section studio-inspector-facts');
  const detailsHeading = node('div', 'section-heading');
  detailsHeading.append(node('strong', '', kind === 'project' ? 'Production summary' : 'At a glance'));
  details.append(detailsHeading);
  if (kind === 'shot') {
    appendProperty(details, 'Status', shotStatus(selected, media));
    appendProperty(details, 'Duration', formatDuration(selected.duration));
    appendProperty(details, 'Framing', humanize(firstValue(selected.shotType, selected.shot_type), 'Not set'));
    appendProperty(details, 'Camera', humanize(firstValue(selected.cameraMovement, selected.camera_movement), 'Not set'));
    appendProperty(details, 'Transition', humanize(selected.transition, 'Cut'));
    const availability = selected.availability ?? {};
    const readyAssets = Object.values(availability).filter(Boolean).length;
    appendProperty(details, 'Assets', `${readyAssets} of ${Math.max(4, Object.keys(availability).length)} ready`);
  } else if (kind === 'project') {
    const shots = asList(snapshot.shots);
    appendProperty(details, 'Format', workflowLabel(firstValue(selected.workflowType, selected.workflow_type)));
    appendProperty(details, 'Status', humanize(selected.status, 'Draft'));
    appendProperty(details, 'Shots', String(shots.length));
    appendProperty(details, 'Runtime', formatDuration(shots.reduce((sum, shot) => sum + (Number(shot.duration) || 0), 0)));
    appendProperty(details, 'Updated', formatDate(firstValue(selected.modifiedAt, selected.modified_at)) || 'This session');
  } else if (kind === 'clip') {
    appendProperty(details, 'Track', humanize(firstValue(selected.trackType, selected.track, selected.kind), 'Editorial'));
    appendProperty(details, 'Starts', formatDuration(selected.start));
    appendProperty(details, 'Duration', formatDuration(selected.duration));
  } else if (kind === 'take') {
    appendProperty(details, 'Media', humanize(firstValue(selected.role, selected.kind), 'Take'));
    appendProperty(details, 'Version', selected.version !== undefined ? `v${selected.version}` : 'Current');
    appendProperty(details, 'Availability', selected.available === false ? 'Unavailable' : 'Ready');
  } else {
    const sceneShots = asList(snapshot.shots).filter(shot => sameId(shot.sceneId ?? shot.scene_id, entityId(selected)));
    appendProperty(details, 'Shots', String(sceneShots.length));
    appendProperty(details, 'Runtime', formatDuration(sceneShots.reduce((sum, shot) => sum + (Number(shot.duration) || 0), 0)));
  }
  fragment.append(details);
  root.replaceChildren(fragment);
}

function renderWorkspaceChrome(state) {
  const active = selectionFrom(state).workspace ?? state.workspace ?? 'board';
  document.querySelectorAll('button[data-workspace], button[data-mode]').forEach(button => {
    const value = button.dataset.workspace ?? button.dataset.mode;
    if (!WORKSPACES.includes(value)) return;
    const copy = WORKSPACE_COPY[value];
    if (!button.dataset.studioLabelled) {
      const title = node('span', 'mode-tab-title', copy.title);
      const subtitle = node('small', 'mode-tab-subtitle', copy.subtitle);
      button.replaceChildren(title, subtitle);
      button.dataset.studioLabelled = 'true';
      button.setAttribute('aria-label', `${copy.title}: ${copy.subtitle}`);
    }
    const selected = value === active;
    button.setAttribute('aria-pressed', String(selected));
    button.setAttribute('aria-selected', String(selected));
    button.classList.toggle('is-active', selected);
  });
  const workspace = document.querySelector('.workspace');
  if (workspace) {
    workspace.dataset.activeWorkspace = active;
    workspace.setAttribute('aria-label', WORKSPACE_COPY[active]?.announcement ?? 'Studio workspace');
  }
  switchWorkspace(active);
}

function switchWorkspace(active) {
  switchWorkspace.timers ??= new Map();
  WORKSPACES.forEach(workspace => {
    const visible = workspace === active;
    workspaceNodes(workspace).forEach(element => {
      clearTimeout(switchWorkspace.timers.get(element));
      if (visible) {
        element.hidden = false;
        element.setAttribute('aria-hidden', 'false');
        requestAnimationFrame(() => element.classList.add('is-active'));
      } else {
        element.classList.remove('is-active');
        element.setAttribute('aria-hidden', 'true');
        const timer = setTimeout(() => {
          if (!element.classList.contains('is-active')) element.hidden = true;
        }, 240);
        switchWorkspace.timers.set(element, timer);
      }
    });
  });
}

async function importOptional(path) {
  try {
    return await import(path);
  } catch {
    return null;
  }
}

async function startStudio() {
  if (startStudio.started) return;
  startStudio.started = true;
  renderLoading('Starting Studio', 'Connecting to your production library…');
  clearError();
  setVisible('studio-empty', false);

  const [storeModule, apiModule] = await Promise.all([
    importOptional('./core/store.js'),
    importOptional('./core/api.js'),
  ]);
  const createStore = storeModule?.createStudioStore ?? storeModule?.createStore;
  const createApi = apiModule?.createStudioApi ?? apiModule?.createApi;
  if (!createStore || !createApi) {
    renderError('Required Studio modules did not finish loading.', {
      fatal: true,
      title: 'Studio is unavailable',
      retry: () => location.reload(),
    });
    return;
  }

  const store = createStore();
  const api = createApi({ baseUrl: '', store });
  const storeAdapter = createStoreAdapter(store);
  const apiAdapter = createApiAdapter(api, store);
  const featureApi = Object.freeze({
    getSnapshot: taskId => apiAdapter.getSnapshot(taskId),
    command: (taskId, envelope) => apiAdapter.command(taskId, envelope),
    getProgress: taskId => apiAdapter.getProgress(taskId),
  });
  let projectGeneration = 0;
  let pollTimer = null;
  let loadController = null;
  let picker = { destroy() {}, setCurrent() {}, setBusy() {} };
  let featureDestroyers = [];
  let projectUnsubscribe = () => {};
  let activeTaskId = '';

  const selectEntity = (kind, id) => {
    const method = `select${kind[0].toUpperCase()}${kind.slice(1)}`;
    storeAdapter.invoke(method, id);
  };

  const clearFeatureRoots = () => {
    Object.keys(FEATURE_PATHS).forEach(name => {
      const root = firstNode(ROOT_IDS[name]);
      if (root) root.replaceChildren();
    });
  };

  const teardownProject = () => {
    projectGeneration += 1;
    loadController?.abort();
    loadController = null;
    clearTimeout(pollTimer);
    pollTimer = null;
    projectUnsubscribe();
    projectUnsubscribe = () => {};
    featureDestroyers.splice(0).forEach(destroy => {
      try { destroy(); } catch { /* Best-effort peer cleanup. */ }
    });
    clearFeatureRoots();
    document.dispatchEvent(new CustomEvent('studio:project-teardown', { detail: { taskId: activeTaskId } }));
  };

  const mountFeature = async (name, generation) => {
    const root = firstNode(ROOT_IDS[name]);
    if (!root) return;
    const module = await importOptional(FEATURE_PATHS[name]);
    if (generation !== projectGeneration) return;
    const mount = module?.mount ?? module?.default?.mount ?? (typeof module?.default === 'function' ? module.default : null);
    if (!mount) {
      const placeholder = node('div', 'mount-placeholder studio-feature-placeholder');
      placeholder.append(node('span', 'mount-kicker', humanize(name)), node('strong', '', 'This workspace is not available'), node('small', '', 'The rest of your production remains ready.'));
      root.replaceChildren(placeholder);
      return;
    }
    try {
      const instance = await mount({ root, store, api: featureApi, jobsRoot: shellNode('jobs') });
      const destroy = typeof instance === 'function' ? instance : instance?.destroy;
      if (generation !== projectGeneration) {
        if (typeof destroy === 'function') destroy.call(instance);
        return;
      }
      if (typeof destroy === 'function') featureDestroyers.push(() => destroy.call(instance));
    } catch (error) {
      if (generation !== projectGeneration) return;
      const placeholder = node('div', 'mount-placeholder studio-feature-error');
      placeholder.append(node('span', 'mount-kicker', humanize(name)), node('strong', '', 'Workspace could not be prepared'), node('small', '', 'Switch modes or retry the project.'));
      root.replaceChildren(placeholder);
      showToast(`Could not open ${humanize(name)}`, 'error', error?.message || 'Feature mount failed');
    }
  };

  const pollProgress = async (taskId, generation, signal) => {
    if (generation !== projectGeneration || signal.aborted) return;
    try {
      const progress = await apiAdapter.getProgress(taskId, { signal });
      if (generation !== projectGeneration || signal.aborted) return;
      document.dispatchEvent(new CustomEvent('studio:progress', { detail: { taskId, progress } }));
      const status = String(progress?.status ?? '').toLowerCase();
      if (!TERMINAL_PROGRESS.has(status)) pollTimer = setTimeout(() => pollProgress(taskId, generation, signal), 2500);
    } catch (error) {
      if (generation !== projectGeneration || signal.aborted) return;
      document.dispatchEvent(new CustomEvent('studio:progress-error', { detail: { taskId, error } }));
      pollTimer = setTimeout(() => pollProgress(taskId, generation, signal), 5000);
    }
  };

  const updateProjectHeadings = snapshot => {
    const project = snapshot?.project;
    const title = project ? projectTitle(project) : 'Production';
    const navigatorHeading = shellNode('outline')?.closest?.('.production-navigator')?.querySelector('.panel-heading h1');
    if (navigatorHeading) navigatorHeading.textContent = title;
    document.title = `${title} · Artalor Studio`;
  };

  const loadProject = async taskId => {
    if (!taskId) return;
    teardownProject();
    const generation = projectGeneration;
    const controller = new AbortController();
    loadController = controller;
    activeTaskId = String(taskId);
    picker.setBusy(true);
    renderLoading('Opening production', 'Loading the outline first, then each creative workspace…');
    clearError();
    setVisible('studio-empty', false);
    try {
      const snapshot = unwrapSnapshot(await apiAdapter.getSnapshot(taskId, { signal: controller.signal }));
      if (generation !== projectGeneration || controller.signal.aborted) return;
      storeAdapter.invoke('replaceSnapshot', snapshot);
      const canonicalId = String(canonicalProjectId(snapshot, taskId));
      activeTaskId = canonicalId;
      rememberProject(canonicalId);
      updateLocation(canonicalId);
      picker.setCurrent(snapshot.project ?? canonicalId);
      updateProjectHeadings(snapshot);
      const deepLink = querySelection();
      const firstShot = entityId(asList(snapshot.shots)[0]);
      const firstTake = entityId(asList(snapshot.takes)[0]);
      if (deepLink.shotId || firstShot) storeAdapter.invoke('selectShot', deepLink.shotId || firstShot);
      if (deepLink.takeId || firstTake) storeAdapter.invoke('selectTake', deepLink.takeId || firstTake);
      if (deepLink.clipId) storeAdapter.invoke('selectClip', deepLink.clipId);
      if (WORKSPACES.includes(deepLink.workspace)) storeAdapter.invoke('setWorkspace', deepLink.workspace);

      const rerenderChrome = () => {
        const state = storeAdapter.getState();
        renderOutline(shellNode('outline'), state, selectEntity);
        renderInspector(shellNode('inspector'), state);
        renderWorkspaceChrome(state);
      };
      projectUnsubscribe = storeAdapter.subscribe(rerenderChrome);
      rerenderChrome();

      await Promise.all(Object.keys(FEATURE_PATHS).map(name => mountFeature(name, generation)));
      if (generation !== projectGeneration || controller.signal.aborted) return;
      setVisible('studio-loading', false);
      setShellState('ready');
      setVisible('studio-empty', !snapshot?.project && !asList(snapshot?.shots).length);
      picker.setBusy(false);
      pollProgress(canonicalId, generation, controller.signal);
      showToast(`Opened ${projectTitle(snapshot?.project ?? { id: canonicalId })}`, 'success', `${asList(snapshot.shots).length} shots ready in Studio`);
      document.dispatchEvent(new CustomEvent('studio:project-ready', { detail: { taskId: canonicalId, snapshot } }));
    } catch (error) {
      if (generation !== projectGeneration || controller.signal.aborted) return;
      picker.setBusy(false);
      renderError(error?.message || `Could not load project ${taskId}`, {
        retry: () => loadProject(taskId),
      });
      showToast('Project loading failed', 'error', 'Your previous production was safely closed.');
    }
  };

  const handleWorkspace = event => {
    const button = event.target.closest('button[data-workspace], button[data-mode]');
    const workspace = button?.dataset.workspace ?? button?.dataset.mode;
    if (!button || !WORKSPACES.includes(workspace)) return;
    storeAdapter.invoke('setWorkspace', workspace);
  };
  document.addEventListener('click', handleWorkspace);

  const loadProjects = async () => {
    renderLoading('Finding productions', 'Checking recent ads, stories, and narratives…');
    clearError();
    try {
      const response = await apiAdapter.listProjects();
      const projects = asList(response?.projects ?? response?.data?.projects ?? response);
      picker.destroy();
      picker = renderProjectPicker(shellNode('project'), projects, loadProject);
      const requested = querySelection().taskId;
      const initial = requested || entityId(projects[0]);
      if (initial) await loadProject(initial);
      else {
        setVisible('studio-loading', false);
        setShellState('empty');
        setVisible('studio-empty', true);
      }
    } catch (error) {
      renderError(error?.message || 'Could not list Studio projects.', {
        fatal: true,
        title: 'Production library is unavailable',
        retry: loadProjects,
      });
    }
  };

  await loadProjects();

  window.addEventListener('pagehide', () => {
    teardownProject();
    picker.destroy();
    document.removeEventListener('click', handleWorkspace);
  }, { once: true });
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', startStudio, { once: true });
else startStudio();

export { startStudio };
