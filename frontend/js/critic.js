// -----------------------------------------------------------------------------
// © 2026 Artalor
// Artalor Project — All rights reserved.
// Licensed for personal and educational use only.
// Commercial use or redistribution prohibited.
// See LICENSE.md for full terms.
// -----------------------------------------------------------------------------

// ============================================================================
// critic.js — surface the agentic self-critique / quality scores.
//
// This is the product differentiator made visible: the pipeline runs VLM +
// deterministic critics on every asset and persists the verdict into each
// asset's `{asset}.json` sidecar under a `critic` key (written by
// backend/domain_components/critics/quality_gate.py::QualityDecision.to_dict).
//
// Critic block shape (per asset sidecar, served via /projects/<...>.json):
//   {
//     stage: "image" | "video" | "final",
//     passed: bool,                 // met the quality bar (or cap-forced pass)
//     should_regenerate: bool,      // failed AND under the regenerate cap
//     attempt: int, max_regenerate: int, cap_reached: bool,
//     critique: string,             // actionable feedback (LLM-influenced)
//     reasons: string[],            // failure / warning notes
//     scores: {                     // 0..1 semantic + raw deterministic metrics
//       consistency?: number,       // product-identity preservation (VLM)
//       prompt_alignment?: number,  // storyboard match (VLM)
//       duration?, gray_variance?, first_frame_variance?, aspect?  // raw
//     }
//   }
//
// Design contract:
//   - PURE render helpers, no network. Callers pass the already-loaded config.
//   - XSS-safe: every server/LLM string goes through escapeHtml (js/escape.js).
//   - Degrades gracefully: no critic block, or a degraded/neutral critic, still
//     renders something sensible (or nothing) rather than throwing.
//   - Exposed on window.ArtalorCritic for the classic-script results.js.
// ============================================================================

const _escape = (v) =>
    (typeof window !== 'undefined' && window.escapeHtml)
        ? window.escapeHtml(v)
        : String(v == null ? '' : v)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

// Human labels + short blurbs for the semantic (0..1) score dimensions. These
// are the meaningful, agent-produced quality axes we want front-and-centre.
const SEMANTIC_DIMENSIONS = {
    consistency: {
        label: 'Product consistency',
        blurb: 'How faithfully the generated frame preserves the reference product (shape, colour, material, logo).',
        icon: 'fa-fingerprint',
    },
    prompt_alignment: {
        label: 'Prompt alignment',
        blurb: 'How well the frame matches its storyboard description (subject, scene, composition, action).',
        icon: 'fa-crosshairs',
    },
};

// Raw deterministic metrics — shown compactly, not as the headline score.
const RAW_METRICS = {
    duration: { label: 'Duration', unit: 's', fixed: 2 },
    gray_variance: { label: 'Frame detail', unit: '', fixed: 0 },
    first_frame_variance: { label: 'Opening frame detail', unit: '', fixed: 0 },
    aspect: { label: 'Aspect ratio', unit: '', fixed: 2 },
};

/**
 * Normalize a raw critic object off an asset config. Returns null when there is
 * no usable critic data so callers can cleanly skip rendering.
 * @param {object|null|undefined} config  the asset's loaded sidecar config
 * @returns {object|null}
 */
export function extractCritic(config) {
    if (!config || typeof config !== 'object') return null;
    const c = config.critic;
    if (!c || typeof c !== 'object') return null;
    return c;
}

/** @returns {Array<{key,label,blurb,icon,score,pct}>} semantic scores present. */
function semanticScores(critic) {
    const scores = (critic && critic.scores) || {};
    const out = [];
    for (const key of Object.keys(SEMANTIC_DIMENSIONS)) {
        const raw = scores[key];
        if (typeof raw === 'number' && isFinite(raw)) {
            out.push({
                key,
                ...SEMANTIC_DIMENSIONS[key],
                score: raw,
                pct: Math.round(Math.max(0, Math.min(1, raw)) * 100),
            });
        }
    }
    return out;
}

/** Overall pass/warn/fail classification for badges + accents. */
function classify(critic) {
    if (!critic) return 'none';
    // A real (non-forced) rejection.
    if (critic.passed === false || critic.should_regenerate === true) return 'fail';
    // Passed only because the regenerate cap was hit despite issues → warn.
    if (critic.passed === true && critic.cap_reached === true &&
        Array.isArray(critic.reasons) &&
        critic.reasons.some(r => /cap reached|despite quality issues/i.test(String(r)))) {
        return 'warn';
    }
    // Low semantic score even though passed → soft warn so users notice.
    const sem = semanticScores(critic);
    if (sem.length && sem.some(s => s.pct < 60)) return 'warn';
    return 'pass';
}

const VERDICT_META = {
    pass: { label: 'Passed critic', icon: 'fa-shield-halved', cls: 'pass' },
    warn: { label: 'Passed with notes', icon: 'fa-triangle-exclamation', cls: 'warn' },
    fail: { label: 'Flagged by critic', icon: 'fa-circle-xmark', cls: 'fail' },
    none: { label: 'Not evaluated', icon: 'fa-circle-question', cls: 'none' },
};

/** Overall quality figure (0..100) used for the ring/summary. */
function overallScore(critic) {
    const sem = semanticScores(critic);
    if (!sem.length) return null;
    const avg = sem.reduce((a, s) => a + s.pct, 0) / sem.length;
    return Math.round(avg);
}

function scoreTier(pct) {
    if (pct == null) return 'none';
    if (pct >= 80) return 'pass';
    if (pct >= 60) return 'warn';
    return 'fail';
}

/**
 * Small corner badge for an asset thumbnail. Returns an HTMLElement, or null
 * when there is nothing meaningful to show (no critic / fully degraded).
 * @param {object|null} critic
 * @returns {HTMLElement|null}
 */
export function buildAssetBadge(critic) {
    if (!critic) return null;
    const verdict = classify(critic);
    if (verdict === 'none') return null;

    const meta = VERDICT_META[verdict];
    const overall = overallScore(critic);
    const el = document.createElement('div');
    el.className = `critic-badge critic-${meta.cls}`;
    const scoreTxt = overall != null ? `${overall}` : '';
    el.innerHTML =
        `<i class="fas ${meta.icon}" aria-hidden="true"></i>` +
        (scoreTxt ? `<span class="critic-badge-score">${scoreTxt}</span>` : '');
    // Accessible, human-readable tooltip.
    const parts = [meta.label];
    if (overall != null) parts.push(`quality ${overall}/100`);
    el.title = parts.join(' · ');
    el.setAttribute('aria-label', el.title);
    return el;
}

/**
 * Full quality panel for the inspector (asset details). Returns an HTML string
 * (XSS-safe) ready to inject; empty string when there is no critic data.
 * @param {object|null} critic
 * @returns {string}
 */
export function buildCriticPanelHtml(critic) {
    if (!critic) return '';
    const verdict = classify(critic);
    const meta = VERDICT_META[verdict];
    const sem = semanticScores(critic);
    const overall = overallScore(critic);
    const degraded = !sem.length; // only raw/deterministic data, no VLM judgement

    // Headline verdict row (+ optional overall ring).
    let ringHtml = '';
    if (overall != null) {
        const tier = scoreTier(overall);
        ringHtml =
            `<div class="critic-ring critic-ring-${tier}" role="img" aria-label="Overall quality ${overall} out of 100" style="--pct:${overall}">
                <span class="critic-ring-num">${overall}</span>
             </div>`;
    }

    const attemptTxt = (Number.isFinite(critic.attempt) && Number.isFinite(critic.max_regenerate) && critic.max_regenerate > 0)
        ? `<span class="critic-attempt" title="Self-heal attempts used by the agent">
             <i class="fas fa-rotate" aria-hidden="true"></i> ${_escape(critic.attempt)}/${_escape(critic.max_regenerate)} retries
           </span>`
        : '';

    // Semantic score bars.
    let barsHtml = '';
    if (sem.length) {
        barsHtml = '<div class="critic-scores">' + sem.map((s) => {
            const tier = scoreTier(s.pct);
            return `<div class="critic-score-row">
                <div class="critic-score-head">
                    <span class="critic-score-label"><i class="fas ${s.icon}" aria-hidden="true"></i> ${_escape(s.label)}</span>
                    <span class="critic-score-val critic-${tier}">${s.pct}%</span>
                </div>
                <div class="critic-score-bar"><div class="critic-score-fill critic-fill-${tier}" style="width:${s.pct}%"></div></div>
                <div class="critic-score-blurb">${_escape(s.blurb)}</div>
            </div>`;
        }).join('') + '</div>';
    }

    // Raw / deterministic metrics (compact chips).
    let rawHtml = '';
    const scores = (critic.scores) || {};
    const rawChips = Object.keys(RAW_METRICS)
        .filter((k) => typeof scores[k] === 'number' && isFinite(scores[k]))
        .map((k) => {
            const m = RAW_METRICS[k];
            const val = Number(scores[k]).toFixed(m.fixed);
            return `<span class="critic-chip"><span class="critic-chip-k">${_escape(m.label)}</span><span class="critic-chip-v">${_escape(val)}${_escape(m.unit)}</span></span>`;
        });
    if (rawChips.length) {
        rawHtml = `<div class="critic-raw"><div class="critic-subhead">Technical checks</div><div class="critic-chips">${rawChips.join('')}</div></div>`;
    }

    // Actionable critique text (the agent's own written feedback).
    let critiqueHtml = '';
    const critiqueTxt = (critic.critique || '').trim();
    if (critiqueTxt) {
        critiqueHtml = `<div class="critic-critique">
            <div class="critic-subhead"><i class="fas fa-comment-dots" aria-hidden="true"></i> Critic feedback</div>
            <p>${_escape(critiqueTxt)}</p>
        </div>`;
    }

    // Reasons list (short notes; skip the pure "cap reached" bookkeeping noise
    // unless it's the only signal).
    let reasonsHtml = '';
    const reasons = Array.isArray(critic.reasons) ? critic.reasons.filter(Boolean) : [];
    if (reasons.length) {
        reasonsHtml = `<ul class="critic-reasons">${reasons.map(r => `<li>${_escape(r)}</li>`).join('')}</ul>`;
    }

    const degradedNote = degraded
        ? `<div class="critic-degraded"><i class="fas fa-circle-info" aria-hidden="true"></i> Semantic critic did not run for this asset; showing technical checks only.</div>`
        : '';

    return `<div class="critic-panel critic-${meta.cls}">
        <div class="critic-head">
            ${ringHtml}
            <div class="critic-head-text">
                <div class="critic-verdict"><i class="fas ${meta.icon}" aria-hidden="true"></i> ${_escape(meta.label)}</div>
                <div class="critic-sub">Self-checked by the Artalor quality agent${attemptTxt ? ' · ' : ''}${attemptTxt}</div>
            </div>
        </div>
        ${barsHtml}
        ${critiqueHtml}
        ${rawHtml}
        ${reasonsHtml}
        ${degradedNote}
    </div>`;
}

/**
 * Aggregate many critic blocks into a project-level quality summary object.
 * @param {Array<object>} critics  raw critic blocks (may include nulls)
 * @returns {{count:number, passed:number, warned:number, failed:number,
 *            avgConsistency:number|null, avgAlignment:number|null,
 *            overall:number|null}}
 */
export function summarizeCritics(critics) {
    const clean = (critics || []).filter(c => c && typeof c === 'object');
    const summary = {
        count: clean.length, passed: 0, warned: 0, failed: 0,
        avgConsistency: null, avgAlignment: null, overall: null,
    };
    if (!clean.length) return summary;

    const cons = [], align = [], overalls = [];
    for (const c of clean) {
        const v = classify(c);
        if (v === 'fail') summary.failed++;
        else if (v === 'warn') summary.warned++;
        else summary.passed++;
        const s = (c.scores) || {};
        if (typeof s.consistency === 'number') cons.push(s.consistency * 100);
        if (typeof s.prompt_alignment === 'number') align.push(s.prompt_alignment * 100);
        const o = overallScore(c);
        if (o != null) overalls.push(o);
    }
    const avg = (arr) => arr.length ? Math.round(arr.reduce((a, b) => a + b, 0) / arr.length) : null;
    summary.avgConsistency = avg(cons);
    summary.avgAlignment = avg(align);
    summary.overall = avg(overalls);
    return summary;
}

/**
 * Build the compact project-level quality summary chip HTML for the header /
 * assets panel. Empty string when no critic data is available.
 * @param {object} summary  from summarizeCritics
 * @returns {string}
 */
export function buildSummaryHtml(summary) {
    if (!summary || !summary.count) return '';
    const tier = scoreTier(summary.overall);
    const overallTxt = summary.overall != null ? `${summary.overall}` : '—';
    const chips = [];
    if (summary.avgConsistency != null) {
        chips.push(`<span class="qs-chip"><i class="fas fa-fingerprint" aria-hidden="true"></i> Consistency ${summary.avgConsistency}%</span>`);
    }
    if (summary.avgAlignment != null) {
        chips.push(`<span class="qs-chip"><i class="fas fa-crosshairs" aria-hidden="true"></i> Alignment ${summary.avgAlignment}%</span>`);
    }
    return `<div class="quality-summary quality-${tier}" role="group" aria-label="Project quality summary">
        <div class="qs-ring qs-ring-${tier}" style="--pct:${summary.overall != null ? summary.overall : 0}" role="img" aria-label="Overall quality ${overallTxt} out of 100">
            <span class="qs-ring-num">${overallTxt}</span>
        </div>
        <div class="qs-body">
            <div class="qs-title"><i class="fas fa-shield-halved" aria-hidden="true"></i> Agentic quality check</div>
            <div class="qs-line">
                <span class="qs-verdict qs-pass" title="Assets that passed the critic">${summary.passed} passed</span>
                ${summary.warned ? `<span class="qs-verdict qs-warn" title="Passed with quality notes">${summary.warned} noted</span>` : ''}
                ${summary.failed ? `<span class="qs-verdict qs-fail" title="Flagged by the critic">${summary.failed} flagged</span>` : ''}
            </div>
            <div class="qs-chips">${chips.join('')}</div>
        </div>
    </div>`;
}

const ArtalorCritic = {
    extractCritic,
    buildAssetBadge,
    buildCriticPanelHtml,
    summarizeCritics,
    buildSummaryHtml,
    // Exposed so other modules (e.g. timeline.js quality dots) can reuse the
    // exact pass/warn/fail classification instead of duplicating the logic.
    _classify: classify,
};

if (typeof window !== 'undefined') {
    window.ArtalorCritic = ArtalorCritic;
}

export default ArtalorCritic;
