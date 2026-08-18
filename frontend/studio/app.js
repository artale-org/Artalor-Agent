const TERMINAL_PROGRESS = new Set(['complete', 'completed', 'success', 'succeeded', 'error', 'failed', 'stopped', 'cancelled', 'canceled', 'not_found']);
const WORKSPACES = ['board', 'stage', 'compose'];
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
  loading: ['studio-loading'], empty: ['studio-empty'], error: ['studio-error', 'error-mount'], toast: ['studio-toast', 'toast-mount'],
};
const WORKSPACE_ROOTS = { board: ['board-panel', 'workspace-board'], stage: ['stage-panel', 'workspace-stage'], compose: ['compose-panel', 'workspace-compose'] };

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

function setVisible(id, visible) {
  const semantic = id.startsWith('studio-') ? id.slice(7) : null;
  const workspace = id.startsWith('workspace-') ? id.slice(10) : null;
  const nodes = workspace ? workspaceNodes(workspace) : [semantic ? shellNode(semantic) : byId(id)].filter(Boolean);
  nodes.forEach(node => {
    node.hidden = !visible;
    node.setAttribute('aria-hidden', String(!visible));
    node.classList.toggle('is-active', visible);
  });
}

function showToast(message, tone = 'info') {
  const root = shellNode('toast');
  if (!root) return;
  root.textContent = String(message || '');
  root.dataset.tone = tone;
  root.hidden = false;
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => { root.hidden = true; }, 4200);
}

function renderError(message, fatal = false) {
  const root = shellNode('error');
  if (root) {
    root.textContent = String(message || 'Studio could not load.');
    root.dataset.fatal = String(fatal);
  }
  setVisible('studio-error', true);
  setVisible('studio-loading', false);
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
  const adapter = {
    raw: api,
    listProjects: () => typeof api?.listProjects === 'function' ? api.listProjects() : request('/api/projects'),
    getSnapshot: taskId => typeof api?.getSnapshotForProject === 'function'
      ? api.getSnapshotForProject(taskId)
      : request(`/api/studio/projects/${encodeURIComponent(taskId)}/snapshot`, { cache: 'no-store' }),
    getProgress: taskId => typeof api?.getProgress === 'function'
      ? api.getProgress(taskId)
      : request(`/api/progress/${encodeURIComponent(taskId)}`, { cache: 'no-store' }),
    async command(taskId, envelope) {
      if (typeof api?.commandForProject === 'function') return api.commandForProject(taskId, envelope);
      const result = await request(`/api/studio/projects/${encodeURIComponent(taskId)}/commands`, {
        method: 'POST', cache: 'no-store', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(envelope),
      });
      store?.actions?.applyCommandResult?.(result);
      return result;
    },
  };
  return adapter;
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
  try { return JSON.parse(localStorage.getItem('artalor.studio.recent') || '[]'); } catch { return []; }
}

function rememberProject(taskId) {
  if (!taskId) return;
  try {
    const next = [String(taskId), ...recentIds().filter(id => id !== String(taskId))].slice(0, 6);
    localStorage.setItem('artalor.studio.recent', JSON.stringify(next));
  } catch { /* Storage may be disabled. */ }
}

function renderProjectPicker(root, projects, onSelect) {
  if (!root) return () => {};
  const normalized = projects.map(project => ({ ...project, _id: entityId(project) })).filter(project => project._id);
  root.replaceChildren();
  const search = document.createElement('input');
  search.type = 'search';
  search.className = 'studio-project-search';
  search.placeholder = 'Search projects';
  search.setAttribute('aria-label', 'Search projects');
  const select = document.createElement('select');
  select.className = 'studio-project-picker';
  select.setAttribute('aria-label', 'Open project');
  root.append(search, select);

  const render = () => {
    const term = search.value.trim().toLowerCase();
    const recent = new Set(recentIds());
    const matches = normalized.filter(project => !term || `${labelOf(project)} ${project._id}`.toLowerCase().includes(term));
    const ordered = [...matches].sort((a, b) => Number(recent.has(b._id)) - Number(recent.has(a._id)));
    select.replaceChildren(new Option(ordered.length ? 'Choose a project…' : 'No projects found', ''));
    ordered.forEach(project => {
      const option = new Option(`${recent.has(String(project._id)) ? 'Recent · ' : ''}${labelOf(project, project._id)}`, project._id);
      select.append(option);
    });
  };
  const handleChange = () => select.value && onSelect(select.value);
  search.addEventListener('input', render);
  select.addEventListener('change', handleChange);
  render();
  return () => {
    search.removeEventListener('input', render);
    select.removeEventListener('change', handleChange);
  };
}

function renderOutline(root, state, selectEntity) {
  if (!root) return;
  const snapshot = snapshotFrom(state);
  const selection = selectionFrom(state);
  const scenes = asList(snapshot.scenes);
  const shots = asList(snapshot.shots);
  const clips = asList(snapshot.compositions ?? snapshot.clips).flatMap(value => value?.clips ? asList(value.clips) : [value]);
  const fragment = document.createDocumentFragment();
  const title = document.createElement('h2');
  title.textContent = 'Production';
  fragment.append(title);
  const list = document.createElement('ol');
  list.className = 'studio-outline-list';
  const append = (entity, kind, depth = 0) => {
    const id = entityId(entity);
    if (!id) return;
    const item = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.entityKind = kind;
    button.dataset.entityId = id;
    button.style.setProperty('--outline-depth', depth);
    button.textContent = labelOf(entity, `${kind} ${id}`);
    button.className = 'studio-outline-entity';
    const selected = selection[`${kind}Id`] === id || selection[`${kind}_id`] === id;
    if (selected) button.setAttribute('aria-current', 'true');
    item.append(button);
    list.append(item);
  };
  scenes.forEach(scene => {
    append(scene, 'scene');
    shots.filter(shot => (shot.sceneId ?? shot.scene_id) === entityId(scene)).forEach(shot => append(shot, 'shot', 1));
  });
  const ungrouped = shots.filter(shot => !scenes.some(scene => entityId(scene) === (shot.sceneId ?? shot.scene_id)));
  ungrouped.forEach(shot => append(shot, 'shot', scenes.length ? 0 : 0));
  clips.forEach(clip => append(clip, 'clip'));
  if (!list.children.length) {
    const empty = document.createElement('p');
    empty.className = 'studio-outline-empty';
    empty.textContent = 'No scenes or clips yet.';
    fragment.append(empty);
  } else fragment.append(list);
  root.replaceChildren(fragment);
  root.onclick = event => {
    const button = event.target.closest('[data-entity-kind][data-entity-id]');
    if (button) selectEntity(button.dataset.entityKind, button.dataset.entityId);
  };
}

function renderInspector(root, state) {
  if (!root) return;
  const snapshot = snapshotFrom(state);
  const selection = selectionFrom(state);
  const candidates = ['clip', 'take', 'shot', 'scene'];
  let selected = null;
  let kind = 'project';
  for (const candidate of candidates) {
    const id = selection[`${candidate}Id`] ?? selection[`${candidate}_id`];
    const collection = candidate === 'clip' ? snapshot.clips ?? snapshot.compositions : snapshot[`${candidate}s`];
    selected = asList(collection).find(item => String(entityId(item)) === String(id));
    if (selected) { kind = candidate; break; }
  }
  selected ??= snapshot.project;
  root.replaceChildren();
  const heading = document.createElement('h2');
  heading.textContent = 'Inspector';
  const eyebrow = document.createElement('p');
  eyebrow.className = 'studio-inspector-kind';
  eyebrow.textContent = kind;
  const name = document.createElement('h3');
  name.textContent = selected ? labelOf(selected) : 'Nothing selected';
  root.append(heading, eyebrow, name);
  if (!selected) return;
  const facts = document.createElement('dl');
  Object.entries(selected).filter(([, value]) => ['string', 'number', 'boolean'].includes(typeof value)).slice(0, 8).forEach(([key, value]) => {
    const term = document.createElement('dt'); term.textContent = key;
    const detail = document.createElement('dd'); detail.textContent = String(value);
    facts.append(term, detail);
  });
  root.append(facts);
}

async function importOptional(path) {
  try { return await import(path); } catch { return null; }
}

async function startStudio() {
  if (startStudio.started) return;
  startStudio.started = true;
  setVisible('studio-loading', true);
  setVisible('studio-error', false);
  setVisible('studio-empty', false);

  const [storeModule, apiModule] = await Promise.all([
    importOptional('./core/store.js'),
    importOptional('./core/api.js'),
  ]);
  const createStore = storeModule?.createStudioStore ?? storeModule?.createStore;
  const createApi = apiModule?.createStudioApi ?? apiModule?.createApi;
  if (!createStore || !createApi) {
    renderError('Studio core is unavailable. Reload after the application modules finish loading.', true);
    return;
  }

  const store = createStore();
  const api = createApi({ baseUrl: '', store });
  const storeAdapter = createStoreAdapter(store);
  const apiAdapter = createApiAdapter(api, store);
  // Frozen feature-facing facade. Its two-argument command shape lets features
  // distinguish it from the core command(command, options) transport.
  const featureApi = {
    getSnapshot: taskId => apiAdapter.getSnapshot(taskId),
    command: (taskId, envelope) => apiAdapter.command(taskId, envelope),
    getProgress: taskId => apiAdapter.getProgress(taskId),
  };
  let projectGeneration = 0;
  let pollTimer = null;
  let pickerDestroy = () => {};
  let featureDestroyers = [];
  let projectUnsubscribe = () => {};

  const selectEntity = (kind, id) => {
    const method = `select${kind[0].toUpperCase()}${kind.slice(1)}`;
    storeAdapter.invoke(method, id);
  };

  const teardownProject = () => {
    projectGeneration += 1;
    clearTimeout(pollTimer);
    pollTimer = null;
    projectUnsubscribe();
    projectUnsubscribe = () => {};
    featureDestroyers.splice(0).forEach(destroy => { try { destroy(); } catch { /* Best-effort peer cleanup. */ } });
    document.dispatchEvent(new CustomEvent('studio:project-teardown'));
  };

  const mountFeature = async (name, generation) => {
    const root = firstNode(ROOT_IDS[name]);
    if (!root) return;
    const module = await importOptional(FEATURE_PATHS[name]);
    if (generation !== projectGeneration) return;
    const mount = module?.mount ?? module?.default?.mount ?? (typeof module?.default === 'function' ? module.default : null);
    if (!mount) {
      root.replaceChildren();
      const placeholder = document.createElement('p');
      placeholder.className = 'studio-feature-placeholder';
      placeholder.textContent = `${name[0].toUpperCase()}${name.slice(1)} is not available yet.`;
      root.append(placeholder);
      return;
    }
    try {
      const instance = await mount({ root, store, api: featureApi, jobsRoot: shellNode('jobs') });
      const destroy = typeof instance === 'function' ? instance : instance?.destroy;
      if (typeof destroy === 'function') featureDestroyers.push(() => destroy.call(instance));
    } catch (error) {
      root.textContent = `${name} could not be mounted.`;
      showToast(error?.message || `Could not mount ${name}`, 'error');
    }
  };

  const pollProgress = async (taskId, generation) => {
    if (generation !== projectGeneration) return;
    try {
      const progress = await apiAdapter.getProgress(taskId);
      if (generation !== projectGeneration) return;
      document.dispatchEvent(new CustomEvent('studio:progress', { detail: { taskId, progress } }));
      const status = String(progress?.status ?? '').toLowerCase();
      if (!TERMINAL_PROGRESS.has(status)) pollTimer = setTimeout(() => pollProgress(taskId, generation), 2500);
    } catch (error) {
      if (generation !== projectGeneration) return;
      document.dispatchEvent(new CustomEvent('studio:progress-error', { detail: { taskId, error } }));
      pollTimer = setTimeout(() => pollProgress(taskId, generation), 5000);
    }
  };

  const loadProject = async taskId => {
    if (!taskId) return;
    teardownProject();
    const generation = projectGeneration;
    setVisible('studio-loading', true);
    setVisible('studio-error', false);
    setVisible('studio-empty', false);
    try {
      const snapshot = unwrapSnapshot(await apiAdapter.getSnapshot(taskId));
      if (generation !== projectGeneration) return;
      storeAdapter.invoke('replaceSnapshot', snapshot);
      const canonicalId = String(canonicalProjectId(snapshot, taskId));
      rememberProject(canonicalId);
      updateLocation(canonicalId);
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
        const active = selectionFrom(state).workspace ?? state.workspace ?? 'board';
        document.querySelectorAll('[data-workspace], [data-mode]').forEach(button => {
          const value = button.dataset.workspace ?? button.dataset.mode;
          button.setAttribute('aria-pressed', String(value === active));
          button.setAttribute('aria-selected', String(value === active));
          button.classList.toggle('is-active', value === active);
        });
        WORKSPACES.forEach(workspace => setVisible(`workspace-${workspace}`, workspace === active));
      };
      projectUnsubscribe = storeAdapter.subscribe(rerenderChrome);
      rerenderChrome();
      await Promise.all(Object.keys(FEATURE_PATHS).map(name => mountFeature(name, generation)));
      if (generation !== projectGeneration) return;
      setVisible('studio-loading', false);
      setVisible('studio-empty', !snapshot?.project && !asList(snapshot?.shots).length);
      pollProgress(canonicalId, generation);
      showToast(`Opened ${labelOf(snapshot?.project, canonicalId)}`, 'success');
    } catch (error) {
      if (generation !== projectGeneration) return;
      renderError(error?.message || `Could not load project ${taskId}`);
      showToast('Project loading failed', 'error');
    }
  };

  const handleWorkspace = event => {
    const button = event.target.closest('[data-workspace], [data-mode]');
    const workspace = button?.dataset.workspace ?? button?.dataset.mode;
    if (!button || !WORKSPACES.includes(workspace)) return;
    storeAdapter.invoke('setWorkspace', workspace);
  };
  document.addEventListener('click', handleWorkspace);
  window.addEventListener('pagehide', teardownProject, { once: true });

  try {
    const response = await apiAdapter.listProjects();
    const projects = asList(response?.projects ?? response?.data?.projects ?? response);
    pickerDestroy = renderProjectPicker(shellNode('project'), projects, loadProject);
    const requested = querySelection().taskId;
    const initial = requested || entityId(projects[0]);
    if (initial) await loadProject(initial);
    else {
      setVisible('studio-loading', false);
      setVisible('studio-empty', true);
    }
  } catch (error) {
    renderError(error?.message || 'Could not list Studio projects.', true);
  }

  window.addEventListener('pagehide', () => {
    pickerDestroy();
    document.removeEventListener('click', handleWorkspace);
  }, { once: true });
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', startStudio, { once: true });
else startStudio();

export { startStudio };
