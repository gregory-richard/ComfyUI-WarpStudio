// The full-size previews of a card, side by side over the whole page: its files' and its newest
// release's. One box at a time.

import { isHttps } from "./text.js";
import { paidChip } from "./updates_card.js";

// The open box: its element, the object URLs of its local previews, and its Escape listener.
let box = null;

function mediaHtml(url, type, attrs, esc) {
  const src = url ? ` src="${esc(url)}"` : "";
  return url && type === "video"
    ? `<video${src}${attrs} preload="auto" muted playsinline controls></video>`
    : `<img${src}${attrs} alt="">`;
}

function cardHtml(version, label, chip, media, esc) {
  const base = version.baseModel
    ? ` <span class="cu-lb-base">${esc(version.baseModel)}</span>`
    : "";
  return (
    `<div class="cu-lb-card">${label}` +
    `<div class="cu-lb-vname">${esc(version.versionName || "?")}${base}${chip}</div>${media}</div>`
  );
}

/* Buzz: downloading the release costs Buzz. Early access is free from its end date (dashed
   badge); a permanent paywall has none (solid badge). Civitai's public API gives no price. */
function paidBadge(version, formatDate, esc) {
  const chip = paidChip(version, { formatDate });
  if (!chip) return "";
  return `<span class="cu-buzz" data-paid="${chip.kind}" title="${esc(chip.title)}">${esc(chip.short)}</span>`;
}

function noPreview() {
  return Object.assign(document.createElement("div"), {
    className: "cu-lb-empty",
    textContent: "No preview",
  });
}

/* `loadLocal(path, urls)` resolves to an object URL of the preview beside a file, or null, and
   adds it to `urls`. */
export function openLightbox(item, { escapeHtml: esc, formatDate, loadLocal }) {
  closeLightbox();
  const files = item.localVersions || [];
  const release = item.newVersions?.[0] || item.hiddenNewVersions?.[0];

  // Same order as the card: the online preview, then the local one, then "No preview".
  // `localFills[i]` is the file whose local preview the element marked `i` falls back to.
  const localFills = [];
  let sections = "";
  for (const v of files) {
    // Only an https address is loaded; a sidecar's other schemes would make the browser call that address.
    const online = isHttps(v.previewUrl) ? v.previewUrl : "";
    if (!online && !v.hasLocalPreview) continue;
    const mark = v.hasLocalPreview ? ` data-local-index="${localFills.length}"` : "";
    if (v.hasLocalPreview) localFills.push(v.modelPath);
    const media = mediaHtml(online, v.previewType, mark, esc);
    sections += cardHtml(v, `<div class="cu-lb-label">Local</div>`, "", media, esc);
  }
  if (isHttps(release?.previewUrl)) {
    const label = `<div class="cu-lb-label" data-role="new">Newest release</div>`;
    const media = mediaHtml(release.previewUrl, release.previewType, "", esc);
    sections += cardHtml(release, label, paidBadge(release, formatDate, esc), media, esc);
  }

  const compare = files.some((v) => v.previewUrl) && release?.previewUrl;
  const creator = item.creatorName
    ? ` <span class="cu-creator">by ${esc(item.creatorName)}</span>`
    : "";
  const overlay = document.createElement("div");
  overlay.className = "cu-lightbox";
  overlay.id = "cu-lightbox";
  overlay.innerHTML = `
    <div class="cu-lb-backdrop"></div>
    <div class="cu-lb-container">
      <div class="cu-lb-header">
        <span class="cu-lb-title">${esc(item.modelName || "Preview")}${creator}</span>
        <button class="cu-lb-close" title="Close">&times;</button>
      </div>
      <div class="cu-lb-body ${compare ? "cu-lb-compare" : ""}">
        ${sections || '<div style="color:#5a6a85;font-style:italic;padding:20px">No previews available</div>'}
      </div>
    </div>`;
  document.body.appendChild(overlay);

  const onKey = (event) => {
    if (event.key === "Escape") closeLightbox();
  };
  const own = { overlay, urls: new Set(), onKey };
  box = own;

  const fillLocal = async (el, path) => {
    const url = await loadLocal(path, own.urls);
    if (box !== own) {
      // Closed while the request was in flight.
      if (url) URL.revokeObjectURL(url);
      return;
    }
    if (!url) {
      el.replaceWith(noPreview());
      return;
    }
    const img = Object.assign(document.createElement("img"), { alt: "" });
    img.addEventListener("error", () => img.replaceWith(noPreview()), { once: true });
    img.src = url;
    el.replaceWith(img);
  };
  localFills.forEach((path, index) => {
    const el = overlay.querySelector(`[data-local-index="${index}"]`);
    if (!el.getAttribute("src")) fillLocal(el, path);
    else el.addEventListener("error", () => fillLocal(el, path), { once: true });
  });
  requestAnimationFrame(() => overlay.classList.add("cu-lb-open"));

  overlay.querySelector(".cu-lb-backdrop").addEventListener("click", closeLightbox);
  overlay.querySelector(".cu-lb-close").addEventListener("click", closeLightbox);
  document.addEventListener("keydown", onKey);
}

function closeLightbox() {
  if (!box) return;
  box.overlay.remove();
  for (const url of box.urls) URL.revokeObjectURL(url);
  // Every way of closing must drop the key listener, or one accumulates per open and they
  // all fire on the next Escape.
  document.removeEventListener("keydown", box.onKey);
  box = null;
}
