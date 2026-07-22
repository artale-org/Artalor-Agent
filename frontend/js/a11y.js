// -----------------------------------------------------------------------------
// © 2026 Artalor
// Artalor Project — All rights reserved.
// Licensed for personal and educational use only.
// Commercial use or redistribution prohibited.
// See LICENSE.md for full terms.
// -----------------------------------------------------------------------------

// ============================================================================
// a11y.js — accessibility helpers shared across pages.
//   - trapFocus(): keyboard focus trap + Escape handling for dialogs/modals.
//   - prefersReducedMotion(): honor the OS "reduce motion" setting.
// ============================================================================

const FOCUSABLE = [
    'a[href]', 'button:not([disabled])', 'input:not([disabled])',
    'select:not([disabled])', 'textarea:not([disabled])',
    '[tabindex]:not([tabindex="-1"])'
].join(',');

/**
 * Trap Tab/Shift+Tab focus within a container and wire Escape → onClose.
 * Returns a release() function that removes listeners and restores focus.
 *
 * @param {HTMLElement} container
 * @param {() => void} [onClose]  invoked when Escape is pressed
 * @returns {() => void} release
 */
export function trapFocus(container, onClose) {
    if (!container) return () => {};
    const previouslyFocused = document.activeElement;

    function focusables() {
        return Array.from(container.querySelectorAll(FOCUSABLE))
            .filter(el => el.offsetParent !== null || el === document.activeElement);
    }

    // Move focus into the dialog.
    const first = focusables()[0];
    if (first) {
        first.focus();
    } else if (typeof container.focus === 'function') {
        container.focus();
    }

    function onKeydown(e) {
        if (e.key === 'Escape') {
            if (onClose) onClose();
            return;
        }
        if (e.key !== 'Tab') return;
        const items = focusables();
        if (items.length === 0) return;
        const firstEl = items[0];
        const lastEl = items[items.length - 1];
        if (e.shiftKey && document.activeElement === firstEl) {
            e.preventDefault();
            lastEl.focus();
        } else if (!e.shiftKey && document.activeElement === lastEl) {
            e.preventDefault();
            firstEl.focus();
        }
    }

    container.addEventListener('keydown', onKeydown);

    return function release() {
        container.removeEventListener('keydown', onKeydown);
        if (previouslyFocused && typeof previouslyFocused.focus === 'function') {
            try { previouslyFocused.focus(); } catch (_e) { /* ignore */ }
        }
    };
}

/**
 * @returns {boolean} true if the user has requested reduced motion.
 */
export function prefersReducedMotion() {
    return typeof window !== 'undefined'
        && window.matchMedia
        && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

if (typeof window !== 'undefined') {
    window.a11y = { trapFocus, prefersReducedMotion };
}
