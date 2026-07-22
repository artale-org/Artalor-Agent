// -----------------------------------------------------------------------------
// © 2026 Artalor
// Artalor Project — All rights reserved.
// Licensed for personal and educational use only.
// Commercial use or redistribution prohibited.
// See LICENSE.md for full terms.
// -----------------------------------------------------------------------------

// ============================================================================
// config.js — shared constants + consistent API-key access across pages.
//
// results.html historically did NOT load auth.js, so window.apiKeysManager was
// undefined there. getStoredApiKeys() reads the same localStorage key the
// ApiKeysManager uses, giving every page a consistent, dependency-free way to
// read keys even when the full manager UI is not present.
// ============================================================================

export const API_KEYS_STORAGE_KEY = 'artalor_api_keys';
export const POLL_INTERVAL_MS = 3000;

/**
 * Read API keys from localStorage without depending on ApiKeysManager.
 * @returns {{openai_api_key?: string, replicate_api_token?: string}}
 */
export function getStoredApiKeys() {
    try {
        const raw = localStorage.getItem(API_KEYS_STORAGE_KEY);
        return raw ? JSON.parse(raw) : {};
    } catch (_e) {
        return {};
    }
}

/**
 * Prefer the live manager if present (index.html), otherwise fall back to
 * localStorage (results.html and anywhere auth.js is not loaded).
 * @returns {object}
 */
export function getApiKeys() {
    if (typeof window !== 'undefined' && window.apiKeysManager
        && typeof window.apiKeysManager.getKeys === 'function') {
        return window.apiKeysManager.getKeys() || {};
    }
    return getStoredApiKeys();
}

if (typeof window !== 'undefined') {
    window.getApiKeys = getApiKeys;
    window.getStoredApiKeys = getStoredApiKeys;
}
