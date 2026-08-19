"""Focused, DOM-free checks for Studio media/performance lifecycle helpers."""
from __future__ import annotations

import base64
import subprocess
import textwrap
from pathlib import Path


REPO = Path(__file__).resolve().parents[3]
MEDIA_SOURCE = base64.b64encode(
    (REPO / "frontend/studio/core/media.js").read_bytes()
).decode("ascii")
MEDIA_MODULE = f"data:text/javascript;base64,{MEDIA_SOURCE}"


def run_module(body: str) -> None:
    source = textwrap.dedent(
        f"""
        import assert from 'node:assert/strict';
        import * as media from {MEDIA_MODULE!r};
        {body}
        """
    )
    result = subprocess.run(
        ["node", "--input-type=module", "-e", source],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_expected_version_uses_explicit_source_without_filename_probe():
    run_module(
        """
        const narrative = {
          version: 1,
          url: '../projects/narrative/sub_video_0/image_first.png',
          versions: [{ version: 1, url: '../projects/narrative/sub_video_0/image_first.png' }],
        };
        assert.equal(media.resolveMediaSource(narrative, { expectedVersion: 'v1' }), narrative.url);
        assert.equal(media.resolveMediaSource({ available: false, url: '/missing.png' }), '');
        assert.equal(media.resolveMediaSource({ url: 'javascript:alert(1)' }), '');
        const source = media.resolveMediaSource({
          currentVersion: 2,
          versions: {
            1: { url: '/image_v1.png' },
            2: { url: '/image_v2.png', current: true },
          },
        });
        assert.equal(source, '/image_v2.png');
        """
    )


def test_lazy_image_configuration_decodes_async_and_falls_back_once():
    run_module(
        """
        class FakeImage {
          listeners = new Map();
          addEventListener(type, listener) { this.listeners.set(type, listener); }
          removeEventListener(type, listener) {
            if (this.listeners.get(type) === listener) this.listeners.delete(type);
          }
          emit(type) { this.listeners.get(type)?.({ type }); }
        }
        const image = new FakeImage();
        let terminalErrors = 0;
        const cleanup = media.configureImage(image, {
          src: '/explicit-v1.png', fallbackSrc: '/explicit-current.png', onError: () => terminalErrors++,
        });
        assert.equal(image.loading, 'lazy');
        assert.equal(image.decoding, 'async');
        assert.equal(image.src, '/explicit-v1.png');
        image.emit('error');
        assert.equal(image.src, '/explicit-current.png');
        assert.equal(terminalErrors, 0);
        image.emit('error');
        assert.equal(terminalErrors, 1);
        cleanup();
        assert.equal(image.listeners.size, 0);
        """
    )


def test_scope_aborts_replaced_work_and_tears_down_listeners_media_and_urls():
    run_module(
        """
        class FakeTarget {
          listeners = new Map();
          addEventListener(type, listener) { this.listeners.set(type, listener); }
          removeEventListener(type, listener) {
            if (this.listeners.get(type) === listener) this.listeners.delete(type);
          }
        }
        const revoked = [];
        URL.createObjectURL = () => 'blob:studio-owned';
        URL.revokeObjectURL = value => revoked.push(value);
        const target = new FakeTarget();
        const element = {
          paused: false, removed: [], loaded: 0,
          pause() { this.paused = true; },
          removeAttribute(name) { this.removed.push(name); },
          querySelectorAll() { return []; },
          load() { this.loaded++; },
        };
        const scope = media.createDisposalScope();
        scope.listen(target, 'change', () => {});
        const first = scope.renewController('project');
        const second = scope.renewController('project');
        assert.equal(first.signal.aborted, true);
        assert.equal(second.signal.aborted, false);
        scope.ownMedia(element);
        assert.equal(scope.ownObjectUrl({}), 'blob:studio-owned');
        scope.dispose();
        scope.dispose();
        assert.equal(scope.signal.aborted, true);
        assert.equal(second.signal.aborted, true);
        assert.equal(target.listeners.size, 0);
        assert.equal(element.paused, true);
        assert.deepEqual(element.removed, ['src', 'poster']);
        assert.equal(element.loaded, 1);
        assert.deepEqual(revoked, ['blob:studio-owned']);
        """
    )


def test_culling_windows_bound_40_shot_and_161_take_dom_work():
    run_module(
        """
        const shots = media.visibleIndexRange({ count: 40, offset: 900, viewport: 600, itemSize: 180, overscan: 2 });
        assert.deepEqual(shots, { start: 3, end: 11 });
        assert.ok(shots.end - shots.start < 40);
        const takes = media.visibleIndexRange({ count: 161, offset: 4800, viewport: 800, itemSize: 160, overscan: 3 });
        assert.deepEqual(takes, { start: 27, end: 38 });
        assert.ok(takes.end - takes.start < 161);
        assert.deepEqual(media.visibleIndexRange({ count: 0, itemSize: 160 }), { start: 0, end: 0 });
        """
    )


def test_media_element_configuration_and_release_reload_decoder():
    run_module(
        """
        const mediaElement = {
          attributes: new Map(), sources: [{ removed: [] }], loaded: 0, paused: false,
          set src(value) { this.attributes.set('src', value); },
          get src() { return this.attributes.get('src'); },
          set poster(value) { this.attributes.set('poster', value); },
          removeAttribute(name) { this.attributes.delete(name); },
          querySelectorAll() { return this.sources.map(source => ({ removeAttribute: name => source.removed.push(name) })); },
          pause() { this.paused = true; },
          load() { this.loaded++; },
        };
        media.configureMediaElement(mediaElement, { src: '/movie.mp4', poster: '/poster.jpg' });
        assert.equal(mediaElement.preload, 'metadata');
        assert.equal(mediaElement.src, '/movie.mp4');
        media.releaseMediaElement(mediaElement);
        assert.equal(mediaElement.paused, true);
        assert.equal(mediaElement.attributes.has('src'), false);
        assert.equal(mediaElement.loaded, 1);
        assert.deepEqual(mediaElement.sources[0].removed, ['src']);
        """
    )


def test_slice_subscription_delegates_selector_and_cleanup():
    run_module(
        """
        let captured;
        let cleaned = 0;
        const store = {
          subscribe(selector, listener, options) {
            captured = { selector, listener, options };
            return () => cleaned++;
          },
        };
        const selector = state => state.selection;
        const listener = () => {};
        const unsubscribe = media.subscribeSlice(store, selector, listener);
        assert.equal(captured.selector, selector);
        assert.equal(captured.listener, listener);
        assert.equal(captured.options.equalityFn, Object.is);
        unsubscribe();
        assert.equal(cleaned, 1);
        """
    )
