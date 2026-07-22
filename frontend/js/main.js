// -----------------------------------------------------------------------------
// © 2026 Artalor
// Artalor Project — All rights reserved.
// Licensed for personal and educational use only.
// Commercial use or redistribution prohibited.
// See LICENSE.md for full terms.
// -----------------------------------------------------------------------------

// ============================================================================
// main.js — module entry point for the Workspace (results.html).
//
// Wires the SSE transport (events.js) to the pipeline-monitor UI (progress.js)
// and exposes a small, stable bridge on `window.ArtalorProgress` that the
// (classic-script) results.js consumes. This lets us drop the three always-on
// polling loops in results.js and replace the indeterminate marquee with a
// real progress monitor, without rewriting the tightly-coupled asset renderer.
//
// Bridge API (window.ArtalorProgress):
//   start(taskId, { sourceParam, onProgress, onDone })  -> begins SSE (or poll)
//   stop()                                              -> tears down transport
//   reset()                                             -> resets ETA/monotonic
//   render(snap)                                        -> paint a snapshot
//   mode()                                              -> 'sse' | 'poll'
// ============================================================================

import { subscribeProgress } from './events.js';
import { ProgressMonitor } from './progress.js';
import { trapFocus, prefersReducedMotion } from './a11y.js';
import { getApiKeys } from './config.js';
// Side-effect import: exposes window.ArtalorCritic (quality-score renderer)
// for the classic-script results.js. Keep after escape.js is available.
import './critic.js';
// Side-effect import: exposes window.ArtalorTimeline (storyboard timeline /
// enhanced reviewer) for the classic-script results.js.
import './timeline.js';

let controller = null;
let monitor = null;

function ensureMonitor() {
    if (monitor) return monitor;
    const el = document.getElementById('progress-monitor');
    if (el) monitor = new ProgressMonitor(el);
    return monitor;
}

const ArtalorProgress = {
    /**
     * Begin streaming progress for a task. onProgress/onDone let results.js
     * react (refresh assets, toggle buttons) alongside the built-in UI paint.
     */
    start(taskId, opts = {}) {
        this.stop();
        const m = ensureMonitor();
        const userOnProgress = opts.onProgress || (() => {});
        const userOnDone = opts.onDone || (() => {});
        controller = subscribeProgress(taskId, {
            sourceParam: opts.sourceParam || '',
            onProgress: (snap) => {
                if (m) m.update(snap);
                userOnProgress(snap);
            },
            onDone: (payload) => {
                userOnDone(payload);
            },
            onError: (err) => {
                console.warn('[ArtalorProgress] transport error:', err && err.message);
            },
        });
        return controller;
    },

    stop() {
        if (controller) {
            try { controller.close(); } catch (_e) { /* ignore */ }
            controller = null;
        }
    },

    reset() {
        const m = ensureMonitor();
        if (m) m.reset();
    },

    render(snap) {
        const m = ensureMonitor();
        if (m) m.update(snap);
    },

    mode() {
        return controller ? controller.mode() : 'idle';
    },
};

// Expose the bridge + a11y helpers for the classic-script consumers.
window.ArtalorProgress = ArtalorProgress;
window.a11y = { trapFocus, prefersReducedMotion };
window.getApiKeys = getApiKeys;

// Honor reduced-motion for any CSS-driven animation on this page.
if (prefersReducedMotion()) {
    document.documentElement.classList.add('reduced-motion');
}

// Signal readiness so results.js (loaded after this module) can hook in even
// though module scripts are deferred by default.
document.dispatchEvent(new CustomEvent('artalor:progress-ready'));
