const asList = value => Array.isArray(value) ? [...value] : value && typeof value === 'object' ? Object.values(value) : [];
const valueId = value => value?.id ?? value?.activityId ?? value?.operationId ?? value?.runId ?? value?.jobId ?? value?.task_id ?? value?.taskId ?? null;
const timestampOf = value => value?.timestamp ?? value?.createdAt ?? value?.created_at ?? value?.updatedAt ?? value?.updated_at ?? value?.startedAt ?? value?.started_at ?? null;
const statusOf = value => String(value?.status ?? value?.state ?? value?.result ?? 'unknown').toLowerCase();
const ACTIVE_STATUSES = new Set(['active', 'creating', 'generating', 'pending', 'processing', 'queued', 'rendering', 'running', 'started', 'working']);
const COMPLETE_STATUSES = new Set(['complete', 'completed', 'success', 'succeeded', 'applied', 'done']);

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

function percentOf(progress, jobs) {
  const candidates = [progress, ...jobs];
  for (const item of candidates) {
    let value = Number(item?.percent ?? item?.progress);
    if (!Number.isFinite(value)) continue;
    if (value > 0 && value <= 1) value *= 100;
    return Math.max(0, Math.min(100, value));
  }
  const statuses = candidates.map(statusOf);
  return statuses.some(status => COMPLETE_STATUSES.has(status)) ? 100 : 0;
}

function productionSummary(snapshot, progress, jobs) {
  const statuses = [progress, ...jobs].filter(Boolean).map(statusOf);
  const running = statuses.some(status => ACTIVE_STATUSES.has(status)) || Boolean(progress && !COMPLETE_STATUSES.has(statusOf(progress)) && !['error', 'failed', 'cancelled', 'canceled'].includes(statusOf(progress)));
  const percent = percentOf(progress, jobs);
  const current = [progress, ...jobs].find(item => ACTIVE_STATUSES.has(statusOf(item))) ?? progress ?? jobs[0];
  return {
    state: running ? 'running' : 'complete',
    label: running ? 'Running' : 'Complete',
    percent,
    stage: current?.stage_label ?? current?.current_node ?? current?.title ?? current?.name ?? snapshot?.project?.status ?? 'Production status',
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

function renderState(kind, title, detail, actionLabel) {
  const state = element('div', `production-state production-state--${kind}`);
  state.setAttribute('role', kind === 'error' ? 'alert' : 'status');
  const icon = element('span', 'production-state__icon', kind === 'error' ? '!' : kind === 'loading' ? '…' : '○');
  icon.setAttribute('aria-hidden', 'true');
  const copy = element('span', 'production-state__copy');
  copy.append(element('strong', '', title), element('span', '', detail));
  state.append(icon, copy);
  if (actionLabel) {
    const action = element('button', 'production-state__action', actionLabel);
    action.type = 'button';
    action.dataset.shelfAction = kind === 'error' ? 'dismiss-error' : 'collapse';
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
  if (entry.timestamp) top.append(element('time', 'production-entry__time', formatTime(entry.timestamp)));
  content.append(top);
  if (entry.detail && entry.detail !== entry.title) content.append(element('span', 'production-entry__detail', entry.detail));
  item.append(content);
  return item;
}

function renderDrawer(entries, error) {
  const drawer = element('div', 'production-drawer');
  drawer.id = 'studio-production-activity';
  drawer.setAttribute('aria-label', 'Production activity');
  if (error) {
    drawer.append(renderState('error', 'Activity temporarily unavailable', error?.message ?? 'The status feed will retry automatically.', 'Dismiss'));
    return drawer;
  }
  if (!entries.length) {
    drawer.append(renderState('empty', 'No production activity yet', 'Workflow, Studio edits, and Copilot actions will appear here.', 'Close'));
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
export function mount({ root, store, jobsRoot = document.getElementById('studio-jobs') }) {
  if (!root) return { destroy() {} };
  let progress = null;
  let progressError = null;
  let expanded = false;
  let loading = false;
  let destroyed = false;

  if (jobsRoot) {
    jobsRoot.replaceChildren();
    jobsRoot.hidden = true;
  }

  const render = () => {
    if (destroyed) return;
    renderShelf(root, snapshotFrom(store), progress, expanded, progressError, loading);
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
    if (action?.dataset.shelfAction === 'dismiss-error') progressError = null;
    render();
  };
  const onKeyDown = event => {
    if (event.key !== 'Escape' || !expanded) return;
    expanded = false;
    render();
    root.querySelector('[data-shelf-action="toggle"]')?.focus();
  };
  const onProgress = event => {
    progress = event.detail?.progress ?? event.detail ?? null;
    progressError = null;
    loading = false;
    render();
  };
  const onProgressError = event => {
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
