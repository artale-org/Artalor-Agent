const asList = value => Array.isArray(value) ? value : value && typeof value === 'object' ? Object.values(value) : [];
const valueId = value => value?.id ?? value?.activityId ?? value?.operationId ?? value?.runId ?? value?.jobId ?? null;
const timestampOf = value => value?.timestamp ?? value?.createdAt ?? value?.created_at ?? value?.updatedAt ?? value?.updated_at ?? value?.startedAt ?? value?.started_at ?? null;
const statusOf = value => String(value?.status ?? value?.state ?? value?.result ?? 'unknown').toLowerCase();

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
  const shotId = entry?.shotId ?? entry?.shot_id ?? entity?.shotId ?? entity?.shot_id ?? (entity?.type === 'shot' ? entity?.id : null);
  const clipId = entry?.clipId ?? entry?.clip_id ?? entity?.clipId ?? entity?.clip_id ?? (entity?.type === 'clip' ? entity?.id : null);
  return shotId ? { kind: 'shot', id: shotId } : clipId ? { kind: 'clip', id: clipId } : null;
}

function normalizeEntry(entry, source, index) {
  const reference = entityReference(entry);
  const title = entry?.title ?? entry?.label ?? entry?.message ?? entry?.action ?? entry?.type ?? `${source} update`;
  const detail = entry?.description ?? entry?.detail ?? entry?.summary ?? entry?.current_node ?? entry?.stage_label ?? '';
  return {
    raw: entry,
    source,
    key: `${source}-${valueId(entry) ?? index}`,
    title,
    detail,
    status: statusOf(entry),
    timestamp: timestampOf(entry),
    reference,
  };
}

function collect(snapshot, legacyProgress) {
  const groups = [
    ['activity', snapshot?.activity],
    ['edit', snapshot?.editOperations ?? snapshot?.edit_operations],
    ['agent', snapshot?.agentRuns ?? snapshot?.agent_runs],
  ];
  const entries = groups.flatMap(([source, values]) => asList(values).map((entry, index) => normalizeEntry(entry, source, index)));
  if (legacyProgress) entries.push(normalizeEntry(legacyProgress, 'workflow', 0));
  return entries.sort((a, b) => {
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

function renderProgress(progress) {
  const card = element('section', 'activity-progress');
  card.setAttribute('aria-label', 'Workflow progress');
  const header = element('div', 'activity-progress__header');
  const label = element('strong', '', progress?.stage_label ?? progress?.current_node ?? 'Workflow');
  const percentage = Number.isFinite(Number(progress?.percent)) ? Math.max(0, Math.min(100, Number(progress.percent))) : 0;
  header.append(label, element('span', '', `${Math.round(percentage)}%`));
  const track = element('div', 'activity-progress__track');
  track.setAttribute('role', 'progressbar');
  track.setAttribute('aria-valuemin', '0');
  track.setAttribute('aria-valuemax', '100');
  track.setAttribute('aria-valuenow', String(percentage));
  const fill = element('span', 'activity-progress__fill');
  fill.style.width = `${percentage}%`;
  track.append(fill);
  card.dataset.status = statusOf(progress);
  card.append(header, track);
  return card;
}

function renderActivity(root, snapshot, progress) {
  root.replaceChildren();
  const entries = collect(snapshot, progress);
  if (progress) root.append(renderProgress(progress));
  if (!entries.length) {
    root.append(element('p', 'activity-empty', 'No activity yet. Edits and agent runs will appear here.'));
    return;
  }
  const list = element('ol', 'activity-list');
  entries.forEach(entry => {
    const item = element('li', 'activity-item');
    item.dataset.source = entry.source;
    item.dataset.status = entry.status;
    const content = entry.reference ? element('button', 'activity-item__content') : element('div', 'activity-item__content');
    if (entry.reference) {
      content.type = 'button';
      content.dataset.entityKind = entry.reference.kind;
      content.dataset.entityId = entry.reference.id;
      content.setAttribute('aria-label', `${entry.title}; select ${entry.reference.kind}`);
    }
    const heading = element('span', 'activity-item__title', entry.title);
    const meta = element('span', 'activity-item__meta');
    meta.append(element('span', 'activity-item__source', entry.source));
    if (entry.timestamp) meta.append(element('time', '', formatTime(entry.timestamp)));
    content.append(heading, meta);
    if (entry.detail && entry.detail !== entry.title) content.append(element('span', 'activity-item__detail', entry.detail));
    item.append(content);
    list.append(item);
  });
  root.append(list);
}

function renderJobs(root, snapshot, progress) {
  if (!root) return;
  root.replaceChildren();
  const jobs = asList(snapshot?.jobs);
  if (progress && !jobs.some(job => String(valueId(job)) === String(progress.task_id ?? progress.taskId))) {
    jobs.unshift({ ...progress, id: progress.task_id ?? progress.taskId ?? 'legacy-workflow', title: 'Workflow' });
  }
  if (!jobs.length) {
    root.append(element('p', 'activity-empty', 'No active jobs.'));
    return;
  }
  const list = element('ul', 'job-list');
  jobs.forEach(job => {
    const item = element('li', 'job-item');
    item.dataset.status = statusOf(job);
    const top = element('div', 'job-item__header');
    top.append(element('strong', '', job?.title ?? job?.name ?? job?.type ?? 'Job'));
    top.append(element('span', 'job-status', statusOf(job)));
    item.append(top);
    const detail = job?.stage_label ?? job?.current_node ?? job?.message;
    if (detail) item.append(element('p', 'job-item__detail', detail));
    const percent = Number(job?.percent ?? job?.progress);
    if (Number.isFinite(percent)) item.append(renderProgress({ ...job, percent }));
    list.append(item);
  });
  root.append(list);
}

/** Mount the Studio activity and jobs projection. */
export function mount({ root, store, jobsRoot = document.getElementById('studio-jobs') }) {
  if (!root) return { destroy() {} };
  let progress = null;
  let destroyed = false;

  const render = () => {
    if (destroyed) return;
    const snapshot = snapshotFrom(store);
    renderActivity(root, snapshot, progress);
    renderJobs(jobsRoot, snapshot, progress);
  };
  const onClick = event => {
    const target = event.target.closest('[data-entity-kind][data-entity-id]');
    if (!target || !root.contains(target)) return;
    const kind = target.dataset.entityKind;
    const method = `select${kind[0].toUpperCase()}${kind.slice(1)}`;
    invoke(store, method, target.dataset.entityId);
  };
  const onProgress = event => {
    progress = event.detail?.progress ?? event.detail ?? null;
    render();
  };
  const onTeardown = () => { progress = null; };
  const unsubscribe = typeof store?.subscribe === 'function' ? store.subscribe(render) : () => {};
  root.addEventListener('click', onClick);
  document.addEventListener('studio:progress', onProgress);
  document.addEventListener('studio:project-teardown', onTeardown);
  render();

  return {
    destroy() {
      if (destroyed) return;
      destroyed = true;
      if (typeof unsubscribe === 'function') unsubscribe();
      root.removeEventListener('click', onClick);
      document.removeEventListener('studio:progress', onProgress);
      document.removeEventListener('studio:project-teardown', onTeardown);
      root.replaceChildren();
      if (jobsRoot) jobsRoot.replaceChildren();
    },
  };
}

export default { mount };
