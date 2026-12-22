// The Updates and Issues card: a Gallery-style picture on top and one row per
// version below, each row with two fixed action cells. Pure: the markup and the
// rules behind it, nothing here touches ComfyUI or the page. The panel draws the
// <article> and wires the clicks.

import { archivedProblem, issueMessage, rowIssue, rowLabel } from "./check_results.js";
import { formatCount } from "./gallery_core.js";
import {
  COPY,
  downloadRing,
  iconButton,
  isPaid,
  percent,
  rowDownloadView,
  slotState,
  slotVersions,
  versionKey,
  waitingText,
} from "./model_actions.js";
import { isHttps } from "./text.js";

export const PICTURE_WIDTH = 450;
export const THUMB_WIDTH = 64;

export const CARD_COPY = {
  notInterested: "Not interested",
  showAgain: "Show again",
  notDownloaded: "not downloaded",
  noPreview: "No preview",
  archive: "Archive",
  archiveTitle: "Move this version to the archive drive",
  unarchive: "Unarchive",
  unarchiveTitle: "Move this version back to this drive",
  moved: "Moved",
  deleteArchivedTitle: "Send this version and its sidecars to the archive drive's recycle bin",
  deleteArchivedConfirmTitle: "Click again to send it to the archive drive's recycle bin",
  deleteAsk: COPY.deleteAgain,
  archived: "archived",
  offline: (drive) => `${drive || "The archive drive"} isn't connected`,
  notConnected: (drive) => `${drive || "archive"} offline`,
  newTag: (n) => `${n} new`,
  openPreview: (t) => `Open the preview of ${t}`,
  open: "Open in Explorer or on Civitai",
  openFor: (t) => `Open ${t} in Explorer or on Civitai`,
  listing: "Asking Civitai for the files…",
  openInExplorer: "Open in Explorer",
  chooseSource: "Choose source…",
  openOn: (host) => `Open on ${host}`,
  notOnDrive: "This version isn't on your drives",
  showsOwn: (name) => `This version isn't on your drives. Shows your ${name}`,
};

const SEP = " · ";

/* A smaller picture from Civitai's image service; any other https picture as it is. */
export function sizedImage(url, width) {
  if (!isHttps(url)) return "";
  if (!/^https:\/\/image\.civitai\.com\//i.test(url)) return url;
  return url.replace(/\/(?:original=true|width=\d+)\//, `/width=${width}/`);
}

/* The model's Civitai page, opened on one version; "" for a link that isn't https. */
export function civitaiVersionUrl(modelUrl, versionId) {
  if (!isHttps(modelUrl)) return "";
  if (!versionId) return modelUrl;
  try {
    const url = new URL(modelUrl);
    url.searchParams.set("modelVersionId", String(versionId));
    return url.href;
  } catch {
    return modelUrl;
  }
}

/* The picture's open menu for the version the card shows: Explorer for its file, Civitai
   for a model Civitai knows. A release not downloaded has no file, so Explorer shows
   ``ownPath``, the card's file of another version; greyed when there is none either. */
export function openMenuHtml({ filePath = "", ownPath = "", civitaiUrl = "" } = {}, escapeHtml) {
  const esc = escapeHtml;
  const item = (icon, text) =>
    `<i class="pi ${icon} cu-u-oicon" aria-hidden="true"></i><span class="cu-g-vname">${esc(text)}</span>`;
  const shown = filePath || ownPath;
  const why =
    shown && !filePath ? ` title="${esc(CARD_COPY.showsOwn(shown.split(/[\\/]/).pop()))}"` : "";
  const reveal = shown
    ? `<button type="button" class="cu-g-vitem" data-u-reveal data-path="${esc(shown)}"${why}>`
    : `<button type="button" class="cu-g-vitem" data-u-reveal aria-disabled="true" title="${esc(CARD_COPY.notOnDrive)}">`;
  let host = "";
  try {
    host = isHttps(civitaiUrl) ? new URL(civitaiUrl).host : "";
  } catch {
    host = "";
  }
  const link = host
    ? `<a class="cu-g-vitem" data-u-civitai href="${esc(civitaiUrl)}" target="_blank" rel="noopener noreferrer">${item("pi-external-link", CARD_COPY.openOn(host))}</a>`
    : "";
  // Which listing the file belongs to: only for a file on this drive.
  const source = filePath
    ? `<button type="button" class="cu-g-vitem" data-u-source data-path="${esc(filePath)}">${item("pi-link", CARD_COPY.chooseSource)}</button>`
    : "";
  return `${reveal}${item("pi-folder-open", CARD_COPY.openInExplorer)}</button>${link}${source}`;
}

/* A file's size from Civitai's KB, as Explorer says it (1024-based). */
export function fileSize(sizeKB) {
  const kb = Number(sizeKB) || 0;
  if (kb <= 0) return "";
  const mb = kb / 1024;
  return mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${Math.round(mb)} MB`;
}

/* Download's list of a release's files, from /release-files: precision, size and the
   name's own part; the one most like the user's file is first and says so. A file
   Civitai hasn't checked is listed but can't be picked, its tooltip saying why. */
export function fileMenuHtml(listing, escapeHtml) {
  const esc = escapeHtml;
  const like = listing?.like || "";
  return (listing?.files || [])
    .map((file) => {
      const attrs = file.checked
        ? ` title="${esc(file.name)}"`
        : ` aria-disabled="true" title="${esc(file.reason)}"`;
      return (
        `<button type="button" class="cu-g-vitem cu-u-fitem" data-u-file="${esc(file.id)}"${attrs}>` +
        `<span class="cu-u-ffp">${esc(file.fp || "–")}</span>` +
        `<span class="cu-u-fsize">${esc(fileSize(file.sizeKB))}</span>` +
        `<span class="cu-g-vname">${esc(file.short || file.name)}</span>` +
        (file.guess && like ? `<span class="cu-u-flike">${esc(`like ${like}`)}</span>` : "") +
        `</button>`
      );
    })
    .join("");
}

/* The archive drive as a short name: "Z:", the share's host, or the last folder. */
export function archiveDriveLabel(folder) {
  const text = String(folder || "").trim();
  if (!text) return "";
  const letter = /^([A-Za-z]:)/.exec(text);
  if (letter) return letter[1];
  const parts = text.split(/[\\/]+/).filter(Boolean);
  if (/^(?:\\\\|\/\/)/.test(text)) return parts[0] || "";
  return parts[parts.length - 1] || "";
}

const TYPE_LABELS = {
  checkpoint: "Checkpoint",
  lora: "LoRA",
  vae: "VAE",
  unet: "UNet",
  embedding: "Embedding",
};

export function typeLabel(modelType) {
  const text = String(modelType || "");
  return TYPE_LABELS[text.toLowerCase()] || text.charAt(0).toUpperCase() + text.slice(1);
}

/* The Buzz chip of a paid release: { kind, short, title }, or null for a free one. */
export function paidChip(version, { now = Date.now(), formatDate = (iso) => iso } = {}) {
  if (version?.paid === "permanent") {
    return {
      kind: "permanent",
      short: "Buzz · always",
      title: "Costs Buzz to download, with no free date.",
    };
  }
  if (version?.paid !== "early") return null;
  const ends = version.paidUntil ? new Date(version.paidUntil) : null;
  if (!ends || Number.isNaN(ends.getTime())) {
    return {
      kind: "early",
      short: "Buzz · early",
      title: "Early access: costs Buzz to download for now. Civitai gives no end date.",
    };
  }
  const days = Math.max(1, Math.ceil((ends.getTime() - Number(now)) / 86400000));
  return {
    kind: "early",
    short: `Buzz · ${days}d left`,
    title: `Early access: costs Buzz to download until ${formatDate(version.paidUntil)}, free after that.`,
  };
}

// --- rows ----------------------------------------------------------------------------

const fileName = (path) =>
  String(path || "")
    .split(/[\\/]/)
    .pop();
const fileStemOf = (path) => fileName(path).replace(/\.[^.]+$/, "");

function paidKind(version) {
  if (version?.paid === "permanent") return "permanent";
  return isPaid(version) ? "early" : "";
}

function releaseSlot(item, v, hidden) {
  const { reference } = slotVersions(item.localVersions);
  const kind = paidKind(v);
  return {
    kind: "release",
    dlKey: versionKey(v.versionId),
    modelId: String(item.modelId ?? ""),
    versionId: String(v.versionId ?? ""),
    path: reference?.modelPath || "",
    hidden,
    paid: Boolean(kind),
    paidKind: kind,
    paidUntil: v.paidUntil || "",
    place: "drive",
    canDelete: false,
    canMove: false,
  };
}

function fileSlot(item, v) {
  const none = { kind: "none", dlKey: "", place: "drive", canDelete: false, canMove: false };
  const base = {
    modelId: String(item.modelId ?? ""),
    versionId: String(v.versionId ?? ""),
    path: v.modelPath || "",
    hidden: false,
    paid: false,
    paidKind: "",
    paidUntil: "",
  };
  if (v.deleted) return { ...none, ...base };
  if (v.archived) {
    return {
      ...base,
      kind: "file",
      dlKey: v.moveKey || "",
      place: "archive",
      canDelete: true,
      canMove: true,
    };
  }
  // An info file alone on this drive: nothing to delete or move.
  if (v.metadataOnly) return { ...none, ...base };
  return {
    ...base,
    kind: "file",
    dlKey: v.moveKey || "",
    place: "drive",
    canDelete: true,
    // A release already in the archive (a Duplicate) would get a second copy there.
    canMove: Boolean(v.versionId) && !v.alsoArchived,
  };
}

/* What a release's row and a file's have in common. */
const rowOf = (item, v) => ({
  base: v.baseModel || "",
  date: v.versionDate || v.publishedAt || "",
  picture: {
    url: v.previewUrl || item.previewUrl || "",
    type: (v.previewUrl ? v.previewType : item.previewType) || "",
  },
  version: v,
});

function releaseRow(item, v, hidden) {
  const name = v.rowName || v.versionName || "?";
  return {
    ...rowOf(item, v),
    key: `v:${v.versionId}`,
    kind: hidden ? "hidden" : "new",
    role: hidden ? "hidden" : "new",
    label: hidden ? CARD_COPY.notInterested : "New",
    name,
    nameTitle: v.fileStem || name,
    localPath: "",
    issue: false,
    slot: releaseSlot(item, v, hidden),
  };
}

function fileRow(item, v) {
  const { role, label } = rowLabel(v);
  const name = v.rowName || v.versionName || fileStemOf(v.filePath || v.modelPath) || "?";
  return {
    ...rowOf(item, v),
    key: `f:${String(v.modelPath || "").toLowerCase()}`,
    kind: v.deleted ? "deleted" : v.archived ? "archive" : "drive",
    role,
    label,
    name,
    nameTitle: v.fileName || name,
    localPath: (v.hasLocalPreview && !v.archived && v.modelPath) || "",
    issue: Boolean(rowIssue(v)),
    slot: fileSlot(item, v),
  };
}

/* One row per version of a card, newest first as the server orders them. Issues lists
   no releases, and a release the user is not interested in comes only with showHidden. */
export function cardRows(item, { mode = "updates", showHidden = false } = {}) {
  const issues = mode === "issues";
  const saved = item.localVersions || [];
  const fresh = issues ? [] : item.newVersions || [];
  const hidden = !issues && showHidden ? item.hiddenNewVersions || [] : [];
  const lists = { saved, new: fresh, hidden };
  // A server not yet restarted sends no order; its releases are all newer than its files.
  const order = (
    item.versionOrder || [
      ...fresh.map((_, i) => ["new", i]),
      ...hidden.map((_, i) => ["hidden", i]),
      ...saved.map((_, i) => ["saved", i]),
    ]
  ).filter(([kind, index]) => lists[kind]?.[index]);
  return order.map(([kind, index]) => {
    const v = lists[kind][index];
    return kind === "saved" ? fileRow(item, v) : releaseRow(item, v, kind === "hidden");
  });
}

/* The row a card shows when nothing is remembered. */
export function defaultRowKey(rows, mode) {
  if (!rows.length) return "";
  const wanted = mode === "issues" ? rows.find((r) => r.issue) : rows.find((r) => r.kind === "new");
  return (wanted || rows[0]).key;
}

export function pickRowKey(rows, remembered, mode) {
  return rows.some((r) => r.key === remembered) ? remembered : defaultRowKey(rows, mode);
}

const rowDate = (row, { formatDate }) => (row.date && formatDate ? formatDate(row.date) : row.date);

/* What a paid release costs, "" for any other row. */
function rowPrice(row, { now, formatDate }) {
  if (row.kind !== "new" || !row.slot.paid) return "";
  return paidChip({ ...row.version, paid: row.slot.paidKind }, { now, formatDate })?.short ?? "";
}

/* Everything a row's status line could say: where the version is. It is the line's
   tooltip; the line itself shows the status, the date and rowMore. */
export function infoLine(row, ui = {}) {
  if (ui.mode === "issues" && row.issue) return issueMessage(row.version);
  // Civitai no longer having an archived version is said first; where it is, after.
  const plainArchive = row.kind === "archive" && !archivedProblem(row.version);
  const head = plainArchive ? "Archived" : row.label;
  return [head, rowDate(row, ui), ...whereItIs(row, ui)].filter(Boolean).join(SEP);
}

function whereItIs(row, ui) {
  if (row.kind === "new") return [rowPrice(row, ui) || CARD_COPY.notDownloaded];
  if (row.kind === "hidden") return [CARD_COPY.notDownloaded];
  if (row.kind !== "archive") {
    return [row.version.fileName || fileName(row.version.filePath || row.version.modelPath)];
  }
  const where = ui.drive ? `on ${ui.drive}` : "";
  const offline = ui.archiveOffline ? CARD_COPY.offline(ui.drive) : "";
  if (!archivedProblem(row.version)) return [where, offline];
  return [`${CARD_COPY.archived} ${where}`.trim(), offline, issueMessage(row.version)];
}

/* What a row's status line adds after the date: the price of a paid release, or in
   Issues the issue itself; on an archived row, that its drive is offline, or that it
   is archived when its status word is a problem. The status word already says the rest. */
function rowMore(row, ui) {
  if (ui.mode === "issues" && row.issue) return issueMessage(row.version);
  if (row.kind !== "archive") return rowPrice(row, ui);
  if (ui.archiveOffline) return CARD_COPY.notConnected(ui.drive);
  return archivedProblem(row.version) ? CARD_COPY.archived : "";
}

// --- the slot ------------------------------------------------------------------------

/* The Delete question a row shows. An archived row's goes while its drive is offline:
   its bin can't be pressed, so nothing asks to press it again. */
export function shownAsking(slot, asking, ui) {
  if (asking === "confirming" && ui?.archiveOffline && slot?.place === "archive") return "";
  return asking || "";
}

const cell = (inner = "") => `<span class="cu-u-cell">${inner}</span>`;

/* An icon button whose tooltip says more than its screen-reader name. */
const button = (icon, title, label, attrs = "") =>
  iconButton(icon, title, attrs).replace(`aria-label="${title}"`, `aria-label="${label}"`);

const glyph = (name, title, extraClass = "") =>
  `<span class="cu-dl-icon${extraClass}" title="${title}"><i class="pi ${name}" aria-hidden="true"></i></span>`;

/* The two cells of a version row's action slot: always two, so no row ever changes width. */
export function rowActionsHtml(slot, record, ui, escapeHtml) {
  const [first, second] = actionCells(slot, record, ui ?? {}, escapeHtml);
  return cell(first) + cell(second);
}

function actionCells(slot, record, ui, esc) {
  if (!slot || slot.kind === "none") return ["", ""];
  const release = slot.kind === "release";
  // A slot with nothing running.
  const resting = () =>
    release
      ? [downloadCell(slot, ui, esc), hideCell(slot, esc)]
      : [deleteCell(slot, ui, esc), moveCell(slot, ui, esc)];
  const stop = (icon, title) =>
    iconButton(icon, title, ` data-dl-action="stop" data-request-id="${esc(record.id)}"`);

  switch (slotState(record)) {
    case "waiting":
      return [
        glyph("pi-clock", esc(waitingText(record) || COPY.waiting)),
        stop("pi-times", COPY.cancel),
      ];
    case "downloading":
      return [downloadRing(percent(record)), stop("pi-stop-circle", COPY.stop)];
    case "done": {
      const warning = (record.warnings || []).join(" ");
      // A move that kept both copies leaves the file where it was: it keeps its buttons,
      // and the warning shows in place of its name.
      if (warning && slot.kind === "file") return resting();
      if (warning) return [glyph("pi-exclamation-triangle", esc(warning), " is-warn"), ""];
      const done = record.kind === "move" ? CARD_COPY.moved : COPY.downloaded;
      return [glyph("pi-check", done, " is-done"), ""];
    }
    case "error":
      return release
        ? [fetchButton(slot, ui, "pi-refresh", COPY.retry, COPY.retry), hideCell(slot, esc)]
        : [deleteCell(slot, ui, esc), retryMoveCell(slot, record, ui, esc)];
    default:
      return resting();
  }
}

/* Download or Retry. While the release's file list is on its way, it spins. */
function fetchButton(slot, ui, icon, title, label) {
  if (ui.listing?.has(slot.dlKey)) {
    return iconButton("pi-spin pi-spinner", CARD_COPY.listing, ' aria-busy="true" disabled');
  }
  return button(icon, title, label, ' data-dl-action="download"');
}

function downloadCell(slot, ui, esc) {
  if (!slot.paid) return fetchButton(slot, ui, "pi-download", COPY.downloadTitle, COPY.download);
  const chip = paidChip({ paid: slot.paidKind, paidUntil: slot.paidUntil }, ui);
  const title = esc(chip?.title || COPY.earlyAccess);
  return `<span class="cu-u-buzz" data-paid="${esc(slot.paidKind)}" role="img" title="${title}" aria-label="${title}"><i class="pi pi-bolt" aria-hidden="true"></i></span>`;
}

function hideCell(slot, esc) {
  const [icon, title, action] = slot.hidden
    ? ["pi-eye", CARD_COPY.showAgain, "show"]
    : ["pi-eye-slash", CARD_COPY.notInterested, "hide"];
  return iconButton(
    icon,
    title,
    ` data-hide-action="${action}" data-model-id="${esc(slot.modelId || "")}" data-version-id="${esc(slot.versionId || "")}"`
  );
}

const rowAction = (action, slot, esc) =>
  ` data-row-action="${action}" data-path="${esc(slot.path || "")}"`;

/* While the archive drive is offline, what needs it stays in place but can't be pressed:
   it keeps its name, and its tooltip says why it waits. */
const offlineButton = (icon, label, ui, esc) =>
  button(icon, esc(CARD_COPY.offline(ui.drive)), label, ' aria-disabled="true" data-offline');

function deleteCell(slot, ui, esc) {
  if (!ui.canTrash || !slot.canDelete) return "";
  const archived = slot.place === "archive";
  const attrs = rowAction("delete", slot, esc);
  if (ui.asking === "deleting") {
    return iconButton("pi-spin pi-spinner", COPY.deleting, `${attrs} data-deleting disabled`);
  }
  if (archived && ui.archiveOffline) return offlineButton("pi-trash", COPY.delete, ui, esc);
  if (ui.asking === "confirming") {
    const ask = archived ? CARD_COPY.deleteArchivedConfirmTitle : COPY.deleteConfirmTitle;
    return iconButton("pi-trash", esc(ask), `${attrs} data-confirm`);
  }
  const title = archived ? CARD_COPY.deleteArchivedTitle : COPY.deleteTitleFor("version");
  return button("pi-trash", esc(title), COPY.delete, attrs);
}

function moveCell(slot, ui, esc) {
  if (!ui.archiveSet || !ui.canTrash || !slot.canMove) return "";
  const [icon, title, label, action] =
    slot.place === "archive"
      ? ["pi-undo", CARD_COPY.unarchiveTitle, CARD_COPY.unarchive, "unarchive"]
      : ["pi-box", CARD_COPY.archiveTitle, CARD_COPY.archive, "archive"];
  if (ui.archiveOffline) return offlineButton(icon, label, ui, esc);
  return button(icon, title, label, rowAction(action, slot, esc));
}

function retryMoveCell(slot, record, ui, esc) {
  if (ui.archiveOffline) return offlineButton("pi-refresh", COPY.retry, ui, esc);
  const to = record.to || (slot.place === "archive" ? "drive" : "archive");
  const action = to === "drive" ? "unarchive" : "archive";
  return button("pi-refresh", COPY.retry, COPY.retry, rowAction(action, slot, esc));
}

// --- the card ------------------------------------------------------------------------

const pillText = (item, row) => {
  const type = typeLabel(item.modelType);
  return row?.base ? `${type} | ${row.base}` : type;
};

/* "LoRA | SDXL 1.0", where a narrow sidebar drops the type (.cu-g-ptype). */
export function pillHtml(text, esc) {
  const base = text.indexOf(" | ") + 3;
  return base < 3
    ? esc(text)
    : `<span class="cu-g-ptype">${esc(text.slice(0, base))}</span>${esc(text.slice(base))}`;
}

function pictureHtml(row, esc) {
  const { url, type } = row?.picture || {};
  if (!isHttps(url))
    return `<span class="cu-g-noimg" title="${CARD_COPY.noPreview}">${CARD_COPY.noPreview}</span>`;
  if (type === "video") {
    return `<video src="${esc(url)}#t=0.5" preload="metadata" muted playsinline></video>`;
  }
  return `<img src="${esc(sizedImage(url, PICTURE_WIDTH))}" alt="" loading="lazy" decoding="async">`;
}

function thumbHtml(row, esc) {
  const { url, type } = row.picture;
  if (!isHttps(url)) return `<span class="cu-u-tn"></span>`;
  if (type === "video") {
    return `<span class="cu-u-tn"><video src="${esc(url)}#t=0.5" preload="metadata" muted playsinline></video></span>`;
  }
  return `<span class="cu-u-tn"><img src="${esc(sizedImage(url, THUMB_WIDTH))}" alt="" loading="lazy" decoding="async"></span>`;
}

const STAT_KEYS = ["downloads", "comments", "tipped", "likes"];

/* Civitai's numbers of a model, or null: the server sends {} for a model it has none for. */
function cardStats(stats) {
  const isNumber = (value) => typeof value === "number" && Number.isFinite(value);
  if (!stats || typeof stats !== "object" || !STAT_KEYS.some((key) => isNumber(stats[key]))) {
    return null;
  }
  return Object.fromEntries(STAT_KEYS.map((key) => [key, isNumber(stats[key]) ? stats[key] : 0]));
}

function statsHtml(raw, esc) {
  const stats = cardStats(raw);
  if (!stats) return { numbers: "", likes: `<span class="cu-g-likes"></span>` };
  const stat = (icon, noun, value) =>
    `<span class="cu-g-stat" title="${esc(`${value} ${noun}`)}"><i class="pi pi-${icon}" aria-hidden="true"></i>${esc(formatCount(value))}</span>`;
  return {
    numbers:
      stat("download", "downloads", stats.downloads) +
      stat("comment", "comments", stats.comments) +
      stat("bolt", "Buzz tipped", stats.tipped),
    likes: `<span class="cu-g-likes" title="${esc(`${stats.likes} likes`)}"><i class="pi pi-thumbs-up" aria-hidden="true"></i>${esc(formatCount(stats.likes))}</span>`,
  };
}

function nameHtml(row, ui, esc) {
  if (row.kind !== "drive" && row.kind !== "archive") {
    return `<span class="cu-u-name" title="${esc(row.nameTitle)}">${esc(row.name)}</span>`;
  }
  const path = row.version.filePath || row.version.modelPath || "";
  const title = ui.copyTitle ? ui.copyTitle(path) : path;
  return `<span class="cu-u-name cu-copy-path" data-path="${esc(path)}" title="${esc(title)}">${esc(row.name)}</span>`;
}

function rowHtml(item, row, ui, esc) {
  const { slot } = row;
  const record = ui.records?.get(slot.dlKey);
  const view = rowDownloadView(record);
  const failure = view.failure || view.warning;
  const date = rowDate(row, ui);
  const more = rowMore(row, ui);
  const selected = row.key === ui.selectedKey ? ' aria-current="true"' : "";
  // The panel keeps each file's Delete question by path; a row needs only its own.
  const asked = (slot.kind === "file" && ui.asking?.get(slot.path)) || "";
  const asking = shownAsking(slot, asked, ui);
  return (
    `<div class="cu-u-row" role="listitem" tabindex="0" data-u-row="${esc(row.key)}"` +
    ` data-pic="${esc(row.picture.url)}" data-pic-type="${esc(row.picture.type)}"` +
    ` data-local-path="${esc(row.localPath)}" data-pill="${esc(pillText(item, row))}"` +
    ` data-version-id="${esc(row.version.versionId ?? "")}"` +
    `${selected} data-dl-state="${view.state}" data-dl-warn="${view.warning ? 1 : 0}"` +
    ` data-asking="${esc(asking)}">` +
    `<span class="cu-u-tw">${thumbHtml(row, esc)}` +
    `<span class="cu-u-dot" data-role="${esc(row.role)}" aria-hidden="true"></span></span>` +
    // The name, and under it the status in words and the date: every row says both.
    // Nothing sits above the rows, so a paid release's price and an issue go here too.
    `<span class="cu-u-main">${nameHtml(row, ui, esc)}<span class="cu-u-fail"${failure ? ` title="${esc(failure)}"` : ""}>${esc(failure)}</span>` +
    `<span class="cu-u-sub" title="${esc(infoLine(row, ui))}"><span class="cu-u-lb" data-role="${esc(row.role)}">${esc(row.label)}</span>` +
    `${date ? `<span class="cu-u-date"> · ${esc(date)}</span>` : ""}` +
    `${more ? `<span class="cu-u-more"> · ${esc(more)}</span>` : ""}</span>` +
    // Delete's question, in words: it takes the status line while it is asked.
    `<span class="cu-u-ask">${esc(CARD_COPY.deleteAsk)}</span></span>` +
    `<span class="cu-dl cu-u-acts" data-dl-key="${esc(slot.dlKey)}" data-slot="${esc(JSON.stringify(slot))}">${rowActionsHtml(slot, record, { ...ui, asking }, esc)}</span>` +
    `</div>`
  );
}

function avatarHtml(image, creator, esc) {
  return isHttps(image)
    ? `<img class="cu-g-avatar" src="${esc(image)}" alt="" loading="lazy" decoding="async">`
    : `<span class="cu-g-avatar">${esc(Array.from(creator)[0]?.toUpperCase() ?? "")}</span>`;
}

function newTagHtml(rows, esc) {
  const fresh = rows.filter((r) => r.kind === "new").length;
  if (fresh < 2) return "";
  const text = esc(CARD_COPY.newTag(fresh));
  return `<span class="cu-u-new" title="${text}">${text}</span>`;
}

/* The inner HTML of an Updates or Issues card; the panel makes the <article>. */
export function updatesCardHtml(item, rows, ui, escapeHtml) {
  const esc = escapeHtml;
  const key = pickRowKey(rows, ui.selectedKey, ui.mode);
  const selected = rows.find((r) => r.key === key);
  const shown = { ...ui, selectedKey: key };
  const title =
    item.title ||
    item.modelName ||
    fileStemOf(item.localVersions?.[0]?.filePath || item.localVersions?.[0]?.modelPath) ||
    "?";
  const creator = item.creator || item.creatorName || "";
  const { numbers, likes } = statsHtml(item.modelStats, esc);
  const pill = pillText(item, selected);
  // One icon on the picture; pressed, it offers Explorer and Civitai for the version shown.
  const modelUrl = isHttps(item.modelUrl) ? item.modelUrl : "";
  const link = `<button type="button" class="cu-g-open" data-u-open data-model-url="${esc(modelUrl)}" aria-haspopup="true" aria-expanded="false" title="${CARD_COPY.open}" aria-label="${esc(CARD_COPY.openFor(title))}">↗</button>`;
  // The picture stands upright on the left and says what the Gallery's card says;
  // the rows sit beside it, each saying its own status.
  return (
    `<div class="cu-u-face">` +
    `<button type="button" class="cu-u-pic" data-u-pic aria-label="${esc(CARD_COPY.openPreview(title))}">` +
    `<span class="cu-g-thumb">${pictureHtml(selected, esc)}</span>` +
    `<span class="cu-g-pills"><span class="cu-g-pill" data-u-pill title="${esc(pill)}">${pillHtml(pill, esc)}</span></span>` +
    newTagHtml(rows, esc) +
    `<span class="cu-g-info">` +
    `<span class="cu-g-by">${avatarHtml(item.modelStats?.creatorImage, creator, esc)}<span class="cu-g-creator" title="${esc(creator)}">${esc(creator)}</span></span>` +
    `<span class="cu-g-title" title="${esc(title)}">${esc(title)}</span>` +
    `<span class="cu-g-foot"><span class="cu-g-stats">${numbers}</span>${likes}</span>` +
    `</span></button>${link}</div>` +
    `<div class="cu-u-side">` +
    `<div class="cu-u-rows" role="list">${rows.map((row) => rowHtml(item, row, shown, esc)).join("")}</div>` +
    `</div>`
  );
}

// --- style ---------------------------------------------------------------------------

/* Appended to the panel's stylesheet. It overrides the shared .cu-item layout through
   .cu-item.cu-u-card and reuses the Gallery's .cu-g-* overlay rules for the picture. */
export const UPDATES_CARD_CSS = `
    .cu-results {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(min(380px, 100%), 1fr));
      gap: 6px;
      align-items: start;
    }

    .cu-results > .cu-group-head-wrap,
    .cu-results > .cu-mature-note,
    .cu-results > .cu-empty,
    .cu-results > .cu-loading-note {
      grid-column: 1 / -1;
    }

    /* Every card is as tall as the next, whatever it lists: the picture stands upright
       on the left, and a model with many versions scrolls its rows inside the card. */
    .cu-item.cu-u-card {
      display: grid;
      /* The picture stands 3:4 at the card's inner height: (224 - 2 * 1 - 2 * 6) * 3 / 4. */
      grid-template-columns: min(158px, 42%) minmax(0, 1fr);
      grid-template-rows: minmax(0, 1fr);
      column-gap: 10px;
      box-sizing: border-box;
      height: 224px;
      min-width: 0;
      padding: 6px;
      overflow: hidden;
    }

    .cu-u-pic {
      position: relative;
      display: block;
      box-sizing: border-box;
      width: 100%;
      height: 100%;
      margin: 0;
      padding: 0;
      border: 0;
      border-radius: 5px;
      background: var(--cu-raise);
      color: inherit;
      font: inherit;
      text-align: left;
      cursor: zoom-in;
      overflow: hidden;
    }

    /* The picture with the Gallery's overlay: pill, creator, title and numbers. */
    .cu-u-face {
      position: relative;
      min-height: 0;
      border-radius: 5px;
      overflow: hidden;
    }

    .cu-u-face .cu-g-open {
      padding: 0;
      font-family: inherit;
      cursor: pointer;
      opacity: 0.8;
    }

    .cu-u-face .cu-g-open[aria-expanded="true"] {
      opacity: 1;
      border-color: var(--cu-dust);
    }

    /* The open menu hangs from its button, inside the picture. */
    .cu-u-face > .cu-g-vmenu {
      top: 32px;
      left: auto;
      right: 6px;
      width: max-content;
      max-width: calc(100% - 12px);
      max-height: calc(100% - 38px);
    }

    .cu-u-face .cu-g-vitem {
      text-decoration: none;
    }

    .cu-u-oicon {
      flex: 0 0 auto;
      font-size: 10px;
      color: var(--cu-ash);
    }

    /* Download's file list. It hangs from the button on the page itself, over the card
       (whose rows are clipped), so it carries the panel's colours with it. */
    .cu-u-fpop {
      --cu-raise: #232329;
      --cu-seam: #2e2e36;
      --cu-seam-strong: #40404b;
      --cu-bone: #eceae4;
      --cu-ash: #a9a6b0;
      --cu-dust: #8b8894;
      --cu-moss: #93b578;
      --cu-mono: "IBM Plex Mono", "Cascadia Mono", Consolas, ui-monospace, monospace;
      --cu-body: "Segoe UI", system-ui, -apple-system, sans-serif;
      position: fixed;
      z-index: 10000;
      display: flex;
      flex-direction: column;
      box-sizing: border-box;
      max-width: min(460px, calc(100vw - 16px));
      max-height: min(320px, calc(100vh - 16px));
      padding: 4px;
      overflow: auto;
      border: 1px solid var(--cu-seam-strong);
      border-radius: 6px;
      background: #202026;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.5);
    }

    .cu-u-fitem {
      gap: 8px;
    }

    .cu-u-ffp,
    .cu-u-fsize,
    .cu-u-flike {
      flex: 0 0 auto;
      font-family: var(--cu-mono);
      font-size: 10px;
      white-space: nowrap;
    }

    .cu-u-ffp {
      width: 32px;
      color: var(--cu-bone);
    }

    .cu-u-fsize {
      width: 52px;
      text-align: right;
      color: var(--cu-dust);
    }

    .cu-u-flike {
      color: var(--cu-moss);
    }

    .cu-u-face .cu-g-vitem[aria-disabled="true"],
    .cu-u-fpop .cu-g-vitem[aria-disabled="true"] {
      opacity: 0.45;
      cursor: not-allowed;
    }

    .cu-u-face .cu-g-vitem[aria-disabled="true"]:hover,
    .cu-u-fpop .cu-g-vitem[aria-disabled="true"]:hover {
      background: none;
    }

    .cu-u-side {
      display: flex;
      flex-direction: column;
      min-width: 0;
      min-height: 0;
    }

    .cu-u-pic video {
      position: absolute;
      inset: 0;
      display: block;
      width: 100%;
      height: 100%;
      object-fit: cover;
    }

    /* The count of new releases, where the Gallery puts its version chip. */
    .cu-u-new {
      position: absolute;
      top: 34px;
      right: 6px;
      box-sizing: border-box;
      height: 22px;
      padding: 0 8px;
      border-radius: 11px;
      background: rgba(19, 19, 22, 0.72);
      color: var(--cu-red-soft);
      font-family: var(--cu-mono);
      font-size: 10px;
      line-height: 22px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .cu-u-rows {
      flex: 1 1 auto;
      min-height: 0;
      overflow-x: hidden;
      overflow-y: auto;
      scrollbar-width: thin;
    }

    /* Two lines a row: the name, and under it the status in words and the date. */
    .cu-u-row {
      display: grid;
      grid-template-columns: 18px minmax(0, 1fr) 52px;
      align-items: center;
      column-gap: 6px;
      box-sizing: border-box;
      height: 34px;
      padding: 0 3px;
      border-radius: 3px;
      cursor: pointer;
    }

    .cu-u-tw {
      position: relative;
      width: 16px;
      height: 21px;
    }

    .cu-u-tw .cu-u-dot {
      position: absolute;
      right: -3px;
      bottom: -3px;
      box-shadow: 0 0 0 1.5px var(--cu-slate);
    }

    .cu-u-sub {
      display: block;
      height: 13px;
      overflow: hidden;
      white-space: nowrap;
      text-overflow: ellipsis;
      font-family: var(--cu-mono);
      font-size: 10px;
      line-height: 13px;
      color: var(--cu-dust);
    }

    .cu-u-lb {
      letter-spacing: 0.06em;
      text-transform: uppercase;
      color: var(--cu-ash);
    }

    .cu-u-lb[data-role="new"] {
      color: var(--cu-red);
    }

    .cu-u-lb[data-role="saved"],
    .cu-u-lb[data-role="downloaded"] {
      color: #b7b4bd;
    }

    .cu-u-lb[data-role="archived"],
    .cu-u-lb[data-role="hidden"],
    .cu-u-lb[data-role="deleted"] {
      color: var(--cu-dust);
    }

    .cu-u-lb[data-role="duplicate"],
    .cu-u-lb[data-role="error"],
    .cu-u-lb[data-role="infoonly"] {
      color: var(--cu-amber);
    }

    .cu-u-date,
    .cu-u-more {
      color: var(--cu-dust);
    }

    /* Delete's question takes the status line while it is asked. */
    .cu-u-ask {
      display: none;
      height: 13px;
      overflow: hidden;
      white-space: nowrap;
      text-overflow: ellipsis;
      font-family: var(--cu-mono);
      font-size: 10px;
      line-height: 13px;
      color: var(--cu-red);
    }

    .cu-u-row[data-asking="confirming"] .cu-u-sub {
      display: none;
    }

    .cu-u-row[data-asking="confirming"] .cu-u-ask {
      display: block;
    }

    /* A button that needs the archive drive while it is offline. */
    .cu-u-acts .cu-icon-btn[data-offline] {
      opacity: 0.35;
      cursor: not-allowed;
    }

    .cu-u-row:hover,
    .cu-u-row:focus-visible,
    .cu-u-row[aria-current="true"] {
      background: var(--cu-raise);
    }

    .cu-u-tn {
      display: block;
      width: 16px;
      height: 21px;
      overflow: hidden;
      border-radius: 3px;
      background: var(--cu-raise);
      border: 1px solid var(--cu-seam);
      box-sizing: border-box;
    }

    .cu-u-tn img,
    .cu-u-tn video {
      display: block;
      width: 100%;
      height: 100%;
      object-fit: cover;
    }

    .cu-u-dot {
      width: 7px;
      height: 7px;
      box-sizing: border-box;
      border-radius: 50%;
      background: var(--cu-slate);
      border: 1.5px solid var(--cu-dust);
    }

    .cu-u-dot[data-role="saved"] {
      border-color: #b7b4bd;
    }

    .cu-u-dot[data-role="downloaded"] {
      background: var(--cu-moss);
      border-color: var(--cu-moss);
    }

    .cu-u-dot[data-role="archived"],
    .cu-u-dot[data-role="nomatch"] {
      border-style: dashed;
      border-color: var(--cu-ash);
    }

    .cu-u-dot[data-role="duplicate"],
    .cu-u-dot[data-role="error"] {
      background: var(--cu-amber);
      border-color: var(--cu-amber);
    }

    .cu-u-dot[data-role="infoonly"] {
      border-style: dashed;
      border-color: var(--cu-amber);
    }

    .cu-u-dot[data-role="new"] {
      background: var(--cu-red);
      border-color: var(--cu-red);
      box-shadow: 0 0 6px rgba(255, 75, 62, 0.55);
    }

    .cu-u-dot[data-role="hidden"] {
      background: var(--cu-seam-strong);
      border-color: var(--cu-seam-strong);
    }

    .cu-u-dot[data-role="deleted"] {
      border-style: dashed;
      border-color: var(--cu-dust);
    }

    .cu-u-main {
      position: relative;
      min-width: 0;
      height: 30px;
    }

    .cu-u-name,
    .cu-u-fail {
      display: block;
      min-width: 0;
      height: 17px;
      overflow: hidden;
      white-space: nowrap;
      text-overflow: ellipsis;
      font-size: 11px;
      line-height: 17px;
      color: var(--cu-bone);
    }

    /* A failure or a warning takes the name's line; the status line stays. */
    .cu-u-fail {
      position: absolute;
      top: 0;
      left: 0;
      right: 0;
      display: none;
      color: var(--cu-red-soft);
    }

    .cu-u-row[data-dl-state="error"] .cu-u-name,
    .cu-u-row[data-dl-warn="1"] .cu-u-name {
      visibility: hidden;
    }

    .cu-u-row[data-dl-state="error"] .cu-u-fail,
    .cu-u-row[data-dl-warn="1"] .cu-u-fail {
      display: block;
    }

    .cu-u-row[data-dl-warn="1"] .cu-u-fail {
      color: var(--cu-amber);
    }

    .cu-u-acts {
      display: flex;
      justify-content: flex-end;
      width: 52px;
    }

    .cu-u-cell {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      flex: 0 0 24px;
      width: 24px;
      height: 22px;
    }

    .cu-u-buzz {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      box-sizing: border-box;
      width: 24px;
      height: 22px;
      border: 1px dashed rgba(210, 162, 76, 0.5);
      border-radius: 4px;
      background: rgba(210, 162, 76, 0.07);
      color: var(--cu-amber);
      font-size: 11px;
    }

    .cu-u-buzz[data-paid="permanent"] {
      border-style: solid;
      background: rgba(210, 162, 76, 0.16);
    }

    .cu-item[data-mature="blur"] .cu-u-pic img,
    .cu-item[data-mature="blur"] .cu-u-pic video,
    .cu-item[data-mature="blur"] .cu-u-tn img,
    .cu-item[data-mature="blur"] .cu-u-tn video {
      filter: blur(10px) saturate(0.6);
      transform: scale(1.06);
    }

    /* A narrow sidebar keeps the names and the buttons: no thumbnail per row, no date. */
    @container cu-root (max-width: 380px) {
      .cu-item.cu-u-card {
        grid-template-columns: 38% minmax(0, 1fr);
        column-gap: 6px;
      }

      .cu-u-row {
        grid-template-columns: 8px minmax(0, 1fr) 52px;
      }

      .cu-u-tw {
        width: 7px;
        height: 7px;
      }

      .cu-u-tw .cu-u-dot {
        right: 0;
        bottom: 0;
      }

      .cu-u-tn,
      .cu-u-date {
        display: none;
      }
    }
`;
