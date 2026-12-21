// A card's Source dialog: the listings that hold this very file (same SHA256),
// found on Civitai and Hugging Face, to choose from, or a pasted link.
//
// Civitai's own hash lookup names one listing per file, the first upload, which
// can be a repost. The choice is written into the file's info file and later
// checks keep it.

export const SOURCE_COPY = {
  menu: "Choose source…",
  title: "Where this file comes from",
  looking:
    "Looking for this exact file on Civitai and Hugging Face… A large file takes a moment to hash.",
  found: "These listings hold this exact file (same SHA256). Pick the one it belongs to:",
  none: "No other listing holds this exact file. Paste a link if you know one.",
  paste: "Or paste a Civitai or Hugging Face link",
  pick: "Pick a listing or paste a link.",
  use: "Use this source",
  cancel: "Cancel",
  now: "now",
  linking: "Checking that the listing holds this file, then writing its info file…",
  done: (title) => `Source set: ${title}. The renamer can name the file after it now.`,
};

const SITE = { civitai: "Civitai", huggingface: "Hugging Face" };

/* One choice per listing; the one the info file names now is picked and says so. */
export function sourceRowsHtml(matches, escapeHtml) {
  const esc = escapeHtml;
  return (matches || [])
    .map((match) => {
      const what = [match.title, match.version].filter(Boolean).join(" · ");
      const details = [match.baseModel, match.published].filter(Boolean).join(" · ");
      return (
        `<label class="cu-src-row" title="${esc(match.url)}">` +
        `<input type="radio" name="cu-src" value="${esc(match.url)}"${match.current ? " checked" : ""}>` +
        `<span class="cu-src-site">${esc(SITE[match.source] || match.source)}</span>` +
        `<span class="cu-src-main"><span class="cu-src-who">${esc(match.creator || "–")}</span> ` +
        `<span class="cu-src-what">${esc(what)}</span>` +
        (match.current ? ` <span class="cu-src-now">${esc(SOURCE_COPY.now)}</span>` : "") +
        `<span class="cu-src-file">${esc(match.file || "")}${details ? ` — ${esc(details)}` : ""}</span></span>` +
        `</label>`
      );
    })
    .join("");
}

export function sourceDialogHtml(fileName, escapeHtml) {
  const esc = escapeHtml;
  return (
    `<form method="dialog" class="cu-dialog-body" novalidate>` +
    `<p class="cu-dialog-text"><strong>${esc(SOURCE_COPY.title)}</strong><br><span class="cu-src-name">${esc(fileName)}</span></p>` +
    `<p class="cu-dialog-text" data-src-note>${esc(SOURCE_COPY.looking)}</p>` +
    `<div class="cu-src-list" data-src-list></div>` +
    `<input type="url" class="cu-src-url" data-src-url placeholder="${esc(SOURCE_COPY.paste)}" aria-label="${esc(SOURCE_COPY.paste)}">` +
    `<div class="cu-dialog-actions">` +
    `<button type="submit" class="cu-btn cu-btn-sm cu-btn-primary" value="use" data-src-use>${esc(SOURCE_COPY.use)}</button>` +
    `<button type="submit" class="cu-btn cu-btn-sm cu-btn-ghost" value="cancel">${esc(SOURCE_COPY.cancel)}</button>` +
    `</div></form>`
  );
}

/* The link to use: a pasted one wins over the picked row. */
export function chosenSourceUrl(pasted, picked) {
  return (pasted || "").trim() || (picked || "").trim();
}
