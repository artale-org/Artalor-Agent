// -----------------------------------------------------------------------------
// © 2026 Artalor
// Artalor Project — All rights reserved.
// Licensed for personal and educational use only.
// Commercial use or redistribution prohibited.
// See LICENSE.md for full terms.
// -----------------------------------------------------------------------------

// ============================================================================
// progress.js — professional pipeline-monitor UI.
//
// Renders a stage list (with the active stage highlighted + completed ticks),
// a determinate percent bar, the current node, and a derived ETA. Consumes the
// snapshot shape produced by the backend and delivered through events.js.
//
// The renderer is intentionally DOM-diff-lite: it rebuilds the stage list only
// when the stage set changes, and otherwise just toggles classes / text so it
// is cheap to call on every SSE tick.
// ============================================================================

import { escapeHtml, setText } from './escape.js';

const STATUS_META = {
    running: { icon: 'fa-spinner fa-spin', label: 'Processing', cls: 'running' },
    complete: { icon: 'fa-check-circle', label: 'Complete', cls: 'success' },
    error: { icon: 'fa-exclamation-triangle', label: 'Error', cls: 'error' },
    stopped: { icon: 'fa-pause-circle', label: 'Stopped', cls: 'stopped' },
    idle: { icon: 'fa-circle-notch', label: 'Idle', cls: 'idle' },
    not_found: { icon: 'fa-question-circle', label: 'Not found', cls: 'error' },
};

export class ProgressMonitor {
    /**
     * @param {HTMLElement} container  element to render the monitor into
     */
    constructor(container) {
        this.container = container;
        this._stageSignature = null;
        this._startTs = null;
        this._maxPercent = 0;
        this._built = false;
        this._els = {};
    }

    /** Build the static skeleton once. */
    _build() {
        if (this._built || !this.container) return;
        this.container.innerHTML = `
            <div class="pm-header">
                <div class="pm-status">
                    <i class="pm-status-icon fas fa-circle-notch" aria-hidden="true"></i>
                    <span class="pm-status-label">Waiting…</span>
                </div>
                <div class="pm-meta">
                    <span class="pm-percent" aria-live="polite">0%</span>
                    <span class="pm-eta"></span>
                </div>
            </div>
            <div class="pm-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0" aria-label="Workflow progress">
                <div class="pm-bar-fill" style="width:0%"></div>
            </div>
            <div class="pm-current"></div>
            <ol class="pm-stages" aria-label="Pipeline stages"></ol>
        `;
        this._els = {
            statusIcon: this.container.querySelector('.pm-status-icon'),
            statusLabel: this.container.querySelector('.pm-status-label'),
            percent: this.container.querySelector('.pm-percent'),
            eta: this.container.querySelector('.pm-eta'),
            bar: this.container.querySelector('.pm-bar'),
            barFill: this.container.querySelector('.pm-bar-fill'),
            current: this.container.querySelector('.pm-current'),
            stages: this.container.querySelector('.pm-stages'),
        };
        this._built = true;
    }

    _rebuildStages(stages) {
        const sig = (stages || []).join('|');
        if (sig === this._stageSignature) return;
        this._stageSignature = sig;
        const html = (stages || []).map((label, i) =>
            `<li class="pm-stage" data-index="${i}">
                <span class="pm-stage-dot" aria-hidden="true"><i class="fas fa-circle"></i></span>
                <span class="pm-stage-label">${escapeHtml(label)}</span>
             </li>`).join('');
        this._els.stages.innerHTML = html;
    }

    _fmtEta(seconds) {
        if (!isFinite(seconds) || seconds <= 0) return '';
        const s = Math.round(seconds);
        if (s < 60) return `~${s}s left`;
        const m = Math.floor(s / 60);
        const rem = s % 60;
        return `~${m}m ${rem}s left`;
    }

    /**
     * Update the monitor with a progress snapshot.
     * @param {object} snap
     */
    update(snap) {
        if (!this.container) return;
        this._build();
        snap = snap || {};

        this._rebuildStages(snap.stages);

        const status = snap.status || 'idle';
        const meta = STATUS_META[status] || STATUS_META.idle;

        // Percent is monotonic while running (avoids visual regressions from
        // noisy log-tail detection), but honors 100 on complete.
        let percent = Number.isFinite(snap.percent) ? snap.percent : 0;
        if (status === 'complete') {
            percent = 100;
        } else if (status === 'running' || status === 'idle' || status === 'stopped') {
            percent = Math.max(this._maxPercent, percent);
        }
        this._maxPercent = Math.max(this._maxPercent, percent === 100 ? 0 : percent);

        // Status line.
        this._els.statusIcon.className = `pm-status-icon fas ${meta.icon}`;
        setText(this._els.statusLabel, meta.label);
        this.container.classList.remove('running', 'success', 'error', 'stopped', 'idle');
        this.container.classList.add(meta.cls);

        // Percent + bar.
        setText(this._els.percent, `${percent}%`);
        this._els.barFill.style.width = `${percent}%`;
        this._els.bar.setAttribute('aria-valuenow', String(percent));

        // Current node line.
        const nodeLabel = snap.current_node || snap.stage_label || '';
        if (status === 'running' && nodeLabel) {
            this._els.current.innerHTML =
                `<i class="fas fa-microchip" aria-hidden="true"></i> Current: <strong>${escapeHtml(nodeLabel)}</strong>`;
            this._els.current.style.display = '';
        } else if (status === 'complete') {
            this._els.current.innerHTML =
                `<i class="fas fa-check" aria-hidden="true"></i> All stages finished`;
            this._els.current.style.display = '';
        } else {
            this._els.current.style.display = 'none';
        }

        // ETA estimate: linear extrapolation from elapsed vs percent while running.
        if (status === 'running') {
            if (this._startTs === null && percent > 0) this._startTs = Date.now();
            if (this._startTs !== null && percent > 3 && percent < 100) {
                const elapsed = (Date.now() - this._startTs) / 1000;
                const remaining = elapsed * (100 - percent) / Math.max(1, percent);
                setText(this._els.eta, this._fmtEta(remaining));
            } else {
                setText(this._els.eta, '');
            }
        } else {
            setText(this._els.eta, '');
            if (status === 'complete') this._startTs = null;
        }

        // Stage highlighting.
        const activeIdx = Number.isFinite(snap.stage_index) ? snap.stage_index : -1;
        const stageEls = this._els.stages.querySelectorAll('.pm-stage');
        stageEls.forEach((el, i) => {
            el.classList.remove('done', 'active', 'pending');
            const dotIcon = el.querySelector('.pm-stage-dot i');
            if (status === 'complete' || i < activeIdx) {
                el.classList.add('done');
                if (dotIcon) dotIcon.className = 'fas fa-check-circle';
            } else if (i === activeIdx && status === 'running') {
                el.classList.add('active');
                if (dotIcon) dotIcon.className = 'fas fa-spinner fa-spin';
            } else {
                el.classList.add('pending');
                if (dotIcon) dotIcon.className = 'far fa-circle';
            }
        });
    }

    /** Reset internal monotonic/ETA state (e.g. before a rerun). */
    reset() {
        this._maxPercent = 0;
        this._startTs = null;
    }
}
