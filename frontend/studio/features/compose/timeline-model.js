const MIN_CLIP_DURATION = 0.05;
const DEFAULT_PIXELS_PER_SECOND = 72;

export { MIN_CLIP_DURATION, DEFAULT_PIXELS_PER_SECOND };

export function collectionValues(value) {
  if (Array.isArray(value)) return value;
  if (value && typeof value === 'object') return Object.values(value);
  return [];
}

function number(value, fallback = 0) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function id(value, fallback) {
  const candidate = value?.id ?? value?._id ?? value?.sid;
  return candidate === undefined || candidate === null ? fallback : String(candidate);
}

/** Convert the server composition into a predictable, immutable render model. */
export function normalizeComposition(snapshot, compositionId = null) {
  const compositions = collectionValues(snapshot?.compositions);
  const source = compositions.find(item => String(id(item, '')) === String(compositionId)) || compositions[0] || null;
  if (!source) return null;

  const takes = collectionValues(snapshot?.takes);
  const thumbnailByShot = new Map();
  for (const take of takes) {
    const shotId = take?.shotId;
    const role = String(take?.role || take?.kind || '').toLowerCase();
    const usable = take?.available !== false && !take?.placeholder;
    const candidate = usable ? (take?.thumbnailUrl || take?.posterUrl || (role.includes('image') ? take?.url : '')) : '';
    if (shotId && candidate && (take.current || !thumbnailByShot.has(String(shotId)))) thumbnailByShot.set(String(shotId), candidate);
  }

  const tracks = collectionValues(source.tracks).map((track, trackIndex) => {
    const trackId = id(track, `track-${trackIndex}`);
    const clips = collectionValues(track.clips).map((clip, clipIndex) => {
      const start = Math.max(0, number(clip.start));
      const duration = Math.max(MIN_CLIP_DURATION, number(clip.duration, MIN_CLIP_DURATION));
      const sourceIn = Math.max(0, number(clip.sourceIn));
      const sourceOut = Math.max(sourceIn + MIN_CLIP_DURATION, number(clip.sourceOut, sourceIn + duration));
      return {
        ...clip,
        id: id(clip, `${trackId}-clip-${clipIndex}`),
        trackId,
        trackIndex,
        start,
        duration,
        end: start + duration,
        sourceIn,
        sourceOut,
        thumbnailUrl: clip.thumbnailUrl || clip.posterUrl || thumbnailByShot.get(String(clip.shotId || '')) || '',
      };
    }).sort((a, b) => a.start - b.start || a.id.localeCompare(b.id));
    return {
      ...track,
      id: trackId,
      kind: String(track.kind || track.type || 'visual').toLowerCase(),
      name: track.name || track.label || `Track ${trackIndex + 1}`,
      locked: Boolean(track.locked),
      muted: Boolean(track.muted),
      clips,
    };
  });

  const clipEnd = tracks.reduce((maximum, track) => Math.max(maximum, ...track.clips.map(clip => clip.end), 0), 0);
  return {
    ...source,
    id: id(source, 'composition'),
    duration: Math.max(MIN_CLIP_DURATION, number(source.duration), clipEnd),
    finalVideoUrl: source.finalVideoUrl || source.videoUrl || '',
    tracks,
  };
}

export function pixelsPerSecond(zoom = 1) {
  return DEFAULT_PIXELS_PER_SECOND * Math.min(8, Math.max(0.2, number(zoom, 1)));
}

export function timeToX(time, zoom = 1) {
  return Math.max(0, number(time)) * pixelsPerSecond(zoom);
}

export function xToTime(x, zoom = 1) {
  return Math.max(0, number(x)) / pixelsPerSecond(zoom);
}

/** Pick human-friendly ruler intervals while keeping labels about 90px apart. */
export function rulerInterval(zoom = 1, targetPixels = 90) {
  const target = targetPixels / pixelsPerSecond(zoom);
  const magnitude = 10 ** Math.floor(Math.log10(Math.max(target, 0.001)));
  const normalized = target / magnitude;
  const step = normalized <= 1 ? 1 : normalized <= 2 ? 2 : normalized <= 5 ? 5 : 10;
  return step * magnitude;
}

export function buildRuler(duration, zoom = 1, visibleStart = 0, visibleEnd = duration) {
  const major = rulerInterval(zoom, 104);
  const subdivisions = major * pixelsPerSecond(zoom) >= 80 ? 10 : 5;
  const minor = major / subdivisions;
  const start = Math.max(0, Math.floor(visibleStart / minor) * minor);
  const end = Math.min(Math.max(0, duration), Math.max(visibleEnd, start));
  const ticks = [];
  for (let time = start; time <= end + minor / 2; time += minor) {
    const rounded = Math.round(time / minor) * minor;
    const position = Math.round(rounded / minor);
    const majorTick = position % subdivisions === 0;
    const mediumTick = !majorTick && subdivisions === 10 && position % 5 === 0;
    ticks.push({ time: rounded, x: timeToX(rounded, zoom), major: majorTick, medium: mediumTick });
  }
  return ticks;
}

export function formatTime(time, precise = false) {
  const value = Math.max(0, number(time));
  const minutes = Math.floor(value / 60);
  const seconds = value - minutes * 60;
  return precise
    ? `${String(minutes).padStart(2, '0')}:${seconds.toFixed(2).padStart(5, '0')}`
    : `${minutes}:${String(Math.floor(seconds)).padStart(2, '0')}`;
}

/** SMPTE-style display timecode for editor transport and snap feedback. */
export function formatTimecode(time, frameRate = 24) {
  const fps = Math.max(1, Math.round(number(frameRate, 24)));
  // Timecode names the frame currently under the playhead. Rounding would
  // display the next frame up to half a frame before its actual boundary.
  const totalFrames = Math.max(0, Math.floor(number(time) * fps + Number.EPSILON));
  const frames = totalFrames % fps;
  const totalSeconds = Math.floor(totalFrames / fps);
  const seconds = totalSeconds % 60;
  const totalMinutes = Math.floor(totalSeconds / 60);
  const minutes = totalMinutes % 60;
  const hours = Math.floor(totalMinutes / 60);
  return [hours, minutes, seconds, frames].map(value => String(value).padStart(2, '0')).join(':');
}

/** Return a culled window. Clips outside it are represented by no DOM node. */
export function visibleWindow(scrollLeft, viewportWidth, zoom = 1, overscanPixels = 500) {
  const startX = Math.max(0, number(scrollLeft) - overscanPixels);
  const endX = Math.max(startX, number(scrollLeft) + Math.max(0, number(viewportWidth)) + overscanPixels);
  return { start: xToTime(startX, zoom), end: xToTime(endX, zoom) };
}

/** Binary-search the sorted track and return only clips intersecting the viewport. */
export function visibleClips(clips, start, end) {
  if (!Array.isArray(clips) || !clips.length) return [];
  let low = 0;
  let high = clips.length;
  while (low < high) {
    const middle = (low + high) >>> 1;
    if (clips[middle].end <= start) low = middle + 1;
    else high = middle;
  }
  const output = [];
  for (let index = low; index < clips.length && clips[index].start < end; index += 1) output.push(clips[index]);
  return output;
}

export function findClip(composition, clipId) {
  for (const track of composition?.tracks || []) {
    const clip = track.clips.find(item => String(item.id) === String(clipId));
    if (clip) return { clip, track };
  }
  return null;
}

export function activeClipsAtTime(composition, time) {
  const value = Math.max(0, number(time));
  return (composition?.tracks || []).flatMap(track =>
    track.clips.filter(clip => value >= clip.start && value < clip.end).map(clip => ({ clip, track }))
  );
}

export function primaryClipAtTime(composition, time) {
  const active = activeClipsAtTime(composition, time);
  return active.find(item => item.track.kind === 'visual') || active[0] || null;
}

export function snapBoundaries(composition, movingClipId = null, trackId = null) {
  const values = [0];
  for (const track of composition?.tracks || []) {
    if (trackId && String(track.id) !== String(trackId)) continue;
    for (const clip of track.clips) {
      if (String(clip.id) === String(movingClipId)) continue;
      values.push(clip.start, clip.end);
    }
  }
  return [...new Set(values.filter(Number.isFinite).map(value => Math.max(0, value)))].sort((a, b) => a - b);
}

export function snapTime(value, boundaries, threshold) {
  let result = Math.max(0, number(value));
  let distance = Math.max(0, number(threshold));
  for (const boundary of boundaries || []) {
    const candidateDistance = Math.abs(boundary - result);
    if (candidateDistance <= distance) {
      result = boundary;
      distance = candidateDistance;
    }
  }
  return result;
}

/** Validate and construct a clip.move payload, snapping either edge. */
export function moveOperation(composition, clipId, proposedStart, snapThreshold = 0.12) {
  const found = findClip(composition, clipId);
  if (!found || found.track.locked) return null;
  const { clip, track } = found;
  const boundaries = snapBoundaries(composition, clip.id, track.id);
  const rawStart = Math.max(0, number(proposedStart));
  let snapDelta = 0;
  let nearestDistance = Math.max(0, number(snapThreshold));
  for (const boundary of boundaries) {
    for (const edge of [rawStart, rawStart + clip.duration]) {
      const delta = boundary - edge;
      if (Math.abs(delta) <= nearestDistance) {
        snapDelta = delta;
        nearestDistance = Math.abs(delta);
      }
    }
  }
  const start = Math.max(0, rawStart + snapDelta);
  if (!Number.isFinite(start)) return null;
  return { clipId: clip.id, trackId: track.id, start };
}

/**
 * Construct source trim values. A left trim changes sourceIn and duration; a
 * right trim changes sourceOut and duration. Timeline placement stays server-owned.
 */
export function trimOperation(composition, clipId, side, proposedTime, snapThreshold = 0.12) {
  const found = findClip(composition, clipId);
  if (!found || found.track.locked || !['left', 'right'].includes(side)) return null;
  const { clip, track } = found;
  const boundaries = snapBoundaries(composition, clip.id, track.id);
  const snapped = snapTime(Math.max(0, number(proposedTime)), boundaries, snapThreshold);

  if (side === 'left') {
    const requestedDelta = snapped - clip.start;
    const minimumDelta = -clip.sourceIn;
    const maximumDelta = clip.duration - MIN_CLIP_DURATION;
    const delta = Math.min(maximumDelta, Math.max(minimumDelta, requestedDelta));
    const sourceIn = Math.max(0, clip.sourceIn + delta);
    const duration = clip.duration - delta;
    if (!(duration >= MIN_CLIP_DURATION) || !Number.isFinite(sourceIn)) return null;
    return { clipId: clip.id, sourceIn, sourceOut: clip.sourceOut, duration };
  }

  const requestedDuration = snapped - clip.start;
  const duration = Math.max(MIN_CLIP_DURATION, requestedDuration);
  const sourceOut = clip.sourceIn + duration;
  if (!(duration >= MIN_CLIP_DURATION) || !Number.isFinite(sourceOut)) return null;
  return { clipId: clip.id, sourceIn: clip.sourceIn, sourceOut, duration };
}
