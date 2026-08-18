// Studio v2 wire contracts. These helpers validate transport shape without
// coupling the frontend to backend implementation details.

/** @typedef {'board'|'stage'|'compose'} StudioWorkspace */

/**
 * @typedef {Object} StudioSelection
 * @property {string|null} projectId
 * @property {string|null} sceneId
 * @property {string|null} shotId
 * @property {string|null} takeId
 * @property {string|null} clipId
 * @property {StudioWorkspace} workspace
 */

/**
 * @typedef {Object} StudioSnapshot
 * @property {string|number} schemaVersion
 * @property {number} revision
 * @property {Object|null} project
 * @property {Array|Object} scenes
 * @property {Array|Object} shots
 * @property {Array|Object} takes
 * @property {Object|null} canvas
 * @property {Array|Object} compositions
 * @property {Array|Object} editOperations
 * @property {Array|Object} agentRuns
 * @property {Array|Object} jobs
 * @property {Array|Object} activity
 */

export const SNAPSHOT_FIELDS = Object.freeze([
  'schemaVersion',
  'revision',
  'project',
  'scenes',
  'shots',
  'takes',
  'canvas',
  'compositions',
  'editOperations',
  'agentRuns',
  'jobs',
  'activity',
]);

export const WORKSPACES = Object.freeze(['board', 'stage', 'compose']);

export class ContractError extends Error {
  constructor(message, details = null) {
    super(message);
    this.name = 'ContractError';
    this.details = details;
  }
}

export function isRecord(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/** Return all contract violations; an empty array means the snapshot is valid. */
export function validateSnapshot(snapshot) {
  const issues = [];
  if (!isRecord(snapshot)) return ['snapshot must be an object'];

  for (const field of SNAPSHOT_FIELDS) {
    if (!Object.prototype.hasOwnProperty.call(snapshot, field)) {
      issues.push(`snapshot.${field} is required`);
    }
  }
  if (!Number.isSafeInteger(snapshot.revision) || snapshot.revision < 0) {
    issues.push('snapshot.revision must be a non-negative safe integer');
  }
  if (!['string', 'number'].includes(typeof snapshot.schemaVersion)) {
    issues.push('snapshot.schemaVersion must be a string or number');
  }
  if (snapshot.project !== null && !isRecord(snapshot.project)) {
    issues.push('snapshot.project must be an object or null');
  }
  for (const field of ['scenes', 'shots', 'takes', 'compositions', 'editOperations', 'agentRuns', 'jobs', 'activity']) {
    if (!Array.isArray(snapshot[field]) && !isRecord(snapshot[field])) {
      issues.push(`snapshot.${field} must be an array or object map`);
    }
  }
  if (snapshot.canvas !== null && !isRecord(snapshot.canvas)) {
    issues.push('snapshot.canvas must be an object or null');
  }
  return issues;
}

/** Validate and return a snapshot unchanged, preserving server-owned fields. */
export function assertSnapshot(snapshot) {
  const issues = validateSnapshot(snapshot);
  if (issues.length) throw new ContractError('Invalid Studio snapshot', issues);
  return snapshot;
}

/** Build the exact POST /commands envelope. */
export function createCommandEnvelope({ requestId, expectedRevision, command }) {
  if (typeof requestId !== 'string' || !requestId.trim()) {
    throw new ContractError('requestId must be a non-empty string');
  }
  if (!Number.isSafeInteger(expectedRevision) || expectedRevision < 0) {
    throw new ContractError('expectedRevision must be a non-negative safe integer');
  }
  if (!isRecord(command)) throw new ContractError('command must be an object');
  return { requestId, expectedRevision, command };
}
