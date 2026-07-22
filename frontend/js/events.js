// -----------------------------------------------------------------------------
// © 2026 Artalor
// Artalor Project — All rights reserved.
// Licensed for personal and educational use only.
// Commercial use or redistribution prohibited.
// See LICENSE.md for full terms.
// -----------------------------------------------------------------------------

// ============================================================================
// events.js — real-time workflow progress transport.
//
// Primary path: EventSource against GET /api/events/<task_id> (Server-Sent
// Events). The backend derives progress from task files and pushes `progress`
// events, ending the stream with a `done` event.
//
// Fallback path: if EventSource is unavailable or errors, we transparently
// fall back to polling GET /api/progress/<task_id> on an interval. Both paths
// deliver the SAME snapshot shape to onProgress, so the UI renderer is shared.
//
// Snapshot shape (from backend _compute_progress):
//   { status, workflow_type, stage_index, stage_label, current_node,
//     percent, stages: [labels...], asset_count }
// status ∈ running | complete | error | stopped | idle | not_found
// ============================================================================

const POLL_INTERVAL_MS = 3000;

/**
 * Subscribe to progress for a task. Returns a controller with .close().
 *
 * @param {string} taskId
 * @param {object} opts
 * @param {string} [opts.sourceParam]  e.g. "?source=showcase" or ""
 * @param {(snap:object)=>void} [opts.onProgress]  called on each snapshot
 * @param {(snap:object)=>void} [opts.onDone]  called when the stream ends
 * @param {(err:any)=>void} [opts.onError]  called on transport error
 * @returns {{ close: ()=>void, mode: ()=>string }}
 */
export function subscribeProgress(taskId, opts = {}) {
    const sourceParam = opts.sourceParam || '';
    const onProgress = opts.onProgress || (() => {});
    const onDone = opts.onDone || (() => {});
    const onError = opts.onError || (() => {});

    let closed = false;
    let mode = 'sse';
    let es = null;
    let pollTimer = null;
    let sawAnyEvent = false;

    function cleanup() {
        if (es) {
            try { es.close(); } catch (_e) { /* ignore */ }
            es = null;
        }
        if (pollTimer) {
            clearInterval(pollTimer);
            pollTimer = null;
        }
    }

    function close() {
        closed = true;
        cleanup();
    }

    // ---- Polling fallback ----------------------------------------------------
    async function pollOnce() {
        if (closed) return;
        try {
            const url = `/api/progress/${taskId}${sourceParam}`;
            const res = await fetch(url, { cache: 'no-store' });
            if (!res.ok) {
                if (res.status === 404) {
                    onProgress({ status: 'not_found', percent: 0, stages: [] });
                    stopPolling('not_found');
                }
                return;
            }
            const snap = await res.json();
            onProgress(snap);
            if (snap.status === 'complete' || snap.status === 'error' || snap.status === 'not_found') {
                stopPolling(snap.status);
            }
        } catch (err) {
            onError(err);
        }
    }

    function stopPolling(status) {
        cleanup();
        onDone({ status });
    }

    function startPolling() {
        mode = 'poll';
        cleanup();
        if (closed) return;
        pollOnce();
        pollTimer = setInterval(pollOnce, POLL_INTERVAL_MS);
    }

    // ---- Primary SSE path ----------------------------------------------------
    function startSse() {
        if (typeof window === 'undefined' || typeof window.EventSource === 'undefined') {
            startPolling();
            return;
        }
        try {
            const url = `/api/events/${taskId}${sourceParam}`;
            es = new EventSource(url);

            es.addEventListener('progress', (evt) => {
                sawAnyEvent = true;
                try {
                    onProgress(JSON.parse(evt.data));
                } catch (_e) { /* ignore malformed */ }
            });

            es.addEventListener('open', () => { sawAnyEvent = true; });

            es.addEventListener('done', (evt) => {
                let payload = {};
                try { payload = JSON.parse(evt.data); } catch (_e) { /* ignore */ }
                cleanup();
                onDone(payload);
            });

            es.addEventListener('error', () => {
                // EventSource fires 'error' on network hiccups and on close.
                if (closed) return;
                // If we never received a single event, the endpoint is likely
                // unsupported/broken → fall back to polling permanently.
                if (!sawAnyEvent) {
                    onError(new Error('SSE connection failed; falling back to polling'));
                    startPolling();
                }
                // Otherwise EventSource auto-reconnects; let it.
            });
        } catch (err) {
            onError(err);
            startPolling();
        }
    }

    startSse();

    return {
        close,
        mode: () => mode,
    };
}
