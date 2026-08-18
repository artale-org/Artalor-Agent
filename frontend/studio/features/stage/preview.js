const MEDIA_KINDS = new Set(["image", "video", "audio", "card", "placeholder"]);

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function mediaUrl(take) {
  const candidate = take?.url || take?.source?.url || take?.metadata?.url;
  return typeof candidate === "string" && candidate.trim() ? candidate.trim() : "";
}

function fallback(container, title, detail, kind = "preview") {
  const panel = element("div", "stage-preview__fallback");
  panel.setAttribute("role", "status");
  const icon = element("span", "stage-preview__fallback-icon", kind === "audio" ? "♪" : kind === "placeholder" ? "□" : "!");
  icon.setAttribute("aria-hidden", "true");
  panel.append(icon, element("strong", "stage-preview__fallback-title", title));
  if (detail) panel.append(element("p", "stage-preview__fallback-detail", detail));
  container.replaceChildren(panel);
}

function attachMediaFailure(media, container, take, onError) {
  const fail = () => {
    fallback(container, "Preview unavailable", "The selected take has no readable media file. Its details remain available in the inspector.", take?.kind);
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
      list.append(element("dt", "", key.replaceAll("_", " ")), element("dd", "", value));
    }
    card.append(list);
  }
  container.replaceChildren(card);
}

function renderAudio(container, take, url, onError) {
  const panel = element("div", "stage-preview__audio-panel");
  const artwork = element("div", "stage-preview__audio-art", "♪");
  artwork.setAttribute("aria-hidden", "true");
  const copy = element("div", "stage-preview__audio-copy");
  copy.append(element("span", "stage-preview__eyebrow", take.role || "Audio"), element("strong", "", take.name || "Audio take"));
  const media = element("audio", "stage-preview__audio");
  media.controls = true;
  media.preload = "metadata";
  media.src = url;
  attachMediaFailure(media, container, take, onError);
  panel.append(artwork, copy, media);
  container.append(panel);
}

/** Render a selected take without interpolating user content into markup. */
export function renderPreview(container, take, { onError } = {}) {
  if (!container) return;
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
    fallback(container, "Preview unavailable", "The selected take has no readable media file. Its details remain available in the inspector.", kind);
    return;
  }
  if (kind === "image") {
    const image = element("img", "stage-preview__image");
    image.alt = take.metadata?.alt || take.name || `${take.role || "Selected"} image take`;
    image.decoding = "async";
    image.src = url;
    attachMediaFailure(image, container, take, onError);
    container.append(image);
    return;
  }
  if (kind === "audio") {
    renderAudio(container, take, url, onError);
    return;
  }

  const media = element("video", "stage-preview__video");
  media.controls = true;
  media.preload = "metadata";
  media.src = url;
  media.playsInline = true;
  if (take.metadata?.poster) media.poster = take.metadata.poster;
  attachMediaFailure(media, container, take, onError);
  container.append(media);
}

export function getTakeSourceUrl(take) {
  return mediaUrl(take);
}
