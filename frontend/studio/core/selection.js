import { WORKSPACES } from './contracts.js';

export const EMPTY_SELECTION = Object.freeze({
  projectId: null,
  sceneId: null,
  shotId: null,
  takeId: null,
  clipId: null,
  workspace: 'board',
});

const idOf = entity => entity?.id ?? entity?._id ?? entity?.sid ?? null;
const parentId = (entity, name) => entity?.[`${name}Id`] ?? entity?.[name]?.id ?? null;

/** Accept array or id-keyed object collections while keeping server objects intact. */
export function collectionValues(collection) {
  if (Array.isArray(collection)) return collection;
  if (collection && typeof collection === 'object') return Object.values(collection);
  return [];
}

/** Find an entity by canonical id in an array or object map. */
export function findEntity(collection, id) {
  if (id === null || id === undefined) return null;
  if (!Array.isArray(collection) && collection && typeof collection === 'object' && collection[id]) {
    return collection[id];
  }
  return collectionValues(collection).find(entity => String(idOf(entity)) === String(id)) || null;
}

function nestedClips(value, output = [], itemsAreClips = false) {
  if (!value || typeof value !== 'object') return output;
  if (Array.isArray(value)) {
    for (const item of value) nestedClips(item, output, itemsAreClips);
    return output;
  }
  if (itemsAreClips && idOf(value) !== null) output.push(value);
  for (const key of ['clips', 'tracks', 'items', 'layers']) {
    if (value[key]) nestedClips(value[key], output, key === 'clips' || key === 'items');
  }
  return output;
}

/** Return clips exposed by canvas/compositions without assuming a timeline shape. */
export function getClips(snapshot) {
  const clips = [];
  nestedClips(snapshot?.canvas?.clips, clips, true);
  nestedClips(snapshot?.canvas?.tracks, clips);
  for (const composition of collectionValues(snapshot?.compositions)) nestedClips(composition, clips);
  const unique = new Map();
  for (const clip of clips) {
    const id = idOf(clip);
    if (id !== null && !unique.has(String(id))) unique.set(String(id), clip);
  }
  return [...unique.values()];
}

/** Resolve a timeline clip without exposing the canvas/composition storage shape. */
export function findClip(snapshot, clipId) {
  return findEntity(getClips(snapshot), clipId);
}

/** Build lookup maps once for render selectors that repeatedly resolve entities. */
export function createEntityLookup(snapshot) {
  const map = collection => new Map(collectionValues(collection)
    .filter(entity => idOf(entity) !== null)
    .map(entity => [String(idOf(entity)), entity]));
  return {
    project: snapshot?.project || null,
    scenes: map(snapshot?.scenes),
    shots: map(snapshot?.shots),
    takes: map(snapshot?.takes),
    clips: map(getClips(snapshot)),
  };
}

export function getEntityById(snapshot, type, id) {
  const lookup = createEntityLookup(snapshot);
  const collection = lookup[type];
  if (!(collection instanceof Map)) throw new RangeError(`Unknown Studio entity type: ${type}`);
  return collection.get(String(id)) || null;
}

export function getSelectedEntities(snapshot, selection) {
  const lookup = createEntityLookup(snapshot);
  return {
    project: selection?.projectId && String(idOf(lookup.project)) === String(selection.projectId) ? lookup.project : null,
    scene: lookup.scenes.get(String(selection?.sceneId)) || null,
    shot: lookup.shots.get(String(selection?.shotId)) || null,
    take: lookup.takes.get(String(selection?.takeId)) || null,
    clip: lookup.clips.get(String(selection?.clipId)) || null,
  };
}

export function normalizeSelection(selection = {}) {
  const value = { ...EMPTY_SELECTION, ...selection };
  for (const key of ['projectId', 'sceneId', 'shotId', 'takeId', 'clipId']) {
    value[key] = value[key] === null || value[key] === undefined || value[key] === '' ? null : String(value[key]);
  }
  value.workspace = WORKSPACES.includes(value.workspace) ? value.workspace : EMPTY_SELECTION.workspace;
  return value;
}

const first = values => values.length ? values[0] : null;
const belongsTo = (entity, parent, id) => id !== null && id !== undefined
  && (parentId(entity, parent) === null || String(parentId(entity, parent)) === String(id));

/**
 * Reconcile a deep link/current selection to a snapshot. Invalid descendants are
 * replaced by the first entity under the selected parent, preventing split UI state.
 */
export function reconcileSelection(snapshot, requested = EMPTY_SELECTION) {
  const selection = normalizeSelection(requested);
  if (!snapshot) return selection;

  const requestedClip = findEntity(getClips(snapshot), selection.clipId);
  const requestedTake = findEntity(snapshot.takes, parentId(requestedClip, 'take'))
    || findEntity(snapshot.takes, selection.takeId);
  const requestedShot = findEntity(snapshot.shots, parentId(requestedClip, 'shot') ?? parentId(requestedTake, 'shot'))
    || findEntity(snapshot.shots, selection.shotId);
  const requestedScene = findEntity(snapshot.scenes, parentId(requestedShot, 'scene'))
    || findEntity(snapshot.scenes, selection.sceneId);

  const project = snapshot.project || null;
  const projectId = idOf(project);
  selection.projectId = projectId === null ? null : String(projectId);

  const scenes = collectionValues(snapshot.scenes).filter(scene => belongsTo(scene, 'project', projectId));
  const scene = findEntity(scenes, idOf(requestedScene)) || first(scenes);
  selection.sceneId = idOf(scene) === null ? null : String(idOf(scene));

  const shots = collectionValues(snapshot.shots).filter(shot => belongsTo(shot, 'scene', idOf(scene)));
  const shot = findEntity(shots, idOf(requestedShot)) || first(shots);
  selection.shotId = idOf(shot) === null ? null : String(idOf(shot));

  const takes = collectionValues(snapshot.takes).filter(take => belongsTo(take, 'shot', idOf(shot)));
  const take = findEntity(takes, idOf(requestedTake)) || first(takes);
  selection.takeId = idOf(take) === null ? null : String(idOf(take));

  const clips = getClips(snapshot).filter(clip => {
    const clipTake = parentId(clip, 'take');
    const clipShot = parentId(clip, 'shot');
    return clipTake ? String(clipTake) === String(idOf(take)) : !clipShot || String(clipShot) === String(idOf(shot));
  });
  const clip = findEntity(clips, selection.clipId);
  selection.clipId = idOf(clip) === null ? null : String(idOf(clip));
  return selection;
}

/** Selection transition helpers used by store actions and query hydration. */
export function selectShotInSnapshot(snapshot, selection, shotId) {
  const shot = findEntity(snapshot?.shots, shotId);
  if (!shot) return reconcileSelection(snapshot, selection);
  const scene = findEntity(snapshot?.scenes, parentId(shot, 'scene'));
  return reconcileSelection(snapshot, {
    ...selection,
    sceneId: idOf(scene),
    shotId: idOf(shot),
    takeId: null,
    clipId: null,
  });
}

export function selectTakeInSnapshot(snapshot, selection, takeId) {
  const take = findEntity(snapshot?.takes, takeId);
  if (!take) return reconcileSelection(snapshot, selection);
  const shot = findEntity(snapshot?.shots, parentId(take, 'shot'));
  const scene = findEntity(snapshot?.scenes, parentId(shot, 'scene'));
  return reconcileSelection(snapshot, {
    ...selection,
    sceneId: idOf(scene),
    shotId: idOf(shot),
    takeId: idOf(take),
    clipId: null,
  });
}

export function selectClipInSnapshot(snapshot, selection, clipId) {
  const clip = findEntity(getClips(snapshot), clipId);
  if (!clip) return reconcileSelection(snapshot, { ...selection, clipId: null });
  const take = findEntity(snapshot?.takes, parentId(clip, 'take'));
  const shot = findEntity(snapshot?.shots, parentId(clip, 'shot') ?? parentId(take, 'shot'));
  const scene = findEntity(snapshot?.scenes, parentId(shot, 'scene'));
  return reconcileSelection(snapshot, {
    ...selection,
    sceneId: idOf(scene),
    shotId: idOf(shot),
    takeId: idOf(take),
    clipId: idOf(clip),
  });
}
