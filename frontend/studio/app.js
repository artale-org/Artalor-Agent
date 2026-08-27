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
  const generated = String(firstValue(taskId, supplied, id, '')).match(/^(.+?)_(20\d{12})$/);
  if (generated) {
    const [, stem, stamp] = generated;
    const date = new Date(`${stamp.slice(0, 4)}-${stamp.slice(4, 6)}-${stamp.slice(6, 8)}T${stamp.slice(8, 10)}:${stamp.slice(10, 12)}:${stamp.slice(12, 14)}`);
    const workflow = humanize(stem.replace(/_langgraph$/, '').replace(/_creation$/, ''), 'Production');
    if (!Number.isNaN(date.getTime())) return `${workflow} · ${date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}, ${date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })}`;
  }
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
  trigger.id = 'studio-project-trigger';
  trigger.dataset.currentProjectId = '';
  trigger.dataset.projectTitle = 'Choose a production';
  trigger.setAttribute('aria-haspopup', 'dialog');
  trigger.setAttribute('aria-expanded', 'false');
  trigger.setAttribute('aria-controls', 'studio-project-menu');
  const avatar = node('span', 'project-avatar studio-project-avatar', 'P');
  avatar.setAttribute('aria-hidden', 'true');
  const breadcrumb = node('span', 'breadcrumb studio-project-breadcrumb');
  breadcrumb.setAttribute('aria-label', 'Project breadcrumb');
  const parent = node('span', 'breadcrumb-parent studio-project-workflow', 'Productions');
  const separator = node('span', 'studio-project-separator', '›');
  separator.setAttribute('aria-hidden', 'true');
  const current = node('strong', 'studio-project-current', 'Choose a production');
  current.title = 'Choose a production';
  breadcrumb.append(parent, separator, current);
  const chevron = node('span', 'chevron studio-project-chevron', '⌄');
  chevron.setAttribute('aria-hidden', 'true');
  trigger.append(avatar, breadcrumb, chevron);

  const menu = node('dialog', 'studio-modal studio-project-menu');
  menu.id = 'studio-project-menu';
  menu.setAttribute('aria-modal', 'true');
  menu.setAttribute('aria-labelledby', 'studio-project-menu-title');
  menu.setAttribute('aria-busy', 'false');
  const menuHeader = node('header', 'studio-project-menu-header');
  const menuTitle = node('div', 'studio-project-menu-title');
  menuTitle.id = 'studio-project-menu-title';
  menuTitle.append(node('span', 'eyebrow', 'Productions'), node('strong', '', 'Open a project'));
  const count = node('span', 'studio-project-count', `${normalized.length} total`);
  count.setAttribute('role', 'status');
  count.setAttribute('aria-live', 'polite');
  menuHeader.append(menuTitle, count);
  const searchWrap = node('label', 'studio-project-search-wrap');
  searchWrap.append(node('span', 'sr-only', 'Search projects'));
  const search = node('input', 'studio-project-picker studio-project-dialog-search');
  search.id = 'studio-project-search';
  search.type = 'search';
  search.autofocus = true;
  search.placeholder = 'Search title, type, or task ID';
  search.autocomplete = 'off';
  search.spellcheck = false;
  search.setAttribute('aria-controls', 'studio-project-results');
  searchWrap.append(search);
  const results = node('div', 'studio-project-results');
  results.id = 'studio-project-results';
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
    button.dataset.projectTitle = projectTitle(project);
    button.dataset.projectWorkflow = String(firstValue(project.workflowType, project.workflow_type, ''));
    button.setAttribute('aria-current', String(project._id === currentId));
    button.setAttribute('aria-label', `${projectTitle(project)}, ${workflowLabel(firstValue(project.workflowType, project.workflow_type))}${project._id === currentId ? ', current production' : ''}`);
    button.title = projectTitle(project);
    const media = node('span', 'studio-project-option-media');
    media.append(node('span', 'studio-project-option-fallback', projectTitle(project).slice(0, 1).toUpperCase() || 'P'));
    const copy = node('span', 'studio-project-option-copy');
    copy.append(node('strong', '', projectTitle(project)));
    const metadata = [workflowLabel(firstValue(project.workflowType, project.workflow_type)), project.asset_count !== undefined ? `${project.asset_count} assets` : '', formatDate(firstValue(project.modifiedAt, project.modified))].filter(Boolean).join(' · ');
    copy.append(node('small', '', metadata));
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
    count.textContent = search.value.trim() ? `${filtered.length} of ${normalized.length}` : `${normalized.length} total`;
    const ordered = [...filtered].sort((left, right) => {
      if (left._id === currentId || right._id === currentId) return left._id === currentId ? -1 : 1;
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
      section.dataset.projectGroup = title.toLowerCase().replace(/\s+/g, '-');
      section.append(node('h3', 'studio-project-group-title', title));
      const list = node('div', 'studio-project-list');
      list.setAttribute('aria-label', title);
      group.forEach(project => list.append(projectButton(project, recentSet.has(project._id))));
      section.append(list);
      results.append(section);
    };
    appendGroup('Recent', recentProjects);
    appendGroup(recentProjects.length ? 'All productions' : 'Productions', otherProjects);
  };

  function closeMenu(options = {}) {
    open = false;
    if (menu.open) menu.close();
    trigger.setAttribute('aria-expanded', 'false');
    trigger.classList.remove('is-open');
    if (options.restoreFocus) trigger.focus();
  }

  function openMenu() {
    if (busy || open) return;
    open = true;
    trigger.setAttribute('aria-expanded', 'true');
    trigger.classList.add('is-open');
    renderResults();
    if (typeof menu.showModal === 'function') menu.showModal();
    else menu.setAttribute('open', '');
    search.focus();
    setTimeout(() => {
      if (open) search.focus();
    }, 0);
  }

  const toggleMenu = event => {
    event.stopPropagation();
    if (open) closeMenu(); else openMenu();
  };
  const handleOutside = event => {
    if (open && !root.contains(event.target)) closeMenu({ restoreFocus: true });
  };
  const handleBackdrop = event => {
    if (event.target === menu) closeMenu({ restoreFocus: true });
  };
  const handleCancel = event => {
    event.preventDefault();
    closeMenu({ restoreFocus: true });
  };
  const handleClose = () => {
    if (!open) return;
    open = false;
    trigger.setAttribute('aria-expanded', 'false');
    trigger.classList.remove('is-open');
  };
  const handleKeydown = event => {
    if (event.key === 'Escape' && open) {
      event.preventDefault();
      closeMenu({ restoreFocus: true });
      return;
    }
    if (!open) return;
    const options = [...results.querySelectorAll('.studio-project-option:not(:disabled)')];
    const focusable = [search, ...options].filter(element => !element.hidden && element.getClientRects().length);
    if (event.key === 'Tab' && focusable.length) {
      const first = focusable[0];
      const last = focusable.at(-1);
      if (event.shiftKey && (document.activeElement === first || !menu.contains(document.activeElement))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
      return;
    }
    const activeIndex = options.indexOf(document.activeElement);
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      (options[Math.min(activeIndex + 1, options.length - 1)] ?? search).focus();
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      (activeIndex > 0 ? options[activeIndex - 1] : search).focus();
    } else if (event.key === 'Home' && document.activeElement !== search && options.length) {
      event.preventDefault();
      options[0].focus();
    } else if (event.key === 'End' && options.length) {
      event.preventDefault();
      options[options.length - 1].focus();
    }
  };
  trigger.addEventListener('click', toggleMenu);
  search.addEventListener('input', renderResults);
  menu.addEventListener('click', handleBackdrop);
  menu.addEventListener('cancel', handleCancel);
  menu.addEventListener('close', handleClose);
  document.addEventListener('click', handleOutside);
  document.addEventListener('keydown', handleKeydown);
  renderResults();

  return {
    setCurrent(projectOrId) {
      const id = typeof projectOrId === 'object' ? canonicalProjectId({ project: projectOrId }, entityId(projectOrId)) : projectOrId;
      currentId = String(id ?? '');
      const listed = normalized.find(project => project._id === currentId);
      const source = typeof projectOrId === 'object' ? { ...listed, ...projectOrId } : listed;
      const title = source ? projectTitle(source) : humanize(currentId, 'Choose a production');
      const workflow = workflowLabel(firstValue(source?.workflowType, source?.workflow_type));
      current.textContent = title;
      current.title = title;
      parent.textContent = workflow;
      parent.title = `${workflow} productions`;
      avatar.textContent = title.slice(0, 1).toUpperCase() || 'P';
      trigger.dataset.currentProjectId = currentId;
      trigger.dataset.projectTitle = title;
      trigger.dataset.projectWorkflow = String(firstValue(source?.workflowType, source?.workflow_type, 'production'));
      trigger.title = `${workflow} · ${title}`;
      trigger.setAttribute('aria-label', `${workflow}, ${title}. Choose another production`);
      renderResults();
    },
    setBusy(value) {
      busy = Boolean(value);
      trigger.disabled = busy;
      trigger.setAttribute('aria-busy', String(busy));
      menu.setAttribute('aria-busy', String(busy));
      if (busy) closeMenu();
    },
    destroy() {
      closeMenu();
      trigger.removeEventListener('click', toggleMenu);
      search.removeEventListener('input', renderResults);
      menu.removeEventListener('click', handleBackdrop);
      menu.removeEventListener('cancel', handleCancel);
      menu.removeEventListener('close', handleClose);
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
  const selectedId = String(selection.shotId ?? selection.shot_id ?? '');
  const signature = JSON.stringify({
    scenes: scenes.map(scene => [entityId(scene), labelOf(scene, ''), scene.index, scene.shotIds ?? scene.shot_ids]),
    shots: shots.map(shot => [entityId(shot), shot.sceneId ?? shot.scene_id, labelOf(shot, ''), shot.index, shot.duration, shot.status, shot.shotType ?? shot.shot_type, shot.cameraMovement ?? shot.camera_movement, shot.availability, shot.activeTakeIds ?? shot.active_take_ids]),
    takes: takes.map(take => [entityId(take), take.shotId ?? take.shot_id, take.role, take.kind, take.status, take.available, take.current, take.selected, take.thumbnailUrl ?? take.thumbnail_url, take.imageUrl ?? take.image_url, take.posterUrl]),
  });

  const updateActiveShot = () => {
    let active = null;
    root.querySelectorAll('.studio-shot-item').forEach(item => {
      const selected = sameId(item.dataset.shotId, selectedId);
      item.classList.toggle('is-active', selected);
      const button = item.querySelector('.studio-shot-button');
      button?.setAttribute('aria-current', String(selected));
      if (selected) active = item;
    });
    if (root.dataset.activeShotId !== selectedId) {
      root.dataset.activeShotId = selectedId;
      if (active && !active.hidden) requestAnimationFrame(() => active.scrollIntoView({ block: 'nearest' }));
    }
  };

  if (root.dataset.outlineSignature === signature) {
    updateActiveShot();
    return;
  }

  const previousSearch = root.querySelector('.studio-outline-search')?.value ?? '';
  const previousFilter = root.querySelector('.studio-outline-filter')?.value ?? 'all';
  const collapsedScenes = new Set([...root.querySelectorAll('.outline-scene[data-collapsed="true"]')].map(section => section.dataset.sceneId));
  const totalDuration = shots.reduce((sum, shot) => sum + (Number(shot.duration) || 0), 0);
  const globalIndex = new Map(shots.map((shot, index) => [String(entityId(shot)), index + 1]));
  const fragment = document.createDocumentFragment();

  const header = node('header', 'studio-outline-header navigator-section-label');
  const headerCopy = node('div', 'studio-outline-title');
  headerCopy.append(node('span', 'eyebrow', 'Outline · '), node('strong', 'studio-outline-count', `${shots.length} shot${shots.length === 1 ? '' : 's'}`));
  const runtime = node('span', 'studio-outline-runtime', formatDuration(totalDuration, { empty: 'No runtime' }));
  runtime.title = 'Total production runtime';
  header.append(headerCopy, runtime);
  fragment.append(header);

  if (!shots.length) {
    const empty = node('div', 'empty-state studio-outline-empty');
    empty.append(node('span', 'empty-state-icon', '+'), node('strong', '', 'No shots in this production'), node('span', '', 'Your generated shots will appear here.'));
    fragment.append(empty);
    root.replaceChildren(fragment);
    root.dataset.outlineSignature = signature;
    return;
  }

  const controls = node('div', 'studio-outline-controls');
  controls.setAttribute('role', 'search');
  controls.setAttribute('aria-label', 'Filter production outline');
  const searchLabel = node('label', 'studio-outline-search-wrap');
  searchLabel.append(node('span', 'sr-only', 'Search shots'));
  const search = node('input', 'studio-project-search studio-outline-search');
  search.type = 'search';
  search.placeholder = `Search ${shots.length} shots`;
  search.autocomplete = 'off';
  search.spellcheck = false;
  search.value = previousSearch;
  search.setAttribute('aria-controls', 'studio-outline-sequence');
  searchLabel.append(search);
  const filterLabel = node('label', 'studio-outline-filter-wrap');
  filterLabel.append(node('span', 'sr-only', 'Filter shots by status'));
  const filter = node('select', 'studio-project-picker studio-outline-filter');
  filter.setAttribute('aria-controls', 'studio-outline-sequence');
  const statuses = new Map();
  shots.forEach(shot => {
    const title = shotStatus(shot, activeTakeForShot(shot, takes));
    statuses.set(title.toLowerCase().replace(/\s+/g, '-'), title);
  });
  [['all', 'All status'], ...[...statuses].sort((left, right) => left[1].localeCompare(right[1]))].forEach(([value, title]) => {
    const option = node('option', '', title);
    option.value = value;
    filter.append(option);
  });
  filter.value = [...filter.options].some(option => option.value === previousFilter) ? previousFilter : 'all';
  filterLabel.append(filter);
  controls.append(searchLabel, filterLabel);
  fragment.append(controls);

  const sceneGroups = scenes.map(scene => ({
    scene,
    shots: shots.filter(shot => sameId(shot.sceneId ?? shot.scene_id, entityId(scene)) || asList(scene.shotIds ?? scene.shot_ids).some(id => sameId(id, entityId(shot)))),
  }));
  const groupedIds = new Set(sceneGroups.flatMap(group => group.shots.map(shot => String(entityId(shot)))));
  const ungrouped = shots.filter(shot => !groupedIds.has(String(entityId(shot))));
  if (ungrouped.length || !sceneGroups.length) sceneGroups.push({ scene: null, shots: ungrouped.length ? ungrouped : shots });

  const sequence = node('div', 'studio-outline-sequence');
  sequence.id = 'studio-outline-sequence';
  sequence.setAttribute('aria-live', 'polite');
  sceneGroups.forEach((group, sceneIndex) => {
    if (!group.shots.length && sceneGroups.length > 1) return;
    const sceneId = String(entityId(group.scene) ?? 'ungrouped');
    const sceneTitle = group.scene ? labelOf(group.scene, `Scene ${sceneIndex + 1}`) : (scenes.length ? 'Additional shots' : 'Sequence');
    const section = node('section', 'outline-scene studio-outline-scene');
    section.dataset.sceneId = sceneId;
    section.dataset.sceneTitle = sceneTitle;
    section.dataset.collapsed = String(collapsedScenes.has(sceneId));
    const sceneDuration = group.shots.reduce((sum, shot) => sum + (Number(shot.duration) || 0), 0);
    const readyCount = group.shots.filter(shot => shotStatus(shot, activeTakeForShot(shot, takes)) === 'Ready').length;
    const sceneHeading = node('header', 'outline-scene-heading navigator-section-label');
    const sceneIdentity = node('span', 'outline-scene-identity');
    sceneIdentity.append(node('span', 'scene-index', String(sceneIndex + 1).padStart(2, '0')), node('strong', 'outline-scene-title', ` · ${sceneTitle}`));
    const summary = node('span', 'outline-scene-meta', `${group.shots.length} shot${group.shots.length === 1 ? '' : 's'} · ${readyCount} ready · ${formatDuration(sceneDuration)}`);
    const toggle = node('button', 'outline-scene-toggle', collapsedScenes.has(sceneId) ? '+' : '−');
    toggle.type = 'button';
    toggle.dataset.sceneToggle = sceneId;
    toggle.setAttribute('aria-expanded', String(!collapsedScenes.has(sceneId)));
    toggle.setAttribute('aria-label', `${collapsedScenes.has(sceneId) ? 'Expand' : 'Collapse'} ${sceneTitle}`);
    sceneHeading.append(sceneIdentity, summary, toggle);
    section.append(sceneHeading);

    const list = node('ol', 'scene-list studio-shot-list');
    list.id = `studio-scene-${sceneIndex + 1}`;
    list.hidden = collapsedScenes.has(sceneId);
    toggle.setAttribute('aria-controls', list.id);
    group.shots.forEach(shot => {
      const id = entityId(shot);
      if (!id) return;
      const index = globalIndex.get(String(id));
      const take = activeTakeForShot(shot, takes);
      const statusText = shotStatus(shot, take);
      const statusValue = statusText.toLowerCase().replace(/\s+/g, '-');
      const title = labelOf(shot, `Shot ${index}`);
      const descriptor = humanize(firstValue(shot.shotType, shot.shot_type, shot.cameraMovement, shot.camera_movement), 'Unspecified framing');
      const hasMedia = Boolean(firstValue(take?.thumbnailUrl, take?.thumbnail_url, take?.imageUrl, take?.image_url, take?.posterUrl, take?.url, shot.thumbnailUrl, shot.thumbnail_url));
      const mediaKind = take ? humanize(firstValue(take.kind, take.role), 'Media') : (hasMedia ? 'Media' : 'No media');
      const item = node('li', 'scene-item studio-shot-item');
      item.dataset.shotId = String(id);
      item.dataset.status = statusValue;
      item.dataset.searchText = [`shot ${index}`, String(index).padStart(2, '0'), title, descriptor, mediaKind, statusText, sceneTitle].join(' ').toLowerCase();
      item.dataset.hasMedia = String(hasMedia);
      const button = node('button', 'studio-shot-button');
      button.type = 'button';
      button.dataset.entityKind = 'shot';
      button.dataset.entityId = String(id);
      button.dataset.shotIndex = String(index);
      button.setAttribute('aria-current', 'false');
      button.setAttribute('aria-label', `Shot ${index}, ${title}, ${mediaKind}, ${formatDuration(shot.duration)}, ${statusText}`);
      button.title = `${String(index).padStart(2, '0')} · ${title}`;
      const shotIndex = node('span', 'scene-index studio-shot-index', String(index).padStart(2, '0'));
      shotIndex.setAttribute('aria-hidden', 'true');
      const copy = node('span', 'studio-shot-copy');
      copy.append(node('strong', 'studio-shot-title', title));
      copy.append(node('small', 'studio-shot-meta', `${descriptor} · ${mediaKind} · ${formatDuration(shot.duration)}`));
      const status = node('span', 'scene-status studio-shot-status', statusText);
      status.dataset.status = statusValue;
      button.append(shotIndex, copy, status);
      item.append(button);
      list.append(item);
    });
    section.append(list);
    sequence.append(section);
  });
  fragment.append(sequence);

  const noResults = node('div', 'empty-state studio-outline-empty studio-outline-no-results');
  noResults.hidden = true;
  noResults.append(node('span', 'empty-state-icon', '⌕'), node('strong', '', 'No matching shots'), node('span', '', 'Try another title, scene, or status.'));
  fragment.append(noResults);
  root.replaceChildren(fragment);
  root.dataset.outlineSignature = signature;

  const applyFilters = () => {
    const query = search.value.trim().toLowerCase();
    const status = filter.value;
    let visibleCount = 0;
    root.querySelectorAll('.outline-scene').forEach(section => {
      let sceneCount = 0;
      section.querySelectorAll('.studio-shot-item').forEach(item => {
        const visible = (!query || item.dataset.searchText.includes(query)) && (status === 'all' || item.dataset.status === status);
        item.hidden = !visible;
        if (visible) sceneCount += 1;
      });
      section.hidden = sceneCount === 0;
      const list = section.querySelector('.studio-shot-list');
      if (list) list.hidden = section.dataset.collapsed === 'true' && !query && status === 'all';
      visibleCount += sceneCount;
    });
    noResults.hidden = visibleCount !== 0;
    headerCopy.querySelector('.studio-outline-count').textContent = query || status !== 'all' ? `${visibleCount} of ${shots.length} shots` : `${shots.length} shot${shots.length === 1 ? '' : 's'}`;
    sequence.dataset.visibleShots = String(visibleCount);
  };

  search.addEventListener('input', applyFilters);
  filter.addEventListener('change', applyFilters);
  root.onclick = event => {
    const toggle = event.target.closest('[data-scene-toggle]');
    if (toggle) {
      const section = toggle.closest('.outline-scene');
      const collapsed = section.dataset.collapsed !== 'true';
      section.dataset.collapsed = String(collapsed);
      toggle.textContent = collapsed ? '+' : '−';
      toggle.setAttribute('aria-expanded', String(!collapsed));
      toggle.setAttribute('aria-label', `${collapsed ? 'Expand' : 'Collapse'} ${section.dataset.sceneTitle}`);
      section.querySelector('.studio-shot-list').hidden = collapsed;
      return;
    }
    const button = event.target.closest('[data-entity-kind][data-entity-id]');
    if (button) selectEntity(button.dataset.entityKind, button.dataset.entityId);
  };
  root.onkeydown = event => {
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key) || !event.target.matches('.studio-shot-button')) return;
    const buttons = [...root.querySelectorAll('.studio-shot-item:not([hidden]) .studio-shot-button')].filter(button => !button.closest('.studio-shot-list')?.hidden);
    const index = buttons.indexOf(event.target);
    const next = event.key === 'Home' ? buttons[0] : event.key === 'End' ? buttons.at(-1) : event.key === 'ArrowDown' ? buttons[index + 1] : buttons[index - 1];
    if (next) {
      event.preventDefault();
      next.focus();
    }
  };
  applyFilters();
  updateActiveShot();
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
    button.tabIndex = selected ? 0 : -1;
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
  const handleWorkspaceKeydown = event => {
    const button = event.target.closest('button[data-workspace], button[data-mode]');
    if (!button || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    const tabs = [...document.querySelectorAll('.mode-switcher button[data-workspace], .mode-switcher button[data-mode]')]
      .filter(tab => WORKSPACES.includes(tab.dataset.workspace ?? tab.dataset.mode));
    const index = tabs.indexOf(button);
    if (index < 0 || !tabs.length) return;
    event.preventDefault();
    const next = event.key === 'Home' ? tabs[0]
      : event.key === 'End' ? tabs.at(-1)
        : event.key === 'ArrowRight' ? tabs[(index + 1) % tabs.length]
          : tabs[(index - 1 + tabs.length) % tabs.length];
    next.focus();
    storeAdapter.invoke('setWorkspace', next.dataset.workspace ?? next.dataset.mode);
  };
  document.addEventListener('click', handleWorkspace);
  document.addEventListener('keydown', handleWorkspaceKeydown);

  const mobileContextQuery = window.matchMedia('(max-width: 55.9375rem)');
  const mobileContextTrigger = byId('mobile-copilot-trigger');
  const mobileContext = byId('right-context');
  const mobileContextBackdrop = byId('mobile-context-backdrop');
  const mobileContextClose = byId('copilot-toggle');
  let mobileContextOpen = false;
  let mobileContextFocusTimer = null;

  const syncMobileContext = () => {
    const narrow = mobileContextQuery.matches;
    if (!narrow) mobileContextOpen = false;
    mobileContext?.toggleAttribute('inert', narrow && !mobileContextOpen);
    mobileContext?.setAttribute('aria-hidden', String(narrow && !mobileContextOpen));
    if (narrow && mobileContextOpen) {
      mobileContext?.setAttribute('role', 'dialog');
      mobileContext?.setAttribute('aria-modal', 'true');
    } else {
      mobileContext?.removeAttribute('role');
      mobileContext?.removeAttribute('aria-modal');
    }
    if (mobileContext) mobileContext.dataset.mobileOpen = String(narrow && mobileContextOpen);
    if (mobileContextBackdrop) mobileContextBackdrop.dataset.open = String(narrow && mobileContextOpen);
    mobileContextTrigger?.setAttribute('aria-expanded', String(narrow && mobileContextOpen));
    if (mobileContextClose) mobileContextClose.setAttribute('aria-label', narrow ? 'Close selection and Copilot' : 'Toggle Copilot');
  };

  const mobileContextFocusable = () => mobileContext ? [...mobileContext.querySelectorAll('textarea, input, button:not(:disabled), select, [href], [tabindex]:not([tabindex="-1"])')]
    .filter(element => {
      const style = getComputedStyle(element);
      return element.getClientRects().length && style.display !== 'none' && style.visibility !== 'hidden' && !element.closest('[hidden], [inert]');
    }) : [];

  const focusMobileContext = () => {
    if (!mobileContextOpen || !mobileContextQuery.matches) return;
    const focusable = mobileContextFocusable();
    const prompt = focusable.find(element => element.id === 'copilot-prompt');
    (prompt ?? focusable[0] ?? mobileContext)?.focus();
  };

  const closeMobileContext = ({ restoreFocus = true } = {}) => {
    if (!mobileContextOpen) return;
    mobileContextOpen = false;
    clearTimeout(mobileContextFocusTimer);
    syncMobileContext();
    if (restoreFocus) mobileContextTrigger?.focus();
  };

  const openMobileContext = () => {
    if (!mobileContextQuery.matches || mobileContextOpen) return;
    mobileContextOpen = true;
    syncMobileContext();
    const focusAfterReveal = event => {
      if (event.target !== mobileContext || event.propertyName !== 'transform') return;
      mobileContext?.removeEventListener('transitionend', focusAfterReveal);
      clearTimeout(mobileContextFocusTimer);
      focusMobileContext();
    };
    mobileContext?.addEventListener('transitionend', focusAfterReveal);
    mobileContextFocusTimer = setTimeout(() => {
      mobileContext?.removeEventListener('transitionend', focusAfterReveal);
      focusMobileContext();
    }, 300);
  };

  const handleMobileContextKeydown = event => {
    if (!mobileContextOpen) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      closeMobileContext();
      return;
    }
    if (event.key !== 'Tab' || !mobileContext) return;
    const focusable = mobileContextFocusable();
    if (!focusable.length) {
      event.preventDefault();
      mobileContext.focus();
      return;
    }
    const first = focusable[0];
    const last = focusable.at(-1);
    if (event.shiftKey && (document.activeElement === first || !mobileContext.contains(document.activeElement))) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  };

  const handleMobileContextResize = () => syncMobileContext();
  const handleMobileContextBackdrop = () => closeMobileContext();
  const handleMobileContextClose = () => {
    if (mobileContextQuery.matches) closeMobileContext();
  };

  mobileContextTrigger?.addEventListener('click', openMobileContext);
  mobileContextBackdrop?.addEventListener('click', handleMobileContextBackdrop);
  mobileContextClose?.addEventListener('click', handleMobileContextClose);
  document.addEventListener('keydown', handleMobileContextKeydown);
  mobileContextQuery.addEventListener?.('change', handleMobileContextResize);
  syncMobileContext();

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
    document.removeEventListener('keydown', handleWorkspaceKeydown);
    document.removeEventListener('keydown', handleMobileContextKeydown);
    mobileContextTrigger?.removeEventListener('click', openMobileContext);
    mobileContextBackdrop?.removeEventListener('click', handleMobileContextBackdrop);
    mobileContextClose?.removeEventListener('click', handleMobileContextClose);
    mobileContextQuery.removeEventListener?.('change', handleMobileContextResize);
  }, { once: true });
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', startStudio, { once: true });
else startStudio();

export { startStudio };
