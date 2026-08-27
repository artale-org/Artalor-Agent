import { buildPlan } from './plan-builder.js';

const asList = value => Array.isArray(value) ? value : value && typeof value === 'object' ? Object.values(value) : [];
const idOf = value => value?.id ?? value?.runId ?? value?.agentRunId ?? null;
const runStatus = run => String(run?.status ?? run?.state ?? 'planned').toLowerCase();
const editableStatus = status => ['planned', 'pending', 'draft'].includes(status);

function node(tag, className, text) {
  const value = document.createElement(tag);
  if (className) value.className = className;
  if (text !== undefined) value.textContent = String(text);
  return value;
}

function stateFrom(store) {
  const state = store?.getState?.() ?? store?.state ?? store ?? {};
  return { snapshot: state.snapshot ?? state.studio?.snapshot ?? {}, selection: state.selection ?? state.studio?.selection ?? {} };
}

function invoke(store, name, ...args) {
  const actions = store?.actions ?? {};
  const fn = actions[name] ?? store?.[name];
  return typeof fn === 'function' ? fn.apply(actions[name] ? actions : store, args) : undefined;
}

function requestId(prefix = 'copilot') {
  return globalThis.crypto?.randomUUID?.() || `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

function taskIdFor(snapshot, selection) {
  return snapshot?.project?.taskId ?? snapshot?.project?.task_id ?? snapshot?.project?.id ?? snapshot?.taskId ?? selection?.projectId ?? 'studio';
}

function applyResult(store, result) {
  const payload = result?.result ?? result;
  const snapshot = payload?.snapshot ?? payload?.data?.snapshot;
  if (snapshot) invoke(store, 'replaceSnapshot', snapshot, payload?.selection);
  else if (payload?.selection) invoke(store, 'applyCommandResult', payload);
}

/** Only integration point for Copilot writes. No provider or generation route is called. */
async function sendCommand(api, store, type, payload) {
  if (typeof api?.command !== 'function') throw new Error('Copilot command API is unavailable.');
  const { snapshot, selection } = stateFrom(store);
  const id = requestId('copilot-command');
  let result;
  if (api.command.length <= 1 && typeof api.getSnapshot === 'function') {
    result = await api.command({ type, payload }, { requestId: id, expectedRevision: snapshot.revision });
  } else {
    result = await api.command(taskIdFor(snapshot, selection), {
      requestId: id,
      expectedRevision: snapshot.revision,
      command: { type, payload },
    });
  }
  applyResult(store, result);
  return result;
}

function entityButton(entity, store, compact = false) {
  const label = entity.label ?? entity.id;
  const kind = String(entity.kind || 'item');
  const button = node('button', `copilot-entity-ref${compact ? ' copilot-entity-ref--compact' : ''}`, `${kind[0].toUpperCase()}${kind.slice(1)} · ${label}`);
  button.type = 'button';
  button.dataset.entityKind = entity.kind;
  button.dataset.entityId = entity.id;
  button.title = `${entity.kind}: ${label}`;
  button.setAttribute('aria-label', `Select ${entity.kind} ${label}`);
  button.addEventListener('click', () => {
    const method = `select${entity.kind[0].toUpperCase()}${entity.kind.slice(1)}`;
    invoke(store, method, entity.id);
  });
  return button;
}

function normalizedOperations(run) {
  return asList(run?.proposedOperations ?? run?.proposed_operations ?? run?.operations).map((operation, index) => ({
    ...operation,
    id: String(operation?.id ?? operation?.operationId ?? `op-${index + 1}`),
    type: operation?.type ?? operation?.command?.type ?? 'unknown',
    payload: operation?.payload ?? operation?.command?.payload ?? {},
  }));
}

function normalizedEntities(run, operations) {
  const values = asList(run?.affectedEntities ?? run?.affected_entities);
  const fromOperations = operations.flatMap(operation => asList(operation.affectedEntities ?? operation.affected_entities));
  const unique = new Map();
  [...values, ...fromOperations].forEach(entity => {
    const kind = entity?.kind ?? entity?.type;
    const id = entity?.id ?? entity?.entityId;
    if (kind && id !== undefined && id !== null) unique.set(`${kind}:${id}`, { ...entity, kind, id: String(id) });
  });
  return [...unique.values()];
}

function operationEntities(operation, fallback) {
  const entities = asList(operation.affectedEntities ?? operation.affected_entities);
  return entities.length ? entities.map(entity => ({
    ...entity,
    kind: entity.kind ?? entity.type,
    id: String(entity.id ?? entity.entityId),
  })).filter(entity => entity.kind && entity.id !== 'undefined') : fallback;
}

function formatTime(value) {
  const date = new Date(value || 0);
  return Number.isNaN(date.getTime()) ? '' : new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }).format(date);
}

function statusLabel(status) {
  return ({ planned: 'Awaiting approval', pending: 'Awaiting approval', draft: 'Draft', applied: 'Applied to project', rejected: 'Rejected · no changes', error: 'Needs attention' })[status] ?? status;
}

function operationLabel(type) {
  const labels = {
    'shot.update': 'Update shot',
    'take.select': 'Select take',
    'clip.move': 'Move clip',
    'clip.trim': 'Trim clip',
    'canvas.node.move': 'Move card',
  };
  return labels[type] ?? String(type || 'Operation').split('.').map(part => part[0]?.toUpperCase() + part.slice(1)).join(' ');
}

function contextHeader(host, snapshot, selection, store) {
  host.replaceChildren();
  const plan = buildPlan({ mode: 'ask', snapshot, selection });
  const entities = plan.affectedEntities.filter(entity => entity.kind !== 'project');
  const workspace = String(selection.workspace || 'board');
  const copy = node('div', 'copilot-scope__copy');
  const primary = entities.at(-1);
  const workspaceLabel = workspace[0].toUpperCase() + workspace.slice(1);
  copy.append(
    node('span', 'copilot-eyebrow', 'Working in'),
    node('strong', 'copilot-scope__title', primary ? `${workspaceLabel} · ${primary.kind}` : workspaceLabel),
  );
  const summary = primary?.label ?? 'Project scope · select an item to focus';
  copy.append(node('span', 'copilot-scope__summary', summary));
  host.append(copy);

  if (entities.length) {
    const details = node('details', 'copilot-scope__details');
    const trigger = node('summary', '', `${entities.length} selected`);
    const refs = node('div', 'copilot-scope__entities');
    entities.forEach(entity => refs.append(entityButton(entity, store)));
    details.append(trigger, refs);
    host.append(details);
  }
}

function detailBlock(operation) {
  const details = node('details', 'copilot-operation__details');
  details.append(node('summary', '', 'Operation details'));
  const payload = node('code', 'copilot-operation__payload', JSON.stringify(operation.payload, null, 2));
  details.append(payload);
  return details;
}

function planCard(run, store, handlers, selectedIds, index) {
  const operations = normalizedOperations(run);
  const entities = normalizedEntities(run, operations);
  const status = runStatus(run);
  const editable = editableStatus(status);
  const card = node('article', 'copilot-plan-card');
  card.dataset.status = status;
  card.dataset.runId = String(idOf(run));

  const header = node('header', 'copilot-plan-card__header');
  const marker = node('span', 'copilot-timeline-marker');
  marker.setAttribute('aria-hidden', 'true');
  const headingWrap = node('div', 'copilot-plan-card__heading');
  const meta = node('div', 'copilot-plan-card__meta');
  meta.append(node('time', 'copilot-plan-card__time', formatTime(run.updatedAt ?? run.createdAt)), node('span', 'copilot-status', statusLabel(status)));
  headingWrap.append(node('strong', 'copilot-plan-card__title', run.title ?? (run.mode === 'ask' ? 'Local context answer' : 'Review draft')), meta);
  header.append(marker, headingWrap);
  card.append(header);

  const request = node('div', 'copilot-request');
  request.append(node('span', 'copilot-eyebrow', run.mode === 'ask' ? 'Question' : 'Request'), node('p', 'copilot-plan-card__prompt', run.prompt || 'Untitled request'));
  card.append(request);
  if (run.answer) card.append(node('p', 'copilot-plan-card__answer', run.answer));

  if (status === 'applied' || status === 'rejected') {
    const confirmation = node('div', 'copilot-result');
    confirmation.dataset.result = status;
    confirmation.append(
      node('strong', '', status === 'applied' ? 'Changes applied' : 'Draft rejected'),
      node('span', '', status === 'applied'
        ? `${operations.length} ${operations.length === 1 ? 'step was' : 'steps were'} saved to the project.`
        : 'No proposed changes were applied.'),
    );
    card.append(confirmation);
  }

  if (operations.length) {
    const fieldset = node('fieldset', 'copilot-operations');
    const legend = node('legend', '', editable ? `${operations.length} ${operations.length === 1 ? 'step' : 'steps'} ready for approval` : `${operations.length} ${operations.length === 1 ? 'step' : 'steps'}`);
    fieldset.append(legend);
    operations.forEach((operation, operationIndex) => {
      const step = node('div', 'copilot-operation');
      const control = node('label', 'copilot-operation__control');
      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox';
      checkbox.name = `operation-${idOf(run)}`;
      checkbox.value = operation.id;
      checkbox.checked = selectedIds.has(operation.id);
      checkbox.disabled = !editable || handlers.pending;
      checkbox.addEventListener('change', () => handlers.toggle(operation.id, checkbox.checked));
      control.append(checkbox, node('span', 'copilot-operation__number', String(operationIndex + 1)));

      const copy = node('div', 'copilot-operation__copy');
      const operationHeading = node('div', 'copilot-operation__heading');
      operationHeading.append(node('strong', '', operation.summary ?? operationLabel(operation.type)), node('span', 'copilot-operation__badge', operationLabel(operation.type)));
      copy.append(operationHeading);
      const refs = node('div', 'copilot-operation__entities');
      operationEntities(operation, entities).forEach(entity => refs.append(entityButton(entity, store, true)));
      if (refs.childElementCount) copy.append(refs);
      copy.append(detailBlock(operation));
      step.append(control, copy);
      fieldset.append(step);
    });
    card.append(fieldset);
  } else if (run.mode !== 'ask') {
    const noOperation = node('div', 'copilot-inline-state');
    noOperation.append(node('strong', '', 'No supported operation'), node('span', '', 'Adjust the request or select a specific shot, take, or clip.'));
    card.append(noOperation);
  }

  const warnings = asList(run.warnings);
  if (warnings.length || entities.length) {
    const details = node('details', 'copilot-plan-details');
    const summaryParts = [];
    if (entities.length) summaryParts.push(`${entities.length} affected`);
    if (warnings.length) summaryParts.push(`${warnings.length} ${warnings.length === 1 ? 'note' : 'notes'}`);
    details.append(node('summary', '', summaryParts.join(' · ')));
    if (entities.length) {
      const refs = node('div', 'copilot-plan-card__entities');
      entities.forEach(entity => refs.append(entityButton(entity, store)));
      details.append(refs);
    }
    if (warnings.length) {
      const warningList = node('ul', 'copilot-warnings');
      warnings.forEach(warning => warningList.append(node('li', '', warning)));
      details.append(warningList);
    }
    details.append(node('p', 'copilot-cost', run.estimatedCost ?? run.estimated_cost ?? 'No media generation cost'));
    card.append(details);
  }

  if (editable) {
    const actions = node('div', 'copilot-plan-card__actions');
    const reject = node('button', 'copilot-button copilot-button--quiet', 'Reject');
    reject.type = 'button';
    reject.disabled = handlers.pending;
    reject.title = 'Reject draft without applying changes';
    reject.addEventListener('click', handlers.reject);
    actions.append(reject);
    if (operations.length) {
      const selectedCount = selectedIds.size;
      const apply = node('button', 'copilot-button copilot-button--primary', selectedCount ? `Apply ${selectedCount} ${selectedCount === 1 ? 'step' : 'steps'}` : 'Select a step');
      apply.type = 'button';
      apply.setAttribute('aria-label', 'Apply selected');
      apply.title = 'Apply selected steps to this project';
      apply.disabled = handlers.pending || selectedCount === 0;
      apply.addEventListener('click', handlers.apply);
      actions.append(apply);
    }
    card.append(actions);
  }
  if (index > 0 && !editable) card.classList.add('copilot-plan-card--compact');
  return card;
}

/** Mount persistent, deterministic Copilot review UI. */
export function mount({ root, store, api }) {
  if (!root || !store || !api?.command) throw new Error('Copilot mount requires root, store, and api.command.');
  let destroyed = false;
  let mode = 'plan';
  let pending = false;
  let errorMessage = '';
  const selections = new Map();

  root.classList.add('copilot');
  const scope = node('section', 'copilot-scope');
  scope.setAttribute('aria-label', 'Current Studio context');

  const modesSection = node('section', 'copilot-mode-section');
  const modesTopline = node('div', 'copilot-mode-section__topline');
  modesTopline.append(node('span', 'copilot-eyebrow', 'Local workspace'));
  const autoNote = node('span', 'copilot-auto-note', 'Nothing runs automatically');
  autoNote.id = 'copilot-auto-help';
  modesTopline.append(autoNote);
  const modes = node('div', 'copilot-modes');
  modes.setAttribute('role', 'group');
  modes.setAttribute('aria-label', 'Copilot mode');
  const planMode = node('button', 'copilot-mode', 'Plan');
  const askMode = node('button', 'copilot-mode', 'Ask');
  [planMode, askMode].forEach(button => { button.type = 'button'; modes.append(button); });
  modesSection.append(modesTopline, modes);

  const form = node('form', 'copilot-composer');
  const label = node('label', '', 'Describe what you want to change');
  label.htmlFor = 'copilot-prompt';
  const textarea = document.createElement('textarea');
  textarea.id = 'copilot-prompt';
  textarea.rows = 3;
  textarea.required = true;
  textarea.placeholder = 'Example: Rename the selected shot “Closing detail”';
  const suggestionGroup = node('div', 'copilot-suggestion-group');
  suggestionGroup.append(node('span', 'copilot-eyebrow', 'Try a local action'));
  const suggestions = node('div', 'copilot-suggestions');
  suggestions.setAttribute('aria-label', 'Suggested actions');
  suggestionGroup.append(suggestions);
  const composerFooter = node('div', 'copilot-composer__footer');
  const formHelp = node('span', 'copilot-composer__help', 'Local only · no generation cost');
  const submit = node('button', 'copilot-button copilot-button--primary', 'Create review draft');
  submit.type = 'submit';
  composerFooter.append(formHelp, submit);
  form.append(label, textarea, suggestionGroup, composerFooter);

  const feedback = node('div', 'copilot-feedback');
  feedback.setAttribute('role', 'status');
  feedback.setAttribute('aria-live', 'polite');
  const runsHeader = node('div', 'copilot-runs-header');
  const runsHeading = node('div', 'copilot-runs-header__copy');
  runsHeading.append(node('h3', 'copilot-runs-heading', 'Saved runs'), node('span', 'copilot-runs-subtitle', 'Stored with this project'));
  runsHeader.append(runsHeading, node('span', 'copilot-runs-count', '0'));
  const runsRoot = node('div', 'copilot-runs');
  root.replaceChildren(scope, modesSection, form, feedback, runsHeader, runsRoot);

  function setMode(next) {
    mode = next;
    planMode.setAttribute('aria-pressed', String(mode === 'plan'));
    askMode.setAttribute('aria-pressed', String(mode === 'ask'));
    label.textContent = mode === 'ask' ? 'Ask about the current scope' : 'Describe what you want to change';
    submit.textContent = mode === 'ask' ? 'Save local answer' : 'Create review draft';
    textarea.placeholder = mode === 'ask' ? 'Ask about the current selection' : 'Example: Move the selected clip to 12 seconds';
  }

  function renderSuggestions(snapshot, selection) {
    const plan = buildPlan({ mode, snapshot, selection });
    suggestions.replaceChildren();
    asList(plan.suggestedActions).slice(0, 3).forEach(suggestion => {
      const button = node('button', 'copilot-suggestion', suggestion.label);
      button.type = 'button';
      button.disabled = pending;
      button.addEventListener('click', () => {
        textarea.value = suggestion.prompt;
        textarea.focus();
      });
      suggestions.append(button);
    });
  }

  async function act(type, payload) {
    pending = true;
    errorMessage = '';
    render();
    try {
      await sendCommand(api, store, type, payload);
      return true;
    } catch (error) {
      errorMessage = error?.message || 'Copilot command failed.';
      return false;
    } finally {
      pending = false;
      render();
    }
  }

  async function onSubmit(event) {
    event.preventDefault();
    const prompt = textarea.value.trim();
    if (!prompt || pending) return;
    const { snapshot, selection } = stateFrom(store);
    const draft = buildPlan({ prompt, mode, snapshot, selection });
    const now = new Date().toISOString();
    const run = {
      id: requestId('agent-run'), prompt, mode, title: draft.title, answer: draft.answer,
      status: 'planned', proposedOperations: draft.proposedOperations,
      affectedEntities: draft.affectedEntities, warnings: draft.warnings,
      estimatedCost: draft.estimatedCost, createdAt: now, updatedAt: now,
      context: {
        workspace: selection.workspace ?? 'board', projectId: selection.projectId ?? null,
        sceneId: selection.sceneId ?? null, shotId: selection.shotId ?? null,
        takeId: selection.takeId ?? null, clipId: selection.clipId ?? null,
      },
    };
    selections.set(run.id, new Set(run.proposedOperations.map(operation => operation.id)));
    const saved = await act('agent_run.create', { run });
    if (saved) {
      textarea.value = '';
      requestAnimationFrame(() => {
        const savedCard = [...runsRoot.querySelectorAll('.copilot-plan-card')]
          .find(card => card.dataset.runId === String(run.id));
        savedCard?.scrollIntoView({ block: 'start' });
      });
    }
  }

  function render() {
    if (destroyed) return;
    const { snapshot, selection } = stateFrom(store);
    contextHeader(scope, snapshot, selection, store);
    planMode.disabled = pending;
    askMode.disabled = pending;
    textarea.disabled = pending;
    submit.disabled = pending;
    setMode(mode);
    renderSuggestions(snapshot, selection);

    feedback.replaceChildren();
    if (errorMessage) {
      feedback.dataset.state = 'error';
      feedback.append(node('strong', '', 'Could not save command'), node('span', '', errorMessage));
    } else if (pending) {
      feedback.dataset.state = 'loading';
      feedback.append(node('span', 'copilot-spinner'), node('span', '', 'Saving to the project snapshot…'));
    } else {
      feedback.dataset.state = 'ready';
      feedback.append(node('span', '', 'Drafts persist with this project. Nothing changes until Apply.'));
    }

    runsRoot.replaceChildren();
    const runs = asList(snapshot.agentRuns ?? snapshot.agent_runs).sort((a, b) => new Date(b.updatedAt ?? b.createdAt ?? 0) - new Date(a.updatedAt ?? a.createdAt ?? 0));
    runsHeader.querySelector('.copilot-runs-count').textContent = String(runs.length);
    if (!runs.length) {
      const empty = node('div', 'copilot-empty');
      const emptyCopy = node('div');
      emptyCopy.append(node('strong', '', 'No saved runs'), node('p', '', 'Start with a suggestion or write a request. Every operation will be reviewable before it is applied.'));
      const focus = node('button', 'copilot-button copilot-button--quiet', 'Write a request');
      focus.type = 'button';
      focus.addEventListener('click', () => textarea.focus());
      empty.append(emptyCopy, focus);
      runsRoot.append(empty);
      return;
    }
    runs.forEach((run, index) => {
      const runId = String(idOf(run));
      const operations = normalizedOperations(run);
      if (!selections.has(runId)) selections.set(runId, new Set(operations.map(operation => operation.id)));
      const selected = selections.get(runId);
      const handlers = {
        pending,
        toggle(operationId, checked) { checked ? selected.add(operationId) : selected.delete(operationId); render(); },
        reject: () => act('agent_run.reject', { agentRunId: runId }),
        apply: () => act('agent_run.apply', { agentRunId: runId, operationIds: [...selected] }),
      };
      runsRoot.append(planCard(run, store, handlers, selected, index));
    });
  }

  planMode.addEventListener('click', () => { setMode('plan'); render(); });
  askMode.addEventListener('click', () => { setMode('ask'); render(); });
  form.addEventListener('submit', onSubmit);
  const unsubscribe = typeof store.subscribe === 'function' ? store.subscribe(render) : () => {};
  setMode(mode);
  render();

  return {
    destroy() {
      if (destroyed) return;
      destroyed = true;
      if (typeof unsubscribe === 'function') unsubscribe();
      form.removeEventListener('submit', onSubmit);
      root.classList.remove('copilot');
      root.replaceChildren();
    },
  };
}

export const mountCopilot = mount;
export default { mount };
