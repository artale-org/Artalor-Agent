// -----------------------------------------------------------------------------
// © 2026 Artalor
// Artalor Project — All rights reserved.
// Licensed for personal and educational use only.
// Commercial use or redistribution prohibited.
// See LICENSE.md for full terms.
// -----------------------------------------------------------------------------

// ============================================================================
// timeline.js — the horizontal storyboard TIMELINE (enhanced reviewer).
//
// This turns the flat asset grid into a professional-feeling storyboard track:
// one tile per storyboard frame, tile width proportional to the frame's
// duration, each tile showing the first-image thumbnail, a duration label, the
// shot_type / transition badge, the narration snippet, and a quality dot (from
// the critic sidecar). It is a READ-ONLY reviewer: clicking a tile SELECTS the
// segment (drives the existing agent-centric regenerate / tweak flow). No
// drag-reorder, no trim handles, no frame-level NLE editing.
//
// Design contract (mirrors critic.js / progress.js):
//   - The parse/layout helpers are PURE (no DOM, no network) so they can be
//     unit-tested in node against the real sidecar JSON.
//   - Rendering is XSS-safe: every server/LLM string goes through escapeHtml.
//   - Degrades gracefully: missing sidecars / durations / thumbnails still
//     render something sensible instead of throwing.
//   - Exposed on window.ArtalorTimeline for the classic-script results.js.
//
// Data sources (fetched client-side by results.js, like V4 does):
//   storyboard_design_v1.json     -> storyboard_frames[] (PRIMARY: order,
//                                     duration, shot_type, transition, scene,
//                                     descriptions). frame_id is 1-based.
//   segmented_monologue_design_v1.json -> segments[] (narration; segment_index
//                                     is 0-based, aligned to frame_id-1).
//   sub_video_<i>/ (0-based)       -> image_first_v1.png (thumbnail),
//                                     video_v1.mp4 (preview), *.json (critic).
// ============================================================================

const _escape = (v) =>
    (typeof window !== 'undefined' && window.escapeHtml)
        ? window.escapeHtml(v)
        : String(v == null ? '' : v)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

// ----------------------------------------------------------------------------
// PURE helpers (no DOM, no network) — safe to run in node for unit tests.
// ----------------------------------------------------------------------------

/**
 * Parse a duration value into seconds. The storyboard writes durations as
 * strings like "3.0s" / "3s" / "3.04-4.05s"; segments' timing_notes look like
 * "3.04-4.05s, emphasize ...". This tolerates numbers, "Ns", ranges (takes the
 * midpoint) and junk (returns null).
 * @param {*} value
 * @returns {number|null} seconds, or null when unparseable
 */
export function parseDurationSeconds(value) {
    if (value == null) return null;
    if (typeof value === 'number') return isFinite(value) && value > 0 ? value : null;
    const str = String(value);
    // Range form "a-b" -> midpoint (only when both look like plain numbers).
    const range = str.match(/(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)/);
    if (range) {
        const a = parseFloat(range[1]);
        const b = parseFloat(range[2]);
        if (isFinite(a) && isFinite(b)) return (a + b) / 2;
    }
    const single = str.match(/(\d+(?:\.\d+)?)/);
    if (single) {
        const n = parseFloat(single[1]);
        return isFinite(n) && n > 0 ? n : null;
    }
    return null;
}

/**
 * Extract the ordered storyboard frames array from a loaded storyboard config,
 * tolerating a couple of key spellings.
 * @param {object|null} storyboard
 * @returns {Array<object>}
 */
export function extractFrames(storyboard) {
    if (!storyboard || typeof storyboard !== 'object') return [];
    const frames = storyboard.storyboard_frames || storyboard.frames ||
        storyboard.storyboard || storyboard.ad_storyboard;
    return Array.isArray(frames) ? frames : [];
}

/**
 * Extract narration segments from a loaded monologue config. Tolerates every
 * shape produced by the three workflows: ad's segmented_monologue_design_v1
 * (segments[].segment_text), story's story_segmented_tts_text_v1
 * (segments[].segment_text) and narrative's narrative_analysis_v1
 * (segments[].narration). All key their items under `.segments`; only the
 * per-item narration field differs, which readSegmentNarration() normalizes.
 * @param {object|null} monologue
 * @returns {Array<object>}
 */
export function extractSegments(monologue) {
    if (!monologue || typeof monologue !== 'object') return [];
    const segs = monologue.segments;
    return Array.isArray(segs) ? segs : [];
}

/**
 * Read the narration/subtitle text off a single segment object, tolerating the
 * per-workflow field spelling: ad/story use `segment_text`, narrative uses
 * `narration` (falling back to a card title/heading when neither is present).
 * @param {object|null} seg
 * @returns {string}
 */
export function readSegmentNarration(seg) {
    if (!seg || typeof seg !== 'object') return '';
    return seg.segment_text || seg.narration || seg.text ||
        seg.card_title || seg.heading || '';
}

/**
 * Build the timeline model: one segment per storyboard frame, with a resolved
 * duration, cumulative start time, aligned narration, and the sub_video folder
 * index. This is the heart of the layout maths and is fully pure so the
 * self-test can assert tile widths + start-times against the real sidecars.
 *
 * @param {object|null} storyboard   loaded storyboard_design_v1.json
 * @param {object|null} monologue    loaded segmented_monologue_design_v1.json
 * @param {number} [defaultDuration] fallback per-segment seconds (default 3)
 * @param {Array<number>|null} [durations] AUTHORITATIVE per-segment video slot
 *   seconds (voiceover_v1.json.segment_slot_durations), IN ORDER, one per
 *   segment. When present, these OVERRIDE the frame/timing_notes/default
 *   duration so the timeline's cumulative start/end times line up with the
 *   real final_complete_video_v1.mp4 playback (these already include the
 *   crossfade/tail compensation the mux applies). Missing / non-finite / zero
 *   entries fall back to the previously-resolved duration for that segment, so
 *   older tasks and ad/story projects without this file are unaffected.
 * @returns {{segments: Array, totalDuration: number}}
 *   each segment: {index, frameId, subVideoIndex, sceneType, shotType,
 *                  transition, cameraMovement, textOverlay, videoDescription,
 *                  firstImageDescription, lastImageDescription, duration,
 *                  startTime, endTime, narration}
 */
export function buildTimelineModel(storyboard, monologue, defaultDuration = 3, durations = null) {
    const frames = extractFrames(storyboard);
    const segments = extractSegments(monologue);

    // Index narration by segment_index (0-based) for alignment to frames.
    const narrationByIndex = new Map();
    segments.forEach((s, i) => {
        const idx = Number.isFinite(s.segment_index) ? s.segment_index : i;
        narrationByIndex.set(idx, s);
    });

    const out = [];
    let cursor = 0;

    // Prefer frames as the timeline spine; fall back to segments if the
    // storyboard is missing (older / partial projects).
    const spine = frames.length ? frames : segments;

    spine.forEach((item, i) => {
        const isFrame = frames.length > 0;
        const frameId = isFrame
            ? (Number.isFinite(item.frame_id) ? item.frame_id : i + 1)
            : i + 1;
        // sub_video_<i> folders are 0-based and align to frame order.
        const subVideoIndex = i;

        // Duration: frame.duration -> segment timing_notes -> default.
        let dur = isFrame ? parseDurationSeconds(item.duration) : null;
        const seg = narrationByIndex.get(subVideoIndex) ||
            narrationByIndex.get(frameId - 1) || (isFrame ? null : item);
        if (dur == null && seg) dur = parseDurationSeconds(seg.timing_notes);
        if (dur == null) dur = defaultDuration;

        // AUTHORITATIVE OVERRIDE: real per-segment video slot seconds from
        // voiceover_v1.json.segment_slot_durations. These already fold in the
        // crossfade/tail compensation, so their cumulative sums match where
        // each segment actually starts in final_complete_video_v1.mp4. Only
        // override when a finite, positive value exists for this segment;
        // otherwise keep the fallback so ad/story/older tasks don't regress.
        if (Array.isArray(durations)) {
            const real = durations[i];
            if (typeof real === 'number' && isFinite(real) && real > 0) {
                dur = real;
            }
        }

        const startTime = cursor;
        cursor += dur;

        out.push({
            index: i,
            frameId,
            subVideoIndex,
            sceneType: isFrame ? (item.scene_type || '') : (item.scene_type || ''),
            shotType: isFrame ? (item.shot_type || '') : '',
            transition: isFrame ? (item.transition || '') : '',
            cameraMovement: isFrame ? (item.camera_movement || '') : '',
            textOverlay: isFrame ? (item.text_overlay || '') : '',
            videoDescription: isFrame ? (item.video_description || '') : '',
            firstImageDescription: isFrame ? (item.first_image_description || '') : '',
            lastImageDescription: isFrame ? (item.last_image_description || '') : '',
            duration: dur,
            startTime,
            endTime: cursor,
            narration: readSegmentNarration(seg) ||
                (isFrame ? '' : readSegmentNarration(item)),
        });
    });

    return { segments: out, totalDuration: cursor };
}

/**
 * Compute tile flex-grow weights from segment durations. Width is proportional
 * to duration, but clamped so a very short/long segment stays legible.
 * @param {Array<{duration:number}>} model  segments from buildTimelineModel
 * @param {{min?:number, max?:number}} [opts]
 * @returns {number[]} one weight per segment
 */
export function computeTileWeights(model, opts = {}) {
    const min = opts.min != null ? opts.min : 0.6;
    const max = opts.max != null ? opts.max : 3.0;
    const durs = (model || []).map(s => (s && s.duration > 0) ? s.duration : 1);
    const total = durs.reduce((a, b) => a + b, 0) || durs.length || 1;
    const avg = total / (durs.length || 1);
    return durs.map((d) => {
        const w = d / (avg || 1);
        return Math.max(min, Math.min(max, w));
    });
}

/**
 * Which segment is playing at a given time? Returns the index or -1.
 * Robust to approximate durations: clamps to the last segment past the end.
 * @param {Array<{startTime:number,endTime:number}>} model
 * @param {number} time  seconds into the whole video
 * @returns {number}
 */
export function segmentAtTime(model, time) {
    if (!Array.isArray(model) || !model.length) return -1;
    if (!isFinite(time) || time < 0) return 0;
    for (let i = 0; i < model.length; i++) {
        const s = model[i];
        if (time >= s.startTime && time < s.endTime) return i;
    }
    // Past the computed end -> last segment (durations may under/overshoot the
    // real media length).
    return model.length - 1;
}

/**
 * Map a per-segment (sub-clip) currentTime back to the whole-video time. When
 * the preview plays a single sub_video clip, its currentTime is relative to
 * that clip; add the segment's start offset for playhead maths.
 * @param {Array} model
 * @param {number} segIndex
 * @param {number} clipTime
 * @returns {number}
 */
export function globalTimeForClip(model, segIndex, clipTime) {
    if (!Array.isArray(model) || segIndex < 0 || segIndex >= model.length) {
        return clipTime || 0;
    }
    return model[segIndex].startTime + (clipTime || 0);
}

/** Format seconds as a compact "3.0s" / "1:05" label. */
export function fmtDuration(seconds) {
    if (!isFinite(seconds) || seconds <= 0) return '0s';
    if (seconds < 60) return `${(Math.round(seconds * 10) / 10)}s`;
    const m = Math.floor(seconds / 60);
    const s = Math.round(seconds % 60);
    return `${m}:${String(s).padStart(2, '0')}`;
}

/** Short human label for a transition string (first few words). */
export function shortTransition(transition) {
    const t = String(transition || '').trim();
    if (!t) return '';
    // Collapse verbose "Fade into the next scene" -> "Fade".
    const first = t.split(/[\s,]+/)[0];
    return first || t;
}

// ----------------------------------------------------------------------------
// Rendering / controller (DOM). Only used in the browser.
// ----------------------------------------------------------------------------

/** Classify a critic block into pass/warn/fail/none for the quality dot. */
function criticVerdict(critic) {
    if (window.ArtalorCritic && typeof window.ArtalorCritic._classify === 'function') {
        return window.ArtalorCritic._classify(critic);
    }
    // Fallback classification (kept in sync with critic.js semantics).
    if (!critic || typeof critic !== 'object') return 'none';
    if (critic.passed === false || critic.should_regenerate === true) return 'fail';
    const scores = critic.scores || {};
    const sem = [];
    if (typeof scores.consistency === 'number') sem.push(scores.consistency * 100);
    if (typeof scores.prompt_alignment === 'number') sem.push(scores.prompt_alignment * 100);
    if (sem.some(p => p < 60)) return 'warn';
    if (critic.passed === true) return 'pass';
    return 'none';
}

const VERDICT_TITLE = {
    pass: 'Passed critic',
    warn: 'Passed with notes',
    fail: 'Flagged by critic',
    none: 'Not evaluated',
};

/**
 * The storyboard timeline controller. Renders tiles into a host element and
 * emits selection events. Playhead sync is driven externally by results.js
 * calling setPlayheadTime()/setActiveByIndex().
 */
export class StoryboardTimeline {
    /**
     * @param {HTMLElement} host  the .storyboard-timeline container
     * @param {object} [opts]
     * @param {(segment:object)=>void} [opts.onSelect]  tile clicked
     */
    constructor(host, opts = {}) {
        this.host = host;
        this.onSelect = opts.onSelect || (() => {});
        this.taskId = opts.taskId || '';
        this.model = [];
        this.weights = [];
        this.activeIndex = -1;
        this._tileEls = [];
        this._built = false;
    }

    /**
     * Load + render from already-fetched sidecar configs.
     * @param {object} params
     * @param {object|null} params.storyboard
     * @param {object|null} params.monologue
     * @param {string} params.taskId
     * @param {Array<number>|null} [params.durations]  authoritative per-segment
     *   video slot seconds (voiceover_v1.json.segment_slot_durations); when
     *   present, timeline start/end times track the real final video.
     */
    render({ storyboard, monologue, taskId, durations }) {
        if (!this.host) return;
        if (taskId) this.taskId = taskId;
        const built = buildTimelineModel(storyboard, monologue, 3, durations || null);
        this.model = built.segments;
        this.totalDuration = built.totalDuration;
        this.weights = computeTileWeights(this.model);
        this._paint();
    }

    _paint() {
        if (!this.host) return;
        this._tileEls = [];
        if (!this.model.length) {
            this.host.innerHTML =
                '<div class="tl-empty"><i class="fas fa-film" aria-hidden="true"></i>' +
                ' Storyboard timeline will appear here once the storyboard is generated.</div>';
            this._built = false;
            return;
        }

        const track = document.createElement('div');
        track.className = 'tl-track';
        track.setAttribute('role', 'listbox');
        track.setAttribute('aria-label', 'Storyboard segments');

        this.model.forEach((seg, i) => {
            const tile = document.createElement('div');
            tile.className = 'tl-tile';
            tile.style.flexGrow = String(this.weights[i] || 1);
            tile.dataset.index = String(i);
            tile.dataset.subVideoIndex = String(seg.subVideoIndex);
            tile.setAttribute('role', 'option');
            tile.setAttribute('tabindex', i === 0 ? '0' : '-1');
            tile.setAttribute('aria-selected', 'false');

            const narration = seg.narration || seg.videoDescription || '';
            const shot = seg.shotType ? seg.shotType.replace(/_/g, ' ') : '';
            const trans = shortTransition(seg.transition);
            const label = `Segment ${i + 1}${shot ? ', ' + shot : ''}, ${fmtDuration(seg.duration)}`;
            tile.setAttribute('aria-label', label);

            // Segment first-image thumbnail. The three workflows disagree on
            // the on-disk name: ad/story write image_first_v1.png, narrative
            // writes image_first.png. Try the versioned name first and fall
            // back to the unversioned one via onerror before giving up.
            const subDir = this.taskId
                ? `../projects/${this.taskId}/sub_video_${seg.subVideoIndex}`
                : '';
            const thumbSrc = subDir ? `${subDir}/image_first_v1.png` : '';
            const thumbAlt = subDir ? `${subDir}/image_first.png` : '';

            tile.innerHTML = `
                <div class="tl-thumb">
                    ${thumbSrc
                        ? `<img src="${_escape(thumbSrc)}" alt="" loading="lazy"
                              data-fallback="${_escape(thumbAlt)}"
                              onerror="if(this.dataset.fallback){var f=this.dataset.fallback;this.dataset.fallback='';this.src=f;}else{this.style.display='none';this.parentElement.classList.add('tl-thumb-missing');}">`
                        : ''}
                    <span class="tl-pending" aria-hidden="true"><i class="fas fa-hourglass-half"></i></span>
                    <span class="tl-quality-dot tl-q-none" title="Not evaluated" aria-hidden="true"></span>
                    <span class="tl-frame-num" aria-hidden="true">${i + 1}</span>
                    <span class="tl-duration" aria-hidden="true">${_escape(fmtDuration(seg.duration))}</span>
                </div>
                <div class="tl-meta">
                    <div class="tl-badges">
                        ${shot ? `<span class="tl-badge tl-badge-shot" title="Shot type">${_escape(shot)}</span>` : ''}
                        ${trans ? `<span class="tl-badge tl-badge-trans" title="${_escape(seg.transition)}"><i class="fas fa-arrow-right-arrow-left" aria-hidden="true"></i> ${_escape(trans)}</span>` : ''}
                    </div>
                    <div class="tl-narration" title="${_escape(narration)}">${_escape(narration)}</div>
                </div>`;

            tile.addEventListener('click', () => this.select(i, true));
            tile.addEventListener('keydown', (e) => this._onTileKey(e, i));

            track.appendChild(tile);
            this._tileEls.push(tile);
        });

        this.host.innerHTML = '';
        this.host.appendChild(track);
        this._built = true;

        // Re-apply active state + decorate quality dots after (re)paint.
        if (this.activeIndex >= 0) this._applyActive(this.activeIndex);
        this._decorateQualityDots();
    }

    _onTileKey(e, i) {
        const n = this.model.length;
        if (!n) return;
        let target = null;
        if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
            target = Math.min(n - 1, i + 1);
        } else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
            target = Math.max(0, i - 1);
        } else if (e.key === 'Home') {
            target = 0;
        } else if (e.key === 'End') {
            target = n - 1;
        } else if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            this.select(i, true);
            return;
        } else {
            return;
        }
        e.preventDefault();
        const el = this._tileEls[target];
        if (el) el.focus();
    }

    /**
     * Select a segment by index. Highlights the tile and fires onSelect.
     * @param {number} i
     * @param {boolean} [fromUser]  true when triggered by a click/keyboard
     */
    select(i, fromUser = false) {
        if (i < 0 || i >= this.model.length) return;
        this._applyActive(i, true);
        if (fromUser) this.onSelect(this.model[i]);
    }

    /** Highlight the tile at index i without firing onSelect (playhead sync). */
    setActiveByIndex(i) {
        if (i < 0 || i >= this.model.length || i === this.activeIndex) return;
        this._applyActive(i, false);
    }

    /** Highlight based on a whole-video time (seconds). */
    setPlayheadTime(time) {
        const i = segmentAtTime(this.model, time);
        if (i >= 0) this.setActiveByIndex(i);
    }

    _applyActive(i, scrollIntoView = false) {
        this.activeIndex = i;
        this._tileEls.forEach((el, j) => {
            const active = j === i;
            el.classList.toggle('active', active);
            el.setAttribute('aria-selected', active ? 'true' : 'false');
            el.setAttribute('tabindex', active ? '0' : '-1');
        });
        const el = this._tileEls[i];
        if (el && scrollIntoView && typeof el.scrollIntoView === 'function') {
            el.scrollIntoView({ inline: 'nearest', block: 'nearest',
                behavior: (window.a11y && window.a11y.prefersReducedMotion && window.a11y.prefersReducedMotion()) ? 'auto' : 'smooth' });
        }
    }

    /**
     * Reflect live pipeline progress: mark tiles whose media has appeared as
     * "ready" (thumbnail loaded) and the rest as pending. Called by results.js
     * from the asset refresh with the set of ready sub_video indices.
     * @param {Set<number>|Array<number>} readyIndices
     */
    setReadyIndices(readyIndices) {
        const ready = readyIndices instanceof Set ? readyIndices : new Set(readyIndices || []);
        this._tileEls.forEach((el) => {
            const idx = Number(el.dataset.subVideoIndex);
            el.classList.toggle('tl-ready', ready.has(idx));
            el.classList.toggle('tl-generating', !ready.has(idx));
        });
    }

    /**
     * Fetch each segment's critic sidecar and paint its quality dot. Uses the
     * caller-provided fetcher (results.js's cached fetchCriticForAsset) so we
     * don't re-implement caching or double-fetch.
     * @param {(relPath:string)=>Promise<object|null>} [fetchCritic]
     */
    async decorateQuality(fetchCritic) {
        this._fetchCritic = fetchCritic || this._fetchCritic;
        await this._decorateQualityDots();
    }

    async _decorateQualityDots() {
        if (!this._fetchCritic || !this.taskId) return;
        await Promise.all(this.model.map(async (seg, i) => {
            const rel = `${this.taskId}/sub_video_${seg.subVideoIndex}/video_v1.mp4`;
            let critic = null;
            try { critic = await this._fetchCritic(rel); } catch (_e) { /* ignore */ }
            const tile = this._tileEls[i];
            if (!tile) return;
            const dot = tile.querySelector('.tl-quality-dot');
            if (!dot) return;
            const verdict = criticVerdict(critic);
            dot.className = `tl-quality-dot tl-q-${verdict}`;
            dot.title = VERDICT_TITLE[verdict] || 'Not evaluated';
        }));
    }
}

const ArtalorTimeline = {
    // pure helpers (exported for the self-test + reuse)
    parseDurationSeconds,
    extractFrames,
    extractSegments,
    buildTimelineModel,
    computeTileWeights,
    segmentAtTime,
    globalTimeForClip,
    fmtDuration,
    shortTransition,
    // controller
    StoryboardTimeline,
};

if (typeof window !== 'undefined') {
    window.ArtalorTimeline = ArtalorTimeline;
}

export default ArtalorTimeline;
