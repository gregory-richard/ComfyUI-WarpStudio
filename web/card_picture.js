// A version's picture on an Updates or Issues card: the card's big one and each row's thumbnail.
// The online picture, else the file's local preview, else the holder's empty look. What to show
// is on the row itself (data-pic, data-pic-type and data-local-path, see updates_card.js).

import { isHttps } from "./text.js";
import { CARD_COPY, PICTURE_WIDTH, THUMB_WIDTH, sizedImage } from "./updates_card.js";

// Online pictures that failed to load: not asked for again.
const deadPictures = new Set();

export const forgetDeadPictures = () => deadPictures.clear();

const noPreviewTile = () =>
  Object.assign(document.createElement("span"), {
    className: "cu-g-noimg",
    textContent: CARD_COPY.noPreview,
    title: CARD_COPY.noPreview,
  });

/* `loadLocal(path)` resolves to an object URL of the preview beside a file, or null. */
export function showCardPicture(card, row, loadLocal) {
  const holder = card.querySelector(".cu-g-thumb");
  showPicture(holder, row, { width: PICTURE_WIDTH, empty: noPreviewTile, loadLocal });
}

export function showRowThumb(row, loadLocal) {
  const holder = row.querySelector(".cu-u-tn");
  // A thumbnail without a picture is its empty tile.
  showPicture(holder, row, { width: THUMB_WIDTH, empty: () => null, loadLocal });
}

function showPicture(holder, row, look) {
  const { pic, picType, localPath } = row.dataset;
  const video = picType === "video";
  if (video && isHttps(pic) && !deadPictures.has(pic)) showVideo(holder, pic, localPath, look);
  // A dead video, or a picture: an img, at the holder's width.
  else showImage(holder, video ? "" : sizedImage(pic, look.width), localPath, look);
}

function put(holder, el) {
  if (holder.firstElementChild) holder.firstElementChild.replaceWith(el);
  else holder.append(el);
  return el;
}

function showVideo(holder, url, localPath, look) {
  const src = `${url}#t=0.5`;
  let video = holder.firstElementChild;
  if (video?.tagName !== "VIDEO" || video.getAttribute("src") !== src) {
    video = Object.assign(document.createElement("video"), {
      preload: "metadata",
      muted: true,
      playsInline: true,
      src,
    });
    put(holder, video);
  }
  video._cuLocal = localPath;
  if (video._cuWired) return;
  video._cuWired = true;
  // A dead online video falls back the same way, to a picture.
  video.addEventListener(
    "error",
    () => {
      if (!video.parentNode) return;
      deadPictures.add(url);
      const img = Object.assign(document.createElement("img"), { alt: "" });
      video.replaceWith(img);
      wireImage(img, video._cuLocal, true, look);
    },
    { once: true }
  );
}

/* An img already there is reused, so a swap keeps the old picture until the new one is in. */
function showImage(holder, url, localPath, look) {
  const src = deadPictures.has(url) ? "" : url;
  const current = holder.firstElementChild;
  if (!src && !localPath) {
    const blank = look.empty();
    if (!blank) current?.remove();
    else if (!current?.classList.contains(blank.className)) put(holder, blank);
    return;
  }
  const img =
    current?.tagName === "IMG"
      ? current
      : put(holder, Object.assign(document.createElement("img"), { alt: "", decoding: "async" }));
  const same = src && img.getAttribute("src") === src;
  wireImage(img, localPath, !src, look);
  if (same) return;
  if (src) img.src = src;
  else img.removeAttribute("src");
}

// The local copy is the last resort: try it once, then show the empty look.
// `loadNow` skips the online picture (there is none, or it already failed).
// Wiring the same img again (a row swap) silences what was pending for the last one.
function wireImage(img, localPath, loadNow, { empty, loadLocal }) {
  const token = {};
  img._cuWire = token;
  const live = () => img._cuWire === token && Boolean(img.parentNode);
  const showEmpty = () => {
    if (!live()) return;
    const blank = empty();
    if (blank) img.replaceWith(blank);
    else img.remove();
  };
  let triedLocal = false;
  const tryLocal = async () => {
    triedLocal = true;
    const url = await loadLocal(localPath);
    if (!live()) return;
    if (url) img.src = url;
    else showEmpty();
  };
  img.onerror = () => {
    if (!live()) return;
    const failed = img.getAttribute("src") || "";
    if (isHttps(failed)) deadPictures.add(failed);
    if (localPath && !triedLocal) tryLocal();
    else showEmpty();
  };
  if (!loadNow) return;
  if (localPath) tryLocal();
  else showEmpty();
}
