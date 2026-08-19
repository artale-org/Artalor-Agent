import {
  configureImage,
  configureMediaElement,
  releaseMediaElement,
  resolveMediaSource,
} from "../../core/media.js";

const MEDIA_KINDS = new Set(["image", "video", "audio", "card", "placeholder"]);

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function mediaUrl(take) {
  return resolveMediaSource({
    ...take,
    url: take?.url || take?.source?.url || take?.metadata?.url,
  }, { kind: take?.kind, expectedVersion: take?.version });
}

export function releasePreview(container) {
  container?.querySelectorAll?.("video, audio").forEach(releaseMediaElement);
}

function formatTime(value) {
  if (!Number.isFinite(value) || value < 0) return "--:--";
  const seconds = Math.floor(value % 60).toString().padStart(2, "0");
  const minutes = Math.floor(value / 60);
  if (minutes < 60) return `${minutes}:${seconds}`;
  return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}:${seconds}`;
}

function fallback(container, title, detail, kind = "preview") {
  const panel = element("div", `stage-preview__fallback stage-preview__fallback--${kind}`);
  panel.setAttribute("role", "status");
  const icon = element("span", "stage-preview__fallback-icon", kind === "audio" ? "♪" : kind === "video" ? "▶" : kind === "placeholder" ? "□" : "!");
  icon.setAttribute("aria-hidden", "true");
  const label = element("span", "stage-preview__eyebrow", kind === "placeholder" ? "Placeholder" : `${kind} take`);
  panel.append(icon, label, element("strong", "stage-preview__fallback-title", title));
  if (detail) panel.append(element("p", "stage-preview__fallback-detail", detail));
  container.replaceChildren(panel);
}

function attachMediaFailure(media, container, take, onError) {
  const fail = () => {
    const kind = take?.kind || "preview";
    fallback(container, `${kind === "audio" ? "Audio" : kind === "video" ? "Video" : "Preview"} unavailable`, "The source file could not be read. You can still inspect its metadata and source details.", kind);
    onError?.(take);
  };
  media.addEventListener("error", fail, { once: true });
}

function renderCard(container, take) {
  const card = element("article", "stage-preview__card");
  const metadata = take.metadata && typeof take.metadata === "object" ? take.metadata : {};
  card.append(element("p", "stage-preview__eyebrow", take.role || "Card"));
  card.append(element("h3", "stage-preview__card-title", metadata.title || take.name || "Untitled card"));
  const body = metadata.text || metadata.description || metadata.prompt || take.description;
  if (body) card.append(element("p", "stage-preview__card-body", body));
  else card.append(element("p", "stage-preview__card-body is-empty", "No card copy has been added."));

  const entries = Object.entries(metadata).filter(([key, value]) =>
    !["title", "text", "description", "prompt", "url"].includes(key) &&
    (typeof value === "string" || typeof value === "number" || typeof value === "boolean")
  );
  if (entries.length) {
    const list = element("dl", "stage-preview__card-facts");
    for (const [key, value] of entries.slice(0, 6)) {
      list.append(element("dt", "", key.replaceAll("_", " ")), element("dd", "", typeof value === "boolean" ? (value ? "Yes" : "No") : value));
    }
    card.append(list);
  }
  container.replaceChildren(card);
}

function renderMediaControls(media, kind) {
  const controls = element("div", "stage-media-controls");
  controls.setAttribute("aria-label", `${kind} playback controls`);
  const play = element("button", "stage-media-controls__button", "Play");
  play.type = "button";
  play.setAttribute("aria-label", `Play ${kind}`);
  const scrubber = element("input", "stage-media-controls__scrubber");
  scrubber.type = "range";
  scrubber.min = "0";
  scrubber.max = "1000";
  scrubber.step = "1";
  scrubber.value = "0";
  scrubber.setAttribute("aria-label", `${kind} position`);
  const time = element("output", "stage-media-controls__time", "0:00 / --:--");
  const mute = element("button", "stage-media-controls__button stage-media-controls__button--mute", "Sound");
  mute.type = "button";
  mute.setAttribute("aria-label", `Mute ${kind}`);

  const update = () => {
    const duration = Number.isFinite(media.duration) ? media.duration : NaN;
    const current = Number.isFinite(media.currentTime) ? media.currentTime : 0;
    scrubber.value = Number.isFinite(duration) && duration > 0 ? String(Math.round((current / duration) * 1000)) : "0";
    scrubber.disabled = !Number.isFinite(duration) || duration <= 0;
    time.textContent = `${formatTime(current)} / ${formatTime(duration)}`;
    play.textContent = media.paused ? "Play" : "Pause";
    play.setAttribute("aria-label", `${media.paused ? "Play" : "Pause"} ${kind}`);
    mute.textContent = media.muted ? "Muted" : "Sound";
    mute.setAttribute("aria-label", `${media.muted ? "Unmute" : "Mute"} ${kind}`);
  };
  play.addEventListener("click", async () => {
    if (media.paused) {
      try { await media.play(); } catch { /* Browser reports blocked playback through the media element. */ }
    } else media.pause();
    update();
  });
  mute.addEventListener("click", () => { media.muted = !media.muted; update(); });
  scrubber.addEventListener("input", () => {
    if (Number.isFinite(media.duration)) media.currentTime = (Number(scrubber.value) / 1000) * media.duration;
    update();
  });
  for (const event of ["loadedmetadata", "durationchange", "timeupdate", "play", "pause", "volumechange", "ended"]) media.addEventListener(event, update);
  controls.append(play, scrubber, time, mute);
  update();
  return controls;
}

function renderAudio(container, take, url, onError) {
  const panel = element("div", "stage-preview__audio-panel");
  const artwork = element("div", "stage-preview__audio-art", "♪");
  artwork.setAttribute("aria-hidden", "true");
  const copy = element("div", "stage-preview__audio-copy");
  copy.append(element("span", "stage-preview__eyebrow", take.role || "Audio"), element("strong", "", take.name || "Audio take"), element("span", "stage-preview__audio-status", "Ready to preview"));
  const media = element("audio", "stage-preview__audio");
  configureMediaElement(media, { src: url });
  attachMediaFailure(media, container, take, onError);
  panel.append(artwork, copy, media, renderMediaControls(media, "audio"));
  container.append(panel);
}

/** Render a selected take without interpolating user content into markup. */
export function renderPreview(container, take, { onError } = {}) {
  if (!container) return;
  releasePreview(container);
  container.replaceChildren();

  if (!take) {
    fallback(container, "Choose a take", "Select a variant below to inspect its media and source details.", "placeholder");
    return;
  }

  const kind = MEDIA_KINDS.has(take.kind) ? take.kind : "placeholder";
  const url = mediaUrl(take);
  container.dataset.mediaKind = kind;

  if (kind === "card") {
    renderCard(container, take);
    return;
  }
  if (kind === "placeholder") {
    fallback(container, "Media not generated", take.metadata?.message || take.metadata?.description || "This placeholder is ready for a generated or attached take.", kind);
    return;
  }
  if (!url || take.available === false) {
    const title = kind === "audio" ? "Audio unavailable" : kind === "video" ? "Video unavailable" : "Preview unavailable";
    fallback(container, title, "This take has no readable source file. Its metadata and source details are still available.", kind);
    return;
  }
  if (kind === "image") {
    const image = element("img", "stage-preview__image");
    configureImage(image, {
      src: url,
      alt: take.metadata?.alt || take.name || `${take.role || "Selected"} image take`,
      lazy: false,
      fetchPriority: "high",
      onError: () => {
        fallback(container, "Preview unavailable", "The source file could not be read. You can still inspect its metadata and source details.", kind);
        onError?.(take);
      },
    });
    container.append(image);
    return;
  }
  if (kind === "audio") {
    renderAudio(container, take, url, onError);
    return;
  }

  const shell = element("div", "stage-preview__media-shell");
  const media = element("video", "stage-preview__video");
  configureMediaElement(media, { src: url, poster: take.metadata?.poster });
  attachMediaFailure(media, container, take, onError);
  shell.append(media, renderMediaControls(media, "video"));
  container.append(shell);
}

export function getTakeSourceUrl(take) {
  return mediaUrl(take);
}
