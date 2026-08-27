const asList = value => Array.isArray(value) ? [...value] : value && typeof value === 'object' ? Object.values(value) : [];
const valueId = value => value?.id ?? value?.activityId ?? value?.operationId ?? value?.runId ?? value?.jobId ?? value?.task_id ?? value?.taskId ?? null;
const timestampOf = value => value?.timestamp ?? value?.createdAt ?? value?.created_at ?? value?.updatedAt ?? value?.updated_at ?? value?.startedAt ?? value?.started_at ?? null;
const statusOf = value => String(value?.status ?? value?.state ?? value?.result ?? 'unknown').toLowerCase();
const ACTIVE_STATUSES = new Set(['active', 'creating', 'generating', 'in_progress', 'pending', 'processing', 'queued', 'rendering', 'running', 'started', 'working']);
const COMPLETE_STATUSES = new Set(['complete', 'completed', 'success', 'succeeded', 'applied', 'done']);
const ERROR_STATUSES = new Set(['error', 'failed', 'cancelled', 'canceled', 'stopped']);
const IDLE_STATUSES = new Set(['idle']);

function snapshotFrom(store) {
  const state = typeof store?.getState === 'function' ? store.getState() : store?.state ?? store ?? {};
  return state?.snapshot ?? state?.studio?.snapshot ?? state;
}

function invoke(store, method, ...args) {
  const actions = store?.actions ?? {};
  const fn = actions[method] ?? store?.[method];
  return typeof fn === 'function' ? fn.apply(actions[method] ? actions : store, args) : undefined;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = String(text);
  return node;
}

function entityReference(entry) {
  const entity = entry?.entity ?? entry?.target ?? entry?.subject ?? {};
  for (const kind of ['shot', 'clip', 'take', 'scene']) {
    const id = entry?.[`${kind}Id`] ?? entry?.[`${kind}_id`] ?? entity?.[`${kind}Id`] ?? entity?.[`${kind}_id`] ?? (entity?.type === kind ? entity?.id : null);
    if (id) return { kind, id };
  }
  return null;
}

function groupFor(entry, source) {
  if (source === 'edit') return 'studio';
  if (source === 'agent') return 'copilot';
  if (source === 'job' || source === 'workflow') return 'workflow';
  const hint = String(entry?.source ?? entry?.category ?? entry?.origin ?? entry?.actor ?? entry?.type ?? '').toLowerCase();
  if (hint.includes('agent') || hint.includes('copilot')) return 'copilot';
  if (hint.includes('edit') || hint.includes('canvas') || hint.includes('clip') || hint.includes('take')) return 'studio';
  return 'workflow';
}

function normalizeEntry(entry, source, index) {
  const reference = entityReference(entry);
  const group = groupFor(entry, source);
  const fallback = group === 'copilot' ? 'Copilot update' : group === 'studio' ? 'Studio edit' : 'Workflow update';
  return {
    raw: entry,
    source,
    group,
    key: `${source}-${valueId(entry) ?? index}`,
    title: entry?.title ?? entry?.label ?? entry?.message ?? entry?.action ?? entry?.type ?? fallback,
    detail: entry?.description ?? entry?.detail ?? entry?.summary ?? entry?.stage_label ?? entry?.current_node ?? '',
    status: statusOf(entry),
    timestamp: timestampOf(entry),
    reference,
  };
}

function workflowJobs(snapshot, progress) {
  const jobs = asList(snapshot?.jobs);
  const progressId = valueId(progress);
  if (progress && !jobs.some(job => String(valueId(job)) === String(progressId))) {
    jobs.unshift({ ...progress, id: progressId ?? 'workflow-progress', title: progress?.stage_label ?? progress?.current_node ?? 'Production workflow' });
  }
  return jobs;
}

function collect(snapshot, progress) {
  const groups = [
    ['activity', snapshot?.activity],
    ['edit', snapshot?.editOperations ?? snapshot?.edit_operations],
    ['agent', snapshot?.agentRuns ?? snapshot?.agent_runs],
    ['job', workflowJobs(snapshot, progress)],
  ];
  return groups.flatMap(([source, values]) => asList(values).map((entry, index) => normalizeEntry(entry, source, index))).sort((a, b) => {
    const aTime = a.timestamp ? new Date(a.timestamp).getTime() : 0;
    const bTime = b.timestamp ? new Date(b.timestamp).getTime() : 0;
    return (Number.isFinite(bTime) ? bTime : 0) - (Number.isFinite(aTime) ? aTime : 0);
  });
}

function formatTime(value) {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }).format(date);
}

function itemPercent(item) {
  let value = Number(item?.percent ?? item?.progress);
  if (!Number.isFinite(value)) return null;
  if (value > 0 && value <= 1) value *= 100;
  return Math.max(0, Math.min(100, value));
}

function percentOf(progress, jobs) {
  const candidates = [progress, ...jobs];
  for (const item of candidates) {
    const value = itemPercent(item);
    if (value !== null) return value;
  }
  const statuses = candidates.map(statusOf);
  return statuses.some(status => COMPLETE_STATUSES.has(status)) ? 100 : 0;
}

function productionSummary(snapshot, progress, jobs) {
  const candidates = [progress, ...jobs].filter(Boolean);
  const statuses = candidates.map(statusOf);
  const progressStatus = progress ? statusOf(progress) : null;
  const failed = progressStatus
    ? ERROR_STATUSES.has(progressStatus)
    : statuses.some(status => ERROR_STATUSES.has(status));
  const running = progressStatus
    ? ACTIVE_STATUSES.has(progressStatus)
    : statuses.some(status => ACTIVE_STATUSES.has(status));
  const idle = progressStatus
    ? IDLE_STATUSES.has(progressStatus)
    : Boolean(candidates.length) && statuses.every(status => IDLE_STATUSES.has(status) || status === 'unknown');
  const percent = percentOf(progress, jobs);
  const current = candidates.find(item => ACTIVE_STATUSES.has(statusOf(item))) ?? progress ?? jobs[0];
  const state = failed ? 'error' : running ? 'running' : idle ? 'idle' : 'complete';
  const stage = state === 'complete'
    ? (jobs.length ? 'All jobs finished' : 'Up to date')
    : state === 'error'
      ? 'Job needs attention'
      : state === 'idle'
        ? current?.stage_label ?? current?.current_node ?? 'Ready to continue'
        : current?.stage_label ?? current?.current_node ?? current?.title ?? current?.name ?? 'Working on production';
  return {
    state,
    label: state === 'error' ? 'Attention' : state === 'running' ? 'Running' : state === 'idle' ? 'Idle' : 'Complete',
    percent,
    stage,
  };
}

function renderProgress(summary) {
  const progress = element('div', 'production-progress');
  const labels = element('div', 'production-progress__labels');
  labels.append(element('span', '', summary.stage), element('span', '', `${Math.round(summary.percent)}%`));
  const track = element('div', 'production-progress__track');
  track.setAttribute('role', 'progressbar');
  track.setAttribute('aria-label', summary.stage);
  track.setAttribute('aria-valuemin', '0');
  track.setAttribute('aria-valuemax', '100');
  track.setAttribute('aria-valuenow', String(Math.round(summary.percent)));
  const fill = element('span', 'production-progress__fill');
  fill.style.width = `${summary.percent}%`;
  track.append(fill);
  progress.append(labels, track);
  return progress;
}

function renderState(kind, title, detail, actionLabel, actionName = 'collapse') {
  const state = element('div', `production-state production-state--${kind}`);
  state.setAttribute('role', kind === 'error' ? 'alert' : 'status');
  const icon = element('span', 'production-state__icon', kind === 'error' ? '!' : '○');
  icon.setAttribute('aria-hidden', 'true');
  const copy = element('span', 'production-state__copy');
  copy.append(element('strong', '', title), element('span', '', detail));
  state.append(icon, copy);
  if (actionLabel) {
    const action = element('button', 'production-state__action', actionLabel);
    action.type = 'button';
    action.dataset.shelfAction = actionName;
    state.append(action);
  }
  return state;
}

function renderLoading() {
  const loading = element('div', 'production-loading');
  loading.setAttribute('role', 'status');
  loading.setAttribute('aria-label', 'Loading production activity');
  loading.append(element('span', 'production-skeleton'), element('span', 'production-skeleton production-skeleton--short'));
  return loading;
}

function renderEntry(entry) {
  const item = element('li', 'production-entry');
  item.dataset.status = entry.status;
  const content = entry.reference ? element('button', 'production-entry__content') : element('div', 'production-entry__content');
  if (entry.reference) {
    content.type = 'button';
    content.dataset.entityKind = entry.reference.kind;
    content.dataset.entityId = entry.reference.id;
    content.setAttribute('aria-label', `${entry.title}; select ${entry.reference.kind}`);
  }
  const top = element('span', 'production-entry__top');
  top.append(element('strong', 'production-entry__title', entry.title));
  const meta = element('span', 'production-entry__meta');
  if (entry.status !== 'unknown') meta.append(element('span', 'production-entry__status', entry.status));
  if (entry.timestamp) meta.append(element('time', 'production-entry__time', formatTime(entry.timestamp)));
  if (meta.children.length) top.append(meta);
  content.append(top);
  if (entry.detail && entry.detail !== entry.title) content.append(element('span', 'production-entry__detail', entry.detail));
  const percent = entry.source === 'job' ? itemPercent(entry.raw) : null;
  if (percent !== null) {
    const progress = element('span', 'production-entry__progress');
    const fill = element('span', 'production-entry__progress-fill');
    fill.style.width = `${percent}%`;
    progress.setAttribute('aria-label', `${Math.round(percent)}% complete`);
    progress.append(fill);
    content.append(progress);
  }
  item.append(content);
  return item;
}

function renderDrawer(entries, error) {
  const drawer = element('div', 'production-drawer');
  drawer.id = 'studio-production-activity';
  drawer.setAttribute('aria-label', 'Production activity');
  const header = element('header', 'production-drawer__header');
  const heading = element('span', 'production-drawer__title');
  heading.append(element('strong', '', 'Production activity'), element('span', '', entries.length ? `${entries.length} recent updates` : 'Status and history'));
  const close = element('button', 'production-drawer__close', 'Close');
  close.type = 'button';
  close.dataset.shelfAction = 'collapse';
  header.append(heading, close);
  drawer.append(header);
  if (error) {
    drawer.append(renderState('error', 'Could not refresh activity', error?.message ?? 'Check the connection and try again.', 'Retry', 'retry'));
    return drawer;
  }
  if (!entries.length) {
    drawer.append(renderState('empty', 'No activity yet', 'Workflow jobs, Studio edits, and Copilot actions will appear here.', 'Close'));
    return drawer;
  }
  const labels = { workflow: 'Workflow', studio: 'Studio edits', copilot: 'Copilot' };
  Object.keys(labels).forEach(groupName => {
    const groupEntries = entries.filter(entry => entry.group === groupName);
    if (!groupEntries.length) return;
    const section = element('section', 'production-group');
    const heading = element('div', 'production-group__heading');
    heading.append(element('h3', '', labels[groupName]), element('span', '', String(groupEntries.length)));
    const list = element('ol', 'production-group__list');
    groupEntries.forEach(entry => list.append(renderEntry(entry)));
    section.append(heading, list);
    drawer.append(section);
  });
  return drawer;
}

function renderShelf(root, snapshot, progress, expanded, error, loading) {
  const jobs = workflowJobs(snapshot, progress);
  const entries = collect(snapshot, progress);
  const summary = productionSummary(snapshot, progress, jobs);
  const shelf = element('section', 'production-shelf');
  shelf.dataset.expanded = String(expanded);
  shelf.dataset.status = summary.state;
  const bar = element('div', 'production-shelf__bar');
  const toggle = element('button', 'production-shelf__toggle');
  toggle.type = 'button';
  toggle.dataset.shelfAction = 'toggle';
  toggle.setAttribute('aria-expanded', String(expanded));
  toggle.setAttribute('aria-controls', 'studio-production-activity');
  toggle.setAttribute('aria-label', `${summary.label}; ${jobs.length} ${jobs.length === 1 ? 'job' : 'jobs'}; ${expanded ? 'hide' : 'show'} production activity`);
  const chip = element('span', 'production-summary-chip', summary.label);
  chip.dataset.status = summary.state;
  const jobCount = element('span', 'production-jobs-count', `${jobs.length} ${jobs.length === 1 ? 'job' : 'jobs'}`);
  const activityLabel = element('span', 'production-activity-label', 'Activity');
  const chevron = element('span', 'production-shelf__chevron', '⌃');
  chevron.setAttribute('aria-hidden', 'true');
  toggle.append(chip, jobCount, activityLabel, chevron);
  bar.append(toggle, renderProgress(summary));
  shelf.append(bar);
  const drawer = loading ? renderLoading() : renderDrawer(entries, error);
  drawer.hidden = !expanded;
  shelf.append(drawer);
  root.replaceChildren(shelf);
}

/** Mount the compact Studio production status shelf. */
export function mount({ root, store, api, jobsRoot = document.getElementById('studio-jobs') }) {
  if (!root) return { destroy() {} };
  let progress = null;
  let progressError = null;
  let expanded = false;
  let loading = false;
  let destroyed = false;
  let activeTaskId = valueId(snapshotFrom(store)?.project);

  if (jobsRoot) {
    jobsRoot.replaceChildren();
    jobsRoot.hidden = true;
  }

  const render = () => {
    if (destroyed) return;
    const focusedAction = root.contains(document.activeElement) ? document.activeElement?.dataset?.shelfAction : null;
    const snapshot = snapshotFrom(store);
    activeTaskId = valueId(snapshot?.project) ?? activeTaskId;
    renderShelf(root, snapshot, progress, expanded, progressError, loading);
    if (focusedAction) root.querySelector(`[data-shelf-action="${focusedAction}"]`)?.focus({ preventScroll: true });
  };
  const retryProgress = async () => {
    if (loading) return;
    if (!activeTaskId || typeof api?.getProgress !== 'function') {
      progressError = new Error('Automatic retry is still active. Check the connection and try again shortly.');
      render();
      return;
    }
    loading = true;
    progressError = null;
    render();
    try {
      progress = await api.getProgress(activeTaskId);
    } catch (error) {
      progressError = error instanceof Error ? error : new Error('The production status feed could not be refreshed.');
    } finally {
      loading = false;
      render();
    }
  };
  const onClick = event => {
    const entity = event.target.closest('[data-entity-kind][data-entity-id]');
    if (entity && root.contains(entity)) {
      const kind = entity.dataset.entityKind;
      invoke(store, `select${kind[0].toUpperCase()}${kind.slice(1)}`, entity.dataset.entityId);
      return;
    }
    const action = event.target.closest('[data-shelf-action]');
    const clickedBar = event.target.closest('.production-shelf__bar');
    if ((!action || !root.contains(action)) && (!clickedBar || !root.contains(clickedBar))) return;
    if (action?.dataset.shelfAction === 'toggle' || (!action && clickedBar)) expanded = !expanded;
    if (action?.dataset.shelfAction === 'collapse') expanded = false;
    if (action?.dataset.shelfAction === 'retry') {
      void retryProgress();
      return;
    }
    render();
  };
  const onKeyDown = event => {
    if (event.key !== 'Escape' || !expanded) return;
    expanded = false;
    render();
    root.querySelector('[data-shelf-action="toggle"]')?.focus();
  };
  const onProgress = event => {
    activeTaskId = event.detail?.taskId ?? activeTaskId;
    progress = event.detail?.progress ?? event.detail ?? null;
    progressError = null;
    loading = false;
    render();
  };
  const onProgressError = event => {
    activeTaskId = event.detail?.taskId ?? activeTaskId;
    progressError = event.detail?.error ?? new Error('The production status feed could not be refreshed.');
    loading = false;
    render();
  };
  const onTeardown = () => {
    progress = null;
    progressError = null;
    expanded = false;
    loading = true;
    render();
  };
  const unsubscribe = typeof store?.subscribe === 'function' ? store.subscribe(render) : () => {};
  root.addEventListener('click', onClick);
  root.addEventListener('keydown', onKeyDown);
  document.addEventListener('studio:progress', onProgress);
  document.addEventListener('studio:progress-error', onProgressError);
  document.addEventListener('studio:project-teardown', onTeardown);
  render();

  return {
    destroy() {
      if (destroyed) return;
      destroyed = true;
      if (typeof unsubscribe === 'function') unsubscribe();
      root.removeEventListener('click', onClick);
      root.removeEventListener('keydown', onKeyDown);
      document.removeEventListener('studio:progress', onProgress);
      document.removeEventListener('studio:progress-error', onProgressError);
      document.removeEventListener('studio:project-teardown', onTeardown);
      root.replaceChildren();
      if (jobsRoot) jobsRoot.hidden = false;
    },
  };
}

export default { mount };
