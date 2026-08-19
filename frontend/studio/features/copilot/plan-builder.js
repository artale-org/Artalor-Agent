const asList = value => Array.isArray(value) ? value : value && typeof value === 'object' ? Object.values(value) : [];
const idOf = value => value?.id ?? value?._id ?? value?.sid ?? null;
const parentId = (value, name) => value?.[`${name}Id`] ?? value?.[`${name}_id`] ?? value?.[name]?.id ?? null;
const finite = value => Number.isFinite(Number(value)) ? Number(value) : null;

function clipsFrom(value, output = []) {
  if (!value || typeof value !== 'object') return output;
  if (Array.isArray(value)) {
    value.forEach(item => clipsFrom(item, output));
    return output;
  }
  if (idOf(value) !== null && ('start' in value || 'duration' in value || 'sourceIn' in value)) output.push(value);
  ['clips', 'tracks', 'items', 'layers'].forEach(key => clipsFrom(value[key], output));
  return output;
}

function find(collection, id) {
  if (id === null || id === undefined) return null;
  return asList(collection).find(item => String(idOf(item)) === String(id)) || null;
}

function selectedContext(snapshot = {}, selection = {}) {
  const clips = clipsFrom(snapshot.compositions, clipsFrom(snapshot.canvas?.clips, []));
  return {
    workspace: selection.workspace || 'board',
    project: snapshot.project || null,
    scene: find(snapshot.scenes, selection.sceneId),
    shot: find(snapshot.shots, selection.shotId),
    take: find(snapshot.takes, selection.takeId),
    clip: find(clips, selection.clipId),
  };
}

const ref = (kind, entity) => entity && idOf(entity) !== null ? {
  kind,
  id: String(idOf(entity)),
  label: String(entity.name ?? entity.title ?? entity.label ?? `${kind} ${idOf(entity)}`),
} : null;

function numbers(prompt) {
  return [...String(prompt).matchAll(/-?\d+(?:\.\d+)?/g)].map(match => Number(match[0]));
}

function quoted(prompt) {
  return String(prompt).match(/["“](.*?)["”]/)?.[1]?.trim() || null;
}

function operation(id, type, payload, summary, entities, warnings = []) {
  return { id, type, payload, summary, affectedEntities: entities.filter(Boolean), warnings };
}

function suggestionsFor(context, mode) {
  if (mode === 'ask') {
    return [
      { label: 'Summarize selected context', prompt: 'Summarize the current selection and its relationships.' },
      { label: 'Explain what is selected', prompt: 'What is currently selected?' },
    ];
  }
  if (context.clip) {
    return [
      { label: 'Move clip to 12s', prompt: 'Move the selected clip to 12 seconds' },
      { label: 'Trim clip to 5s', prompt: 'Trim the selected clip to 5 seconds' },
    ];
  }
  if (context.take) {
    return [
      { label: 'Use selected take', prompt: `Select take “${ref('take', context.take).label}”` },
      { label: 'Rename selected shot', prompt: 'Rename the selected shot “Closing detail”' },
    ];
  }
  if (context.shot) {
    return [
      { label: 'Rename selected shot', prompt: 'Rename the selected shot “Closing detail”' },
      { label: 'Move card right 80px', prompt: 'Move the selected Canvas card right by 80' },
    ];
  }
  return [
    { label: 'Review current selection', prompt: 'Review the current selection' },
    { label: 'Summarize project scope', prompt: 'Summarize the current project scope' },
  ];
}

function shotUpdate(prompt, context) {
  if (!context.shot) return null;
  const lower = prompt.toLowerCase();
  const value = quoted(prompt) || prompt.replace(/^(update|change|set|rename)\s+(the\s+)?(selected\s+)?shot\s*/i, '').trim();
  const key = /description|notes?|summary/.test(lower) ? 'description' : /status/.test(lower) ? 'status' : 'title';
  if (!value) return null;
  return operation('op-1', 'shot.update', { shotId: String(idOf(context.shot)), patch: { [key]: value } }, `Set shot ${key} to “${value}”`, [ref('shot', context.shot)]);
}

function canvasMove(prompt, context, snapshot) {
  if (!context.shot) return null;
  const nodes = asList(snapshot.canvas?.nodes);
  const node = nodes.find(item => String(parentId(item, 'shot') ?? idOf(item)) === String(idOf(context.shot)));
  const values = numbers(prompt);
  const currentX = finite(node?.x) ?? 0;
  const currentY = finite(node?.y) ?? 0;
  const relative = /\b(by|right|left|up|down)\b/i.test(prompt);
  let x = values[0] ?? currentX;
  let y = values[1] ?? values[0] ?? currentY;
  if (relative) {
    x = currentX + (/left/i.test(prompt) ? -Math.abs(values[0] ?? 40) : /right/i.test(prompt) ? Math.abs(values[0] ?? 40) : 0);
    y = currentY + (/up/i.test(prompt) ? -Math.abs(values.at(-1) ?? 40) : /down/i.test(prompt) ? Math.abs(values.at(-1) ?? 40) : 0);
  }
  const nodeId = String(idOf(node) ?? idOf(context.shot));
  return operation('op-1', 'canvas.node.move', { nodeId, x: Math.round(x), y: Math.round(y) }, `Move Canvas card to (${Math.round(x)}, ${Math.round(y)})`, [ref('shot', context.shot)]);
}

function takeSelect(prompt, context, snapshot) {
  const shotId = idOf(context.shot) ?? parentId(context.take, 'shot');
  const candidates = asList(snapshot.takes).filter(take => !shotId || String(parentId(take, 'shot')) === String(shotId));
  const requested = quoted(prompt) || String(prompt).match(/(?:take|version)\s+([\w.-]+)/i)?.[1];
  const take = candidates.find(item => String(idOf(item)) === String(requested)
    || String(item.name ?? item.title ?? '').toLowerCase() === String(requested ?? '').toLowerCase())
    || context.take || candidates[0];
  if (!take) return null;
  return operation('op-1', 'take.select', { shotId: String(shotId ?? parentId(take, 'shot')), takeId: String(idOf(take)) }, `Select ${ref('take', take).label}`, [ref('shot', context.shot), ref('take', take)]);
}

function clipEdit(prompt, context) {
  if (!context.clip) return null;
  const values = numbers(prompt);
  const clipId = String(idOf(context.clip));
  if (/trim|shorten|extend|source\s*(in|out)/i.test(prompt)) {
    const sourceIn = finite(context.clip.sourceIn ?? context.clip.source_in) ?? 0;
    const duration = Math.max(0.1, values[0] ?? finite(context.clip.duration) ?? 1);
    const sourceOut = sourceIn + duration;
    return operation('op-1', 'clip.trim', { clipId, sourceIn, sourceOut, duration }, `Trim “${ref('clip', context.clip).label}” to ${duration}s`, [ref('clip', context.clip)], ['Review source boundaries before applying.']);
  }
  const start = Math.max(0, values[0] ?? finite(context.clip.start) ?? 0);
  const trackId = parentId(context.clip, 'track');
  return operation('op-1', 'clip.move', { clipId, ...(trackId ? { trackId: String(trackId) } : {}), start }, `Move “${ref('clip', context.clip).label}” to ${start}s`, [ref('clip', context.clip)]);
}

/** Build a deterministic local draft. This function performs no I/O. */
export function buildPlan({ prompt = '', mode = 'plan', snapshot = {}, selection = {} } = {}) {
  const cleanPrompt = String(prompt).trim();
  const context = selectedContext(snapshot, selection);
  const affected = [ref('project', context.project), ref('scene', context.scene), ref('shot', context.shot), ref('take', context.take), ref('clip', context.clip)].filter(Boolean);
  if (mode === 'ask') {
    return {
      mode: 'ask', prompt: cleanPrompt, title: 'Local context answer',
      answer: affected.length ? `Current context: ${affected.map(item => `${item.kind} “${item.label}”`).join(', ')}. No changes are proposed.` : 'No entity is currently selected. No changes are proposed.',
      affectedEntities: affected, proposedOperations: [], warnings: ['Ask mode is read-only.'], estimatedCost: 'No media generation cost', context,
      suggestedActions: suggestionsFor(context, mode),
    };
  }

  let candidate = null;
  if (/canvas|card|move.*(left|right|up|down|x|y)/i.test(cleanPrompt) && context.shot) candidate = canvasMove(cleanPrompt, context, snapshot);
  else if (/select|choose|use|activate/i.test(cleanPrompt) && /take|version/i.test(cleanPrompt)) candidate = takeSelect(cleanPrompt, context, snapshot);
  else if (/clip|trim|shorten|extend|timeline/i.test(cleanPrompt) && context.clip) candidate = clipEdit(cleanPrompt, context);
  else if (/shot|title|description|notes?|metadata|rename|status/i.test(cleanPrompt) && context.shot) candidate = shotUpdate(cleanPrompt, context);
  else if (context.clip) candidate = clipEdit(cleanPrompt, context);
  else if (context.shot) candidate = shotUpdate(cleanPrompt, context);

  const warnings = [];
  if (!candidate) warnings.push('Select a shot, take, or clip and describe one supported edit.');
  if (candidate?.warnings) warnings.push(...candidate.warnings);
  return {
    mode: 'plan', prompt: cleanPrompt, title: candidate ? 'Proposed local edit' : 'No supported edit found',
    affectedEntities: candidate?.affectedEntities ?? affected,
    proposedOperations: candidate ? [candidate] : [], warnings,
    estimatedCost: 'No media generation cost', context,
    suggestedActions: suggestionsFor(context, mode),
  };
}

export const createPlan = buildPlan;
export const buildCopilotPlan = buildPlan;
export const createDeterministicPlan = buildPlan;
export default buildPlan;
