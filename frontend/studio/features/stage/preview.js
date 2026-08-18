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

function fallback(container, title, detail) {
  const panel = element("div", "stage-preview__fallback");
  panel.setAttribute("role", "status");
  panel.append(element("strong", "stage-preview__fallback-title", title));
  if (detail) panel.append(element("p", "stage-preview__fallback-detail", detail));
  container.replaceChildren(panel);
}

function attachMediaFailure(media, container, take, onError) {
  const fail = () => {
    fallback(container, "Preview unavailable", "The selected take has no readable media file. Its metadata is still available below.");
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

  const entries = Object.entries(metadata).filter(([key, value]) =>
    !["title", "text", "description", "prompt", "url"].includes(key) &&
    (typeof value === "string" || typeof value === "number" || typeof value === "boolean")
  );
  if (entries.length) {
    const list = element("dl", "stage-preview__card-facts");
    for (const [key, value] of entries.slice(0, 8)) {
      list.append(element("dt", "", key), element("dd", "", value));
    }
    card.append(list);
  }
  container.replaceChildren(card);
}

/** Render a selected take without interpolating user content into markup. */
export function renderPreview(container, take, { onError } = {}) {
  if (!container) return;
  container.replaceChildren();

  if (!take) {
    fallback(container, "Choose a take", "Select a shot in Board or Compose, then choose a take to inspect it here.");
    return;
  }

  const kind = MEDIA_KINDS.has(take.kind) ? take.kind : "placeholder";
  const url = mediaUrl(take);

  if (kind === "card") {
    renderCard(container, take);
    return;
  }

  if (kind === "placeholder") {
    fallback(container, "Placeholder take", take.metadata?.message || take.metadata?.description || "Media has not been generated yet.");
    return;
  }

  if (!url || take.available === false) {
    fallback(container, "Preview unavailable", "The selected take has no readable media file. Its metadata is still available below.");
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

  const media = element(kind, `stage-preview__${kind}`);
  media.controls = true;
  media.preload = "metadata";
  media.src = url;
  if (kind === "video") {
    media.playsInline = true;
    if (take.metadata?.poster) media.poster = take.metadata.poster;
  }
  attachMediaFailure(media, container, take, onError);
  container.append(media);
}

export function getTakeSourceUrl(take) {
  return mediaUrl(take);
}
