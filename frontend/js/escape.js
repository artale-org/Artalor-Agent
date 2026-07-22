// -----------------------------------------------------------------------------
// © 2026 Artalor
// Artalor Project — All rights reserved.
// Licensed for personal and educational use only.
// Commercial use or redistribution prohibited.
// See LICENSE.md for full terms.
// -----------------------------------------------------------------------------

// ============================================================================
// escape.js — XSS-hardening helpers.
// Server-influenced strings (project name/description/status, asset names,
// node labels, error messages) must be escaped before being placed into
// innerHTML. Prefer escapeHtml() for template-literal HTML and setText() for
// pure text nodes.
// ============================================================================

/**
 * Escape a value for safe interpolation into an HTML template string.
 * Handles null/undefined and non-string input by coercing to string.
 * @param {*} value
 * @returns {string} HTML-escaped text
 */
export function escapeHtml(value) {
    if (value === null || value === undefined) return '';
    return String(value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

/**
 * Escape a value for use inside an HTML attribute *within a single/double
 * quoted context* — same as escapeHtml but named for intent at call sites.
 * @param {*} value
 * @returns {string}
 */
export function escapeAttr(value) {
    return escapeHtml(value);
}

/**
 * Safely set the text content of an element (no HTML parsing at all).
 * @param {Element|null} el
 * @param {*} value
 */
export function setText(el, value) {
    if (!el) return;
    el.textContent = value === null || value === undefined ? '' : String(value);
}

// Expose on window for non-module (legacy) scripts that still build HTML.
if (typeof window !== 'undefined') {
    window.escapeHtml = escapeHtml;
    window.escapeAttr = escapeAttr;
    window.setText = setText;
}
