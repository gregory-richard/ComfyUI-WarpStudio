/* The Rename view of the Civitai Updater panel: its markup, its clicks and its requests.
   What the rows mean is rename_core.js's.

   ComfyUI loads every .js file in this folder as an extension module, so this
   one does nothing on import except carry the old browser-storage keys over;
   otherwise it only exports functions. civitai_updater.js
   imports it, passes its request helpers in and calls renderRenameView. */

import {
  baseCodeEntries, canEditName, canRemoveDuplicates, canSelect, cardIdOf, cardInfo, count, deleteKeys, duplicateKeys,
  editPayload, fileHints, fileName, filterRows, folderMoveText, folderMoves, foundLink, groupCards, hasClash, isFound,
  isRemoving, keepUnticked, modelCards, nameDiff, perFileUnticked, plural, removalMarks, replaceRows,
  restoreSelection, rowFacets, selectedKeys, selectionState, setRows, shownRows, tagChoiceText, tagPayload,
} from "./rename_core.js";
import { carryOverStorage } from "./storage_migration.js";
import { isHttps } from "./text.js";
import { typeLabel } from "./updates_card.js";

/* Before any key below is read: keep the choices made under Civitai Updater. */
try {
  carryOverStorage(window.localStorage);
} catch {
  /* reading window.localStorage throws when storage is blocked */
}

const ROUTE = "/warp-studio/updater";
const DRY_RUN_JOB = "rename-dry-run";
const APPLY_JOB = "rename-apply";
const DOWNLOAD_JOB = "naming-model-download";
export const RENAME_JOB_TYPES = [DRY_RUN_JOB, APPLY_JOB, DOWNLOAD_JOB];
const NO_SEND2TRASH = "Removing extra copies needs the send2trash package. Install it into ComfyUI's Python (pip install send2trash) and restart ComfyUI.";
const PAGE = 150;
const LAST_JOB_KEY = "warp-studio.rename.dryRunJob";
const SELECTION_KEY = "warp-studio.rename.selection";
/* Files the user unticked: they keep their names in later dry runs too, until ticked again. */
const UNTICKED_KEY = "warp-studio.rename.unticked";
const SECTION_TITLES = { look: "Needs a look", change: "Changes", unchanged: "Unchanged", kept: "Kept, not renamed" };

/* The naming models that aren't a text encoder of ComfyUI's (local_ai.py). */
const LOCAL_AI_CHOICES = [
  { value: "@server", text: "Local AI server (LM Studio, Ollama, …)" },
  { value: "@llama.cpp", text: "llama.cpp, started by Warp Studio" },
];

/* The Naming model setting's list: none, the local AIs, then the text encoders found.
   The current choice is always in it, or the setting would show as empty. */
export function namingModelChoices(names, weak, value) {
  const files = names.filter((name) => !name.startsWith("@"));
  const current = String(value || "");
  const isLocal = LOCAL_AI_CHOICES.some((choice) => choice.value === current);
  if (current && !isLocal && !files.includes(current)) files.push(current);
  files.sort((a, b) => weak.includes(a) - weak.includes(b)); // the weak ones last, else as they came
  return [
    { value: "", text: "None" },
    ...LOCAL_AI_CHOICES,
    ...files.map((name) => ({ value: name, text: weak.includes(name) ? `${name} (weak for names)` : name })),
  ];
}

export function createRenameStore() {
  return {
    status: null,
    statusError: "",
    jobId: null,
    rows: [],
    byKey: new Map(),
    visibleKeys: null,
    runStatus: "",
    runActive: false,
    runLine: "",
    applied: false,
    finishedAt: null,
    forgottenJobId: null,
    persistWarning: "",
    loadedJobId: null,
    selected: new Map(),
    removeDup: new Set(),
    deleteKeys: new Set(),
    open: { look: true, change: true, unchanged: false, kept: false },
    baseOpen: false,
    baseCodesEmptyBeforeRun: null,
    limits: {},
    drafts: new Map(),
    baseDrafts: new Map(),
    editing: null,
    confirming: false,
    busy: false,
    message: null,
    result: null,
    recoverResult: null,
    openHints: new Set(),
    pinnedSections: new Map(),
    restoredLastJob: false,
  };
}

/* ---------------------------------------------------------------- storage */

/* Per-browser convenience only: with storage blocked, nothing is remembered. */
function readStored(key) {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function readStoredJson(key) {
  try {
    return JSON.parse(readStored(key));
  } catch {
    return null;
  }
}

/* A null value removes the key. */
function writeStored(key, value) {
  try {
    if (value === null) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, value);
  } catch {
    // not remembered; the view works the same
  }
}

function readUnticked() {
  const keys = readStoredJson(UNTICKED_KEY);
  return new Set(Array.isArray(keys) ? keys : []);
}

function writeUnticked(unticked) {
  writeStored(UNTICKED_KEY, unticked.size ? JSON.stringify([...unticked]) : null);
}

/* Remember checkboxes: unticked files stay unticked in later dry runs. */
function rememberTicks(rows, on) {
  writeUnticked(keepUnticked(readUnticked(), rows, on));
}

/* Checkbox and remove-copy choices of one dry run, so a reload or a ComfyUI restart keeps them. */
function readSelection(jobId) {
  const saved = readStoredJson(SELECTION_KEY);
  return saved?.jobId === jobId ? saved : null;
}

/* A null state (the defaults) removes the stored choices. */
function writeSelection(jobId, state) {
  writeStored(SELECTION_KEY, state && JSON.stringify({ jobId, ...state }));
}

/* ---------------------------------------------------------------- markup */

/* The builders below take `ui` last: { store, deps, esc, job (the panel's running job, or null),
   blocked (a request or a job is running), locked (blocked, or nothing left to choose) }. */

const svg = (paths) =>
  `<svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;
const ICONS = {
  edit: svg('<path d="M11 2.5l2.5 2.5L6 12.5l-3.2.7.7-3.2z"/><path d="M9.5 4l2.5 2.5"/>'),
  refresh: svg('<path d="M13.2 8a5.2 5.2 0 1 1-1.6-3.8"/><path d="M13.2 2.6v2.9h-2.9"/>'),
  trash: svg('<path d="M2.6 4.4h10.8"/><path d="M6.2 4.4V2.8h3.6v1.6"/><path d="M4.1 4.4l.7 9h6.4l.7-9"/><path d="M6.7 6.9v4.2M9.3 6.9v4.2"/>'),
};

const disabledIf = (condition) => (condition ? " disabled" : "");

function formatTime(iso) {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? String(iso) : date.toLocaleString();
}

const skippedItems = (skipped, esc) => skipped
  .map((item) => `<li><span class="cu-rn-mono">${esc(fileName(item.path || item.entry))}</span>: ${esc(item.reason || "skipped")}</li>`)
  .join("");

const warningsHtml = (warnings, esc) => (warnings.length
  ? `<div class="cu-label">Warnings</div><ul class="cu-rn-list">${warnings.map((text) => `<li>${esc(text)}</li>`).join("")}</ul>`
  : "");

/* What an interrupted Apply's Finish or Undo did (store.recoverResult). */
export function recoverMarkup(result, esc) {
  if (!result) return "";
  const { action, done, skipped, warnings } = result;
  const head = `${action === "undo" ? "Undid" : "Finished"} ${plural(done.length, "entry", "entries")}${skipped.length ? `, ${count(skipped.length)} skipped` : ""}.`;
  return `<div class="cu-rn-result">
      <div class="cu-rn-result-head">${esc(head)}</div>
      ${skipped.length ? `<ul class="cu-rn-list">${skippedItems(skipped, esc)}</ul>` : ""}
      ${warningsHtml(warnings, esc)}
      <button class="cu-text-btn" data-rn-action="dismiss-recover">Dismiss</button>
    </div>`;
}

/* What the last Apply did. An Apply stopped before it began has an empty summary. */
function resultHtml({ store, esc }) {
  if (!store.result) return "";
  const { error, summary: { renamed = 0, removed = 0, skipped = [], warnings = [] } } = store.result;
  const head = [
    `Renamed ${plural(renamed, "file")}`,
    removed && `removed ${plural(removed, "extra copy", "extra copies")}`,
    skipped.length && `skipped ${count(skipped.length)}`,
  ].filter(Boolean).join(" \u00b7 ");
  return `<div class="cu-rn-result">
      <div class="cu-rn-result-head">${esc(head)}</div>
      ${error ? `<div class="cu-rn-flag" data-level="block">${esc(error)}</div>` : ""}
      ${skipped.length ? `<div class="cu-label">Skipped</div><ul class="cu-rn-list">${skippedItems(skipped, esc)}</ul>` : ""}
      ${warningsHtml(warnings, esc)}
      <button class="cu-text-btn" data-rn-action="dismiss-result">Dismiss</button>
    </div>`;
}

function interruptedHtml({ store, blocked }) {
  return `<div class="cu-rn-banner" data-level="warn">
        <div class="cu-rn-banner-text">A rename was interrupted: ${plural(store.status.journal.steps, "step")} left.</div>
        <div class="cu-rn-actions">
          <button class="cu-btn cu-btn-sm" data-rn-action="recover-finish"${disabledIf(blocked)}>Finish</button>
          <button class="cu-btn cu-btn-sm cu-btn-ghost" data-rn-action="recover-undo"${disabledIf(blocked)}>Undo</button>
        </div>
      </div>`;
}

/* Why the renamer can't run, and the ways to a naming model when that is what it lacks. */
function unavailableHtml({ store, esc, blocked }) {
  const { reason, namingModels } = store.status;
  const encoders = namingModels.length
    ? `<div class="cu-rn-hint">Or choose one of your ${plural(namingModels.length, "text encoder")} in Settings \u203a Warp Studio \u203a Civitai Rename.</div>`
    : "";
  const download = /Generate Text/i.test(reason) ? "" : `<div class="cu-rn-actions">
          <button class="cu-btn cu-btn-sm" data-rn-action="download"${disabledIf(blocked)}>Download naming model (9.75 GB)</button>
        </div>
        ${encoders}`;
  return `<div class="cu-rn-banner" data-level="info">
        <div class="cu-rn-banner-text">${esc(reason)}</div>
        ${download}
      </div>`;
}

function messageHtml({ store, esc }) {
  const { persistWarning, message } = store;
  const warning = persistWarning
    ? `<div class="cu-rn-banner" data-level="warn"><div class="cu-rn-banner-text">${esc(persistWarning)}</div></div>`
    : "";
  if (!message) return warning;
  return `${warning}<div class="cu-rn-message" data-level="${message.level}">${esc(message.text)}
      <button class="cu-text-btn" data-rn-action="dismiss" title="Dismiss">\u00d7</button></div>`;
}

/* The dry run in one line: when, how many files, and what waits. */
function dryRunSummary(sections, { store, esc }) {
  const rows = shownRows(store);
  const counted = (status) => rows.filter((row) => row.status === status).length;
  const extras = counted("duplicate");
  const look = sections.look.length;
  const parts = [
    store.finishedAt ? `Dry run ${esc(formatTime(store.finishedAt))}` : "Dry run",
    plural(rows.length, "file"),
    `${count(counted("change"))} to rename`,
  ];
  if (extras) parts.push(plural(extras, "extra copy", "extra copies"));
  if (store.applied) parts.push("<b>applied</b>");
  else if (look) parts.push(`<b>${count(look)} need${look === 1 ? "s" : ""} a look</b>`);
  return parts.join(" \u00b7 ");
}

/* Apply, saying what it will do. */
function applyButtonHtml({ store, locked }) {
  const renames = selectedKeys(store).length;
  const removals = duplicateKeys(store).length + deleteKeys(store).length;
  let label = `Rename ${count(renames)}`;
  if (removals) label = renames ? `${label} \u00b7 remove ${count(removals)}` : `Remove ${count(removals)}`;
  return `<button class="cu-btn cu-btn-sm cu-btn-primary" data-rn-action="confirm"${disabledIf(!(renames + removals) || locked || store.confirming)}>${label}</button>`;
}

/* The top of the view, laid out like Updates: one summary line, then the
   controls (a new dry run, and Apply). */
function headHtml(sections, ui) {
  const { store, esc, job, blocked } = ui;
  const hasRows = store.rows.length > 0;
  const run = `<button class="cu-btn cu-btn-sm${hasRows ? "" : " cu-btn-primary"}" data-rn-action="dry-run"${disabledIf(!store.status.available || blocked)}>${hasRows || store.applied ? "Run a new dry run" : "Start dry run"}</button>`;
  let summary;
  let apply = "";
  if (store.runActive || RENAME_JOB_TYPES.includes(job?.type)) summary = esc(store.runLine || "Dry run\u2026");
  else if (job) summary = "Another job is running.";
  else if (!hasRows) summary = "No dry run yet. A dry run proposes new names; nothing changes on disk until you apply.";
  else {
    summary = dryRunSummary(sections, ui);
    if (!store.applied) apply = applyButtonHtml(ui);
  }
  return `<div class="cu-rn-head" data-rn-head>
      <div class="cu-summary cu-rn-summary" data-rn-run>${summary}</div>
      <div class="cu-rn-controls">${run}${apply}</div>
    </div>`;
}

/* One line per planned folder move, above the cards, counting what Apply moves. */
function foldersHtml(rows, { store, esc }) {
  if (store.applied) return "";
  const moves = folderMoves(rows, new Set(selectedKeys(store)));
  if (!moves.length) return "";
  const lines = moves
    .map((move) => `<div class="cu-rn-folder-move" title="${esc(`${move.from} \u2192 ${move.to}`)}">${esc(folderMoveText(move))}</div>`)
    .join("");
  return `<div class="cu-rn-folders" data-rn-folders>${lines}</div>`;
}

function confirmHtml({ store, locked }) {
  const renames = selectedKeys(store).length;
  const removals = duplicateKeys(store).length;
  const deletes = deleteKeys(store).length;
  const parts = [];
  if (renames) parts.push(`rename ${plural(renames, "file")} (with their sidecars and previews)`);
  if (removals) parts.push(`move ${plural(removals, "extra copy", "extra copies")} to the Recycle Bin`);
  if (deletes) parts.push(`delete ${plural(deletes, "file")} (to the Recycle Bin; very large files may be deleted outright)`);
  return `<div class="cu-rn-banner" data-level="warn">
      <div class="cu-rn-banner-text">This will ${parts.join(" and ")}. Models loaded right now are skipped.</div>
      <div class="cu-rn-actions">
        <button class="cu-btn cu-btn-sm cu-btn-primary" data-rn-action="apply"${disabledIf(locked)}>Apply</button>
        <button class="cu-btn cu-btn-sm cu-btn-ghost" data-rn-action="cancel-confirm"${disabledIf(store.busy)}>Cancel</button>
      </div>
    </div>`;
}

/* The sections with their cards, or why there are none. */
function listHtml(visible, sections, ui) {
  const { store, esc } = ui;
  if (!store.rows.length) {
    const foundNone = store.jobId && !store.runActive && store.loadedJobId === store.jobId && store.runStatus === "completed";
    return foundNone ? `<div class="cu-empty">This dry run found nothing to rename.</div>` : "";
  }
  const stuckCopies = !canRemoveDuplicates(store) && visible.some((row) => row.status === "duplicate");
  return [
    store.confirming ? confirmHtml(ui) : "",
    stuckCopies ? `<div class="cu-rn-hint">${esc(NO_SEND2TRASH)}</div>` : "",
    ...Object.entries(sections).map(([id, cards]) => sectionHtml(id, cards, ui)),
    visible.length ? "" : `<div class="cu-empty">No files match the Types and Bases filters.</div>`,
  ].join("");
}

/* Select all or none, for the sections whose files can be ticked. */
function toggleHtml(id, cards, { store, locked }) {
  if (id !== "change" && id !== "look") return "";
  const selectable = cards.flatMap((card) => card.rows).filter(canSelect);
  if (!selectable.length) return "";
  const allOn = selectable.every((row) => store.selected.get(row.key));
  return `<button class="cu-text-btn" data-rn-action="select-all" data-rn-section="${id}" data-rn-on="${allOn ? "0" : "1"}"${disabledIf(locked)}>${allOn ? "Select none" : "Select all"}</button>`;
}

function sectionHtml(id, cards, ui) {
  if (!cards.length) return "";
  const open = ui.store.open[id];
  const limit = ui.store.limits[id] || PAGE;
  const left = cards.length - limit;
  const body = open
    ? `<div class="cu-rn-cards">${cards.slice(0, limit).map((card) => cardHtml(card, ui)).join("")}</div>
        ${left > 0 ? `<button class="cu-text-btn cu-rn-more" data-rn-action="more" data-rn-section="${id}">Show ${count(Math.min(PAGE, left))} more of ${count(left)}</button>` : ""}`
    : "";
  return `<section class="cu-rn-section" data-rn-id="${id}">
      <div class="cu-group-head-wrap cu-rn-section-head">
        <button class="cu-group-head" data-rn-action="toggle-section" data-rn-section="${id}" data-collapsed="${!open}" aria-expanded="${open}">
          <span class="cu-group-caret" aria-hidden="true">\u25be</span>
          <span class="cu-group-name">${SECTION_TITLES[id]}</span>
          <span class="cu-group-count">${plural(cards.length, "model")}</span>
        </button>
        ${open ? `<span class="cu-rn-section-tools" data-rn-toggle="${id}">${toggleHtml(id, cards, ui)}</span>` : ""}
      </div>
      ${body}
    </section>`;
}

function previewHtml(url, type, esc) {
  if (!url) return `<div class="cu-thumb-empty">No preview</div>`;
  return type === "video"
    ? `<video src="${esc(url)}#t=0.5" preload="metadata" muted playsinline></video>`
    : `<img src="${esc(url)}" alt="" loading="lazy" decoding="async">`;
}

/* One model, like a card in Updates: thumbnail, title, uploader, type, and one line per file. */
function cardHtml(card, ui) {
  const { deps, esc } = ui;
  const info = cardInfo(card);
  const mature = info.nsfw ? deps.matureMode() : "show";
  const url = mature !== "hide" && isHttps(info.previewUrl) ? info.previewUrl : "";
  const type = info.modelType
    ? `<span class="cu-type-pill" data-type="${esc(info.modelType)}">${esc(typeLabel(info.modelType))}</span>`
    : "<span></span>";
  return `<article class="cu-item cu-rn-card" data-rn-card="${esc(card.id)}"${mature === "blur" ? ' data-mature="blur"' : ""}>
      <div class="cu-thumb"${url ? ` data-rn-action="preview"` : ""}>${previewHtml(url, info.previewType, esc)}</div>
      <div class="cu-item-body">
        <div class="cu-item-header">
          <div class="cu-ver-row cu-ver-row-model">
            <span class="cu-ver-label cu-ver-label-model">${type}</span>
            <span class="cu-ver-date"></span>
            <span class="cu-ver-base"></span>
            <div class="cu-ver-main">
              <h4 title="${esc(info.folder)}">${esc(info.title)}</h4>
              ${info.creator ? `<span class="cu-creator">by ${esc(info.creator)}</span>` : ""}
            </div>
          </div>
        </div>
        <div class="cu-versions">${card.rows.map((row) => fileHtml(row, card, ui)).join("")}</div>
      </div>
    </article>`;
}

/* One file of a card: a .cu-ver-row line (checkbox, label, base code, names,
   buttons), then one muted line per flag or reason, then the edit form. */
function fileHtml(row, card, ui) {
  const { store, esc } = ui;
  const removing = isRemoving(store, row);
  const editing = store.editing === row.key;
  const hints = fileHints(row, card, store);
  const quiet = row.status === "unchanged" || row.status === "kept";
  // A line that needs a look shows its buttons; the others show them on hover.
  const attention = hints.length > 0 || removing || editing;
  const base = row.parts?.base || "—";
  return `<div class="cu-rn-file${quiet ? " is-quiet" : ""}" data-rn-key="${esc(row.key)}" data-status="${esc(row.status)}"${removing ? " data-removing" : ""}${attention ? " data-attention" : ""}>
      <div class="cu-ver-row cu-rn-line">
        <label class="cu-rn-check">${checkHtml(row, removing, ui)}</label>
        ${labelHtml(row, esc)}
        <span class="cu-ver-base" title="${esc(base)}">${esc(base)}</span>
        <span class="cu-ver-main"><span class="cu-rn-names">${namesHtml(row, ui)}</span>${hintButtonHtml(row, hints, ui)}${lineActionsHtml(row, removing, ui)}</span>
      </div>
      ${store.openHints.has(row.key) ? `<div class="cu-rn-hints">${hints.map((hint) => hintHtml(hint, row, ui)).join("")}</div>` : ""}
      ${editing ? editHtml(row, ui) : ""}
    </div>`;
}

/* The checkbox: Apply renames the file. A file kept with the old "keep current name" is let go by it. */
function checkHtml(row, removing, { store, locked }) {
  if (!removing && row.status === "kept" && row.reason === "kept-by-you") {
    return `<input type="checkbox" data-rn-unkeep${disabledIf(locked)} title="Rename this file">`;
  }
  if (removing || row.status !== "change") return `<span class="cu-rn-nocheck"></span>`;
  const selectable = canSelect(row);
  const on = selectable && store.selected.get(row.key);
  const title = selectable ? "Rename this file on Apply; unticked files keep their names, also in later dry runs" : "Fix the problems below first";
  return `<input type="checkbox" data-rn-select${on ? " checked" : ""}${disabledIf(!selectable || locked)} title="${title}">`;
}

function roleOf(row) {
  if (row.status === "duplicate") return ["duplicate", "Duplicate"];
  if (row.status === "error") return ["error", "Error"];
  // Named from info found outside Civitai: labelled like such a file in Updates.
  if (isFound(row)) return ["nomatch", "Found"];
  return row.metadataOnly ? ["metadata", "Metadata"] : ["saved", "Saved"];
}

/* The file's label; a found file whose hint no longer links to the source links from it instead. */
function labelHtml(row, esc) {
  const [role, label] = roleOf(row);
  const url = role === "nomatch" ? foundLink(row) : "";
  if (!url) return `<span class="cu-ver-label" data-role="${role}">${label}</span>`;
  return `<a class="cu-ver-label cu-rn-found-link" data-role="${role}" href="${esc(url)}" target="_blank" rel="noreferrer noopener" title="${esc(`Open where its info was found: ${url}`)}">${label}</a>`;
}

/* The name on disk, and under it the new one with what changed in it marked. */
function namesHtml(row, { deps, esc }) {
  const old = `<span class="cu-ver-link cu-copy-path cu-rn-old" data-rn-action="copy-path" title="${esc(deps.copyPathTitle(row.modelPath))}">${esc(row.oldStem)}</span>`;
  if (row.status !== "change") return old;
  const mark = (text) => `<mark class="cu-rn-diff">${esc(text)}</mark>`;
  // A file filed under another base's folder moves to its base's: "→ pony/name".
  const folder = row.newFolder ? mark(`${fileName(row.newFolder)}/`) : "";
  const title = row.newFolder ? `${row.newFolder}\n${row.newStem}` : row.newStem;
  const name = nameDiff(row.oldStem, row.newStem).map((piece) => (piece.changed ? mark(piece.text) : esc(piece.text))).join("");
  return `${old}<span class="cu-rn-new${hasClash(row) ? " is-conflict" : ""}" title="${esc(title)}"><span class="cu-rn-arrow">→</span>${folder}${name}</span>`;
}

/* The hints wait behind a (!) on the line, coloured by the most serious one; its tooltip says the first. */
function hintButtonHtml(row, hints, { store, esc }) {
  if (!hints.length) return "";
  const has = (level) => hints.some((hint) => hint.level === level);
  const level = hasClash(row) || has("block") ? "block" : has("warn") ? "warn" : "info";
  const first = hints[0].text.replace(/\s+/g, " ").trim();
  const more = hints.length - 1;
  return `<button class="cu-rn-hint-btn" data-rn-action="toggle-hints" data-level="${level}" aria-expanded="${store.openHints.has(row.key)}" title="${esc(more ? `${first} (+${more} more)` : first)}">!${more ? `<span>${hints.length}</span>` : ""}</button>`;
}

/* The buttons a hint offers, by the action flagInfo names. */
const HINT_ACTIONS = {
  "use-maker": (row, { esc, locked }) => {
    const maker = row.parts?.creator;
    if (!maker) return "";
    const button = (action, name) => ` <button class="cu-inline-btn" data-rn-action="${action}"${disabledIf(locked)}>Use ${esc(name)}</button>`;
    const other = row.uploader && row.uploader.toLowerCase() !== maker.toLowerCase();
    return button("use-maker", maker) + (other ? button("use-uploader", row.uploader) : "");
  },
  "base-link": (row, { esc }) => ` <button class="cu-text-btn" data-rn-action="base-link" data-rn-base="${esc(row.baseModel)}">Base codes</button>`,
  "pick-tag": (row, { esc, locked }) => {
    const tags = (row.baseTags || []).map((tag) => ` <button class="cu-inline-btn" data-rn-action="pick-tag" data-rn-tag="${esc(tag)}"${disabledIf(locked)} title="${esc(`End its name in (${tag}) and file it with that tag's files`)}">${esc(tag)}</button>`);
    return `${tags.join("")} <button class="cu-inline-btn" data-rn-action="keep-tag"${disabledIf(locked)} title="Keep its name and its place, and stop asking">Keep as it is</button>`;
  },
  "found-link": (row, { esc }) => (isHttps(row.foundUrl)
    ? ` <a class="cu-text-btn" href="${esc(row.foundUrl)}" target="_blank" rel="noreferrer noopener" title="${esc(row.foundUrl)}">Open</a>`
    : ""),
};

function hintHtml({ text, level, action }, row, ui) {
  const buttons = action ? HINT_ACTIONS[action](row, ui) : "";
  return `<div class="cu-issue-msg"${level ? ` data-level="${level}"` : ""}>${ui.esc(text)}${buttons}</div>`;
}

/* A line's small icon buttons: edit, ask again and delete. */
function lineActionsHtml(row, removing, { store, locked }) {
  const button = (action, icon, title, attrs = "") =>
    `<button class="cu-rn-icon-btn${icon === "trash" ? " cu-rn-trash" : ""}" data-rn-action="${action}"${attrs}${disabledIf(locked)} title="${title}" aria-label="${title}">${ICONS[icon]}</button>`;
  const actions = [];
  if (!removing && canEditName(row)) {
    actions.push(button("edit", "edit", "Edit the new name"));
    if (!(row.flags || []).includes("ask-again")) {
      actions.push(button("ask-again", "refresh", "Ask again (the naming model names this model afresh on the next dry run)"));
    }
  }
  // One delete toggle for every file, on (red) for a duplicate from the start.
  if (canRemoveDuplicates(store)) {
    const title = removing
      ? "Goes to the Recycle Bin on Apply, with its info file and preview. Click to keep it."
      : "Delete: move this file, its info file and preview to the Recycle Bin on Apply";
    actions.push(button("toggle-delete", "trash", title, ` aria-pressed="${removing}"`));
  }
  if (!removing && tagChoiceText(row)) {
    actions.push(button("forget-tag", "refresh", "Ask again (forget your choice: the file waits for you to decide)"));
  }
  return actions.length ? `<span class="cu-rn-line-actions">${actions.join("")}</span>` : "";
}

function editHtml(row, { store, esc, locked }) {
  const draft = store.drafts.get(row.key);
  const field = (name, label, hint) => `<label class="cu-rn-field"><span>${label}</span>
      <input type="text" data-rn-draft="${name}" value="${esc(draft[name])}" spellcheck="false" autocomplete="off"${disabledIf(store.busy)}>
      <em>${hint}</em></label>`;
  return `<div class="cu-rn-edit">
      ${field("creator", "Creator", "every version of this model")}
      ${field("title", "Title", "every version of this model")}
      ${field("version", "Version", "this version only")}
      <div class="cu-rn-actions">
        <button class="cu-btn cu-btn-sm" data-rn-action="save-edit"${disabledIf(locked)}>Save</button>
        <button class="cu-btn cu-btn-sm cu-btn-ghost" data-rn-action="cancel-edit">Cancel</button>
      </div>
    </div>`;
}

function baseCodesHtml({ store, esc }) {
  const entries = baseCodeEntries(store.status.baseCodes, store.rows);
  if (!entries.length) return "";
  const items = entries.map(({ base, code, isNew }) => {
    const draft = store.baseDrafts.get(base) ?? code;
    return `<div class="cu-rn-base" data-rn-base-row="${esc(base)}">
        <span class="cu-rn-base-name">${esc(base)}${isNew ? ` <span class="cu-rn-chip">new</span>` : ""}</span>
        <span class="cu-rn-arrow">\u2192</span>
        <input type="text" data-rn-base-input="${esc(base)}" value="${esc(draft)}" spellcheck="false" autocomplete="off"${disabledIf(store.busy)}>
        <button class="cu-inline-btn" data-rn-action="save-base" data-rn-base="${esc(base)}"${disabledIf(store.busy || !(isNew || draft !== code))}>Save</button>
      </div>`;
  }).join("");
  return `<details class="cu-rn-bases" data-rn-bases${store.baseOpen ? " open" : ""}>
      <summary>Base codes <span class="cu-rn-section-count">${count(entries.length)}</span></summary>
      <div class="cu-rn-hint">The short code in brackets at the end of each name. Saved codes are used from the next dry run on.</div>
      ${items}
    </details>`;
}

/* ---------------------------------------------------------------- the view */

const errorText = (error) => error?.message || String(error);

/* What the list scrolls in. */
function scrollParent(container) {
  let el = container.parentElement;
  while (el && el !== document.body) {
    if (/(auto|scroll)/.test(getComputedStyle(el).overflowY) && el.scrollHeight > el.clientHeight) return el;
    el = el.parentElement;
  }
  return document.scrollingElement;
}

/* The line at the top of the list, with where it is: a redraw puts that line back there,
   so the list does not jump (cards off screen only have an estimated height). */
function scrollAnchor(container) {
  if (!container.isConnected) return null;
  const scroller = scrollParent(container);
  const view = scroller === document.scrollingElement ? { top: 0, bottom: innerHeight } : scroller.getBoundingClientRect();
  const box = container.getBoundingClientRect();
  const y = Math.max(view.top, box.top) + 8;
  if (y > Math.min(view.bottom, box.bottom)) return null;
  const line = document.elementFromPoint(box.left + Math.min(60, box.width / 2), y)?.closest("[data-rn-key], [data-rn-card]");
  if (!line || !container.contains(line)) return null;
  const { rnKey, rnCard } = line.dataset;
  const selector = rnKey === undefined ? `[data-rn-card="${CSS.escape(rnCard)}"]` : `[data-rn-key="${CSS.escape(rnKey)}"]`;
  return { scroller, selector, top: line.getBoundingClientRect().top };
}

function keepAnchor(container, anchor) {
  const line = anchor && container.querySelector(anchor.selector);
  if (!line) return;
  const moved = line.getBoundingClientRect().top - anchor.top;
  if (moved) anchor.scroller.scrollTop += moved;
}

/* deps: { store, getJson, postJson, escapeHtml, startJob(endpoint, type, payload, statusText),
   activeJob() -> {jobId, type, status} | null, setStatus(text), adoptNamingModel(name),
   setNamingModels(list, weak), reloadResults(), matureMode() -> "show" | "blur" | "hide",
   openPreview(item), copyOrReveal(target, path, jobId), copyPathTitle(path),
   filter() -> {types, bases}, onFacets(facets), onCount(), setLoading(kind, on) } */
export function renderRenameView(container, deps) {
  const { store } = deps;
  const esc = (text) => deps.escapeHtml(text ?? "");
  injectRenameStyles();
  container.classList.add("cu-rn");

  /* What the markup builders draw from, as it is now. */
  function ui() {
    const job = deps.activeJob();
    const blocked = store.busy || Boolean(job);
    return { store, deps, esc, job, blocked, locked: blocked || store.applied || store.runActive };
  }
  const locked = () => ui().locked;

  function notify(text, level = "info") {
    store.message = text ? { text, level } : null;
  }

  /* One request at a time: every control is disabled while one is in flight. */
  async function request(fn) {
    if (store.busy) return;
    store.busy = true;
    render();
    try {
      await fn();
    } catch (error) {
      notify(errorText(error), "error");
    } finally {
      store.busy = false;
      render();
    }
  }

  /* ---- loading ---- */

  async function loadStatus() {
    try {
      store.status = await deps.getJson(`${ROUTE}/rename/status`);
      store.statusError = "";
      deps.setNamingModels(store.status.namingModels, store.status.weakNamingModels);
    } catch (error) {
      store.statusError = errorText(error);
    }
  }

  async function loadRows() {
    const { jobId } = store;
    if (!jobId) return;
    deps.setLoading("rename", true);
    try {
      const data = await deps.getJson(`${ROUTE}/rename/rows?jobId=${encodeURIComponent(jobId)}`);
      if (store.jobId === jobId) takeRows(data); // else a newer dry run started meanwhile
    } catch (error) {
      if (store.jobId !== jobId) return;
      // ComfyUI was restarted: that dry run is gone.
      if (/job not found/i.test(errorText(error))) forgetDryRun();
      else notify(`Could not load the dry run: ${errorText(error)}`, "error");
    } finally {
      deps.setLoading("rename", false);
    }
  }

  function takeRows(data) {
    setRows(store, data.rows);
    // Files unticked in an earlier dry run start unticked again.
    const unticked = perFileUnticked(readUnticked(), store.rows);
    writeUnticked(unticked);
    for (const row of store.rows) if (unticked.has(row.key)) store.selected.set(row.key, false);
    store.pinnedSections = new Map(); // a fresh load sorts every card again
    const saved = readSelection(store.jobId);
    if (saved) restoreSelection(store, saved);
    else writeStored(SELECTION_KEY, null); // choices of another dry run, if any, are dropped
    store.runStatus = data.status;
    store.applied = data.applied;
    store.finishedAt = data.finishedAt || data.restoredFrom;
    store.loadedJobId = store.jobId;
    if (store.applied) {
      // Read-only: nothing is left to choose for this dry run.
      store.removeDup.clear();
      store.deleteKeys.clear();
      store.confirming = false;
      store.editing = null;
    }
  }

  function forgetDryRun() {
    store.forgottenJobId = store.jobId;
    store.jobId = null;
    store.loadedJobId = null;
    setRows(store, []);
    store.applied = false;
    writeStored(LAST_JOB_KEY, null);
    writeStored(SELECTION_KEY, null);
  }

  function saveSelection() {
    if (store.jobId && store.loadedJobId === store.jobId && !store.applied) writeSelection(store.jobId, selectionState(store));
  }

  async function refresh() {
    if (!store.restoredLastJob) {
      store.restoredLastJob = true;
      store.jobId ||= readStored(LAST_JOB_KEY);
    }
    await loadStatus();
    const job = deps.activeJob();
    if (job?.type === DRY_RUN_JOB) {
      store.jobId = job.jobId;
      store.runActive = true;
    } else if (store.runActive) {
      // The panel lost the job (ComfyUI restarted): whatever the server still has is reloaded.
      store.runActive = false;
      store.runLine = "";
      store.loadedJobId = null;
      await loadRows();
    } else {
      const saved = store.status?.lastDryRun;
      if (saved && saved !== store.jobId && saved !== store.forgottenJobId) {
        // The newest finished dry run is the one to show, wherever it was started
        // (another browser, or before a restart).
        store.jobId = saved;
        writeStored(LAST_JOB_KEY, saved);
      }
      if (store.loadedJobId !== store.jobId) await loadRows();
    }
    render();
  }

  /* ---- actions ---- */

  function startDryRun() {
    if (deps.activeJob() || store.runActive) return;
    const { baseCodes } = store.status;
    request(async () => {
      const { jobId } = await deps.startJob(`${ROUTE}/jobs/rename-dry-run`, DRY_RUN_JOB, {}, "Dry run: collecting your models\u2026");
      Object.assign(store, {
        baseCodesEmptyBeforeRun: Object.keys(baseCodes).length === 0,
        jobId,
        loadedJobId: null,
        runActive: true,
        runLine: "Starting\u2026",
        applied: false,
        persistWarning: "",
        result: null,
        recoverResult: null,
        editing: null,
        confirming: false,
        limits: {},
      });
      store.drafts.clear();
      setRows(store, []);
      writeStored(LAST_JOB_KEY, jobId);
      writeStored(SELECTION_KEY, null);
      notify(null);
    });
  }

  async function decide(payload, done) {
    if (locked()) return;
    // Every card stays in the section it is shown in until the list is loaded again.
    for (const [id, cards] of Object.entries(sections)) {
      for (const card of cards) if (!store.pinnedSections.has(card.id)) store.pinnedSections.set(card.id, id);
    }
    // Only the cards whose rows changed are drawn again: the rest of the list (and its
    // images) stays as it is, so nothing blinks or moves.
    store.busy = true;
    let data;
    try {
      data = await deps.postJson(`${ROUTE}/rename/decision`, payload);
    } catch (error) {
      store.busy = false;
      notify(errorText(error), "error");
      render();
      return;
    }
    // Not busy any more before the cards are drawn, or their buttons come out disabled.
    store.busy = false;
    replaceRows(store, data.rows);
    saveSelection();
    done?.();
    notify(null);
    redrawCards(new Set(data.rows.map(cardIdOf)));
    updateSelectionUi();
  }

  /* A decision about a row's model, or one file of it. */
  const decideModel = (row, decision) => decide({ jobId: store.jobId, modelId: row.modelId, ...decision });

  function applySelected() {
    if (locked()) return;
    const payload = { jobId: store.jobId, keys: selectedKeys(store), removeDuplicates: duplicateKeys(store), delete: deleteKeys(store) };
    if (!payload.keys.length && !payload.removeDuplicates.length && !payload.delete.length) return;
    request(async () => {
      const data = await deps.startJob(`${ROUTE}/jobs/rename-apply`, APPLY_JOB, payload, "Applying the renames\u2026");
      // The server could not save that this dry run was applied (it deleted its saved copy instead).
      if (data.persistWarning) store.persistWarning = data.persistWarning;
      store.confirming = false;
      store.result = null;
      store.runLine = "Applying\u2026";
      notify(null);
    });
  }

  function recover(action) {
    if (deps.activeJob()) return;
    request(async () => {
      const { done, skipped, warnings, journal, persistWarning } = await deps.postJson(`${ROUTE}/rename/recover`, { action });
      if (persistWarning) store.persistWarning = persistWarning;
      store.recoverResult = { action, done, skipped, warnings };
      store.status.journal = journal;
      await loadStatus();
      // Finish moved files: the Updates view's results now carry the new paths.
      await deps.reloadResults();
    });
  }

  function downloadModel() {
    if (deps.activeJob()) return;
    request(async () => {
      const data = await deps.startJob(`${ROUTE}/jobs/download-naming-model`, DOWNLOAD_JOB, {}, "Downloading the naming model\u2026");
      if (data.jobId) {
        store.runLine = "Downloading\u2026";
        notify(null);
        return;
      }
      if (data.namingModel) deps.adoptNamingModel(data.namingModel);
      notify(data.reused
        ? `Found ${data.namingModel || "the naming model"} in your text encoder folders. It is now the naming model; nothing was downloaded.`
        : "Nothing to download.");
      await loadStatus();
    });
  }

  function saveBaseCode(base) {
    if (store.busy) return;
    // An untouched entry saves the code it shows (the AI's suggestion for a new base).
    const entry = baseCodeEntries(store.status.baseCodes, store.rows).find((other) => other.base === base);
    const code = (store.baseDrafts.get(base) ?? entry?.code ?? "").trim();
    if (!code) {
      notify("A base code cannot be empty.", "error");
      render();
      return;
    }
    request(async () => {
      const { baseCodes } = await deps.postJson(`${ROUTE}/rename/base-code`, { baseModel: base, code });
      store.status.baseCodes = baseCodes;
      store.baseDrafts.delete(base);
      notify(`Saved "${code}" for ${base}. The names use it after the next dry run.`);
    });
  }

  function openBaseCode(base) {
    store.baseOpen = true;
    render();
    const input = container.querySelector(`[data-rn-base-input="${CSS.escape(base)}"]`);
    (input || container.querySelector("[data-rn-bases]"))?.scrollIntoView({ block: "center", behavior: "smooth" });
    input?.focus();
  }

  /* Lightbox of the card's previews, the same one Updates opens. */
  function openPreview(card) {
    const { title, creator } = cardInfo(card);
    const seen = new Set();
    const localVersions = card.rows
      .filter(({ previewUrl }) => previewUrl && !seen.has(previewUrl) && seen.add(previewUrl))
      .map((row) => ({ previewUrl: row.previewUrl, previewType: row.previewType, versionName: row.oldStem, baseModel: row.baseModel || "" }));
    deps.openPreview({ modelName: title, creatorName: creator, localVersions });
  }

  /* ---- the inline edit ---- */

  function closeEdit(row) {
    store.editing = null;
    store.drafts.delete(row.key);
  }

  function saveEdit(row) {
    if (!row || locked()) return;
    const payload = editPayload(store.jobId, row, store.drafts.get(row.key), store.rows);
    if (payload) {
      decide(payload, () => closeEdit(row));
    } else {
      closeEdit(row);
      render();
    }
  }

  /* ---- job hooks (called by civitai_updater.js on every poll tick) ---- */

  /* A rename job's progress, and once `finished`, its end. */
  async function onJob(job, finished) {
    if (!finished) {
      followJob(job);
      return;
    }
    store.runLine = "";
    const finish = { [DRY_RUN_JOB]: dryRunDone, [APPLY_JOB]: applyDone, [DOWNLOAD_JOB]: downloadDone }[job.type];
    await finish(job, job.errors[0] || "Unknown error");
    // Without a message of its own, the poller's "Done" stays in the status line.
    if (store.message) deps.setStatus(store.message.text);
    render();
  }

  function followJob(job) {
    store.runLine = job.message || (job.total ? `${job.progress} of ${job.total}` : "");
    const dryRun = job.type === DRY_RUN_JOB;
    const firstSight = dryRun && (store.jobId !== job.jobId || !store.runActive);
    if (dryRun) {
      store.jobId = job.jobId;
      store.runActive = true;
      writeStored(LAST_JOB_KEY, job.jobId);
    }
    const line = container.querySelector("[data-rn-run]");
    if (line && !firstSight) line.textContent = store.runLine;
    else render();
  }

  async function dryRunDone(job, failure) {
    store.runActive = false;
    store.jobId = job.jobId;
    store.loadedJobId = null;
    await loadStatus();
    await loadRows();
    if (store.baseCodesEmptyBeforeRun && Object.keys(store.status?.baseCodes || {}).length) store.baseOpen = true;
    store.baseCodesEmptyBeforeRun = null;
    if (job.status === "completed") {
      // The summary line above the list says it; the status line says it too.
      const look = groupCards(store.rows).look.length;
      notify(null);
      deps.setStatus(`Dry run done: ${plural(store.rows.length, "file")}, ${plural(look, "model needs", "models need")} a look.`);
    } else if (job.status === "cancelled") {
      notify("Dry run stopped. The entries named so far are listed.");
    } else {
      notify(`The dry run failed: ${failure}`, "error");
    }
  }

  async function applyDone(job, failure) {
    const failed = job.status === "failed";
    store.result = { summary: job.summary, error: failed ? failure : "" };
    await loadStatus();
    await loadRows();
    // The server patched the check results to the new paths; fetch them again.
    await deps.reloadResults();
    if (job.status === "cancelled") notify("Apply stopped. What was done is listed below.");
    else if (failed) notify(`Apply failed: ${failure}`, "error");
    else notify(null);
  }

  async function downloadDone(job, failure) {
    const { namingModel } = job.summary;
    if (job.status === "completed" && namingModel) {
      deps.adoptNamingModel(namingModel);
      notify(`Downloaded ${namingModel}. It is now the naming model.`);
    } else if (job.status === "cancelled") {
      notify("Download stopped. The next download starts over.");
    } else if (job.status === "failed") {
      notify(`The download failed: ${failure}`, "error");
    }
    await loadStatus();
  }

  /* ---- rendering ---- */

  // The cards by section as last drawn, for in-place updates and clicks; null while none are.
  let sections = null;

  // The rows the panel's filter menus were last given options for.
  let facetRows = null;
  let facetCount = -1;

  function render() {
    if (facetRows !== store.rows || facetCount !== store.rows.length) {
      facetRows = store.rows;
      facetCount = store.rows.length;
      deps.onFacets(rowFacets(store.rows));
    }
    const anchor = scrollAnchor(container);
    container.innerHTML = buildHtml(ui());
    keepAnchor(container, anchor);
    deps.onCount();
  }

  function buildHtml(view) {
    sections = null;
    const { status } = store;
    const recovered = recoverMarkup(store.recoverResult, esc);
    if (status?.journal.pending) return interruptedHtml(view) + messageHtml(view) + recovered;
    if (!status) {
      return recovered + (store.statusError
        ? `<div class="cu-empty">${esc(`Could not reach the renamer: ${store.statusError}`)}</div>`
        : `<div class="cu-loading-note"><span class="cu-spinner" aria-hidden="true"></span>Loading\u2026</div>`);
    }
    const visible = filterRows(store.rows, deps.filter(), store.byKey);
    store.visibleKeys = visible === store.rows ? null : new Set(visible.map((row) => row.key));
    if (store.rows.length) sections = groupCards(visible, store.pinnedSections);
    return [
      recovered,
      status.available ? "" : unavailableHtml(view),
      headHtml(sections, view),
      foldersHtml(visible, view),
      messageHtml(view),
      resultHtml(view),
      listHtml(visible, sections, view),
      baseCodesHtml(view),
    ].join("");
  }

  /* Models with a new name to apply (Needs a look and Changes), under the filters;
     null before a dry run is loaded. */
  function modelCount() {
    if (!store.rows.length || !sections) return null;
    return sections.look.length + sections.change.length;
  }

  const rowOf = (el) => store.byKey.get(el.closest("[data-rn-key]")?.dataset.rnKey);

  function cardOf(el) {
    const id = el.closest("[data-rn-card]").dataset.rnCard;
    return Object.values(sections).flat().find((card) => card.id === id);
  }

  /* These cards drawn again in place, from the rows as they are now. */
  function redrawCards(cardIds) {
    const visible = filterRows(store.rows, deps.filter(), store.byKey);
    for (const cardId of cardIds) {
      const el = container.querySelector(`[data-rn-card="${CSS.escape(cardId)}"]`);
      if (!el) continue; // not on screen: a later render shows it
      const [card] = modelCards(visible.filter((row) => cardIdOf(row) === cardId));
      if (!card) {
        el.remove();
        continue;
      }
      el.outerHTML = cardHtml(card, ui());
      for (const cards of Object.values(sections)) {
        const index = cards.findIndex((other) => other.id === cardId);
        if (index >= 0) cards[index] = card;
      }
    }
  }

  /* One file line drawn again in place, if it is shown (its card's images stay). */
  function redrawLine(key) {
    const line = container.querySelector(`[data-rn-key="${CSS.escape(key)}"]`);
    const row = store.byKey.get(key);
    if (line && row) line.outerHTML = fileHtml(row, cardOf(line), ui());
  }

  /* A checkbox changed: update the Apply count, the folder lines and the Select
     all/none toggles in place, so the cards (and their images) are not built again. */
  function updateSelectionUi() {
    const head = container.querySelector("[data-rn-head]");
    if (store.confirming || !head || !sections) {
      render();
      return;
    }
    const view = ui();
    head.outerHTML = headHtml(sections, view);
    // The folder lines count the ticked files too.
    const folders = container.querySelector("[data-rn-folders]");
    if (folders) folders.outerHTML = foldersHtml(shownRows(store), view);
    for (const el of container.querySelectorAll("[data-rn-toggle]")) {
      const id = el.dataset.rnToggle;
      el.innerHTML = toggleHtml(id, sections[id], view);
    }
  }

  /* ---- events ---- */

  /* What a click on a [data-rn-action] does. */
  const actions = {
    dismiss() { notify(null); render(); },
    "dismiss-result"() { store.result = null; render(); },
    "dismiss-recover"() { store.recoverResult = null; render(); },
    "recover-finish": () => recover("finish"),
    "recover-undo": () => recover("undo"),
    download: downloadModel,
    "dry-run": startDryRun,
    confirm() {
      if (locked()) return;
      store.confirming = true;
      render();
    },
    "cancel-confirm"() { store.confirming = false; render(); },
    apply: applySelected,
    "toggle-section"({ dataset: { rnSection: id } }) {
      store.open[id] = !store.open[id];
      render();
    },
    more({ dataset: { rnSection: id } }) {
      store.limits[id] = (store.limits[id] || PAGE) + PAGE;
      render();
    },
    "select-all"({ dataset }) {
      const on = dataset.rnOn === "1";
      const rows = sections[dataset.rnSection].flatMap((card) => card.rows).filter(canSelect);
      for (const row of rows) store.selected.set(row.key, on);
      rememberTicks(rows, on);
      saveSelection();
      render();
    },
    preview: (target) => openPreview(cardOf(target)),
    "base-link": (target) => openBaseCode(target.dataset.rnBase),
    "save-base": (target) => saveBaseCode(target.dataset.rnBase),
  };

  /* The same for the actions of one file's line. */
  const rowActions = {
    edit(row) {
      // Only this line and the one whose form closes are drawn again: the list stays put.
      const before = store.editing;
      if (before === row.key) {
        store.editing = null;
      } else {
        const { creator = "", title = "", version = "" } = row.parts;
        store.editing = row.key;
        store.drafts.set(row.key, { creator, title, version });
        if (before) redrawLine(before);
      }
      redrawLine(row.key);
      container.querySelector(`[data-rn-key="${CSS.escape(row.key)}"] [data-rn-draft]`)?.focus({ preventScroll: true });
    },
    "cancel-edit"(row) {
      closeEdit(row);
      redrawLine(row.key);
    },
    "save-edit": saveEdit,
    "ask-again": (row) => decideModel(row, { askAgain: true }),
    "pick-tag": (row, target) => decide(tagPayload(store.jobId, row, target.dataset.rnTag)),
    "keep-tag": (row) => decide(tagPayload(store.jobId, row, "")),
    "forget-tag": (row) => decide(tagPayload(store.jobId, row, null)),
    "use-maker": (row) => decideModel(row, { creator: row.parts.creator }),
    "use-uploader": (row) => decideModel(row, { creator: row.uploader }),
    "copy-path": (row, target) => deps.copyOrReveal(target, row.modelPath, store.jobId),
    "toggle-delete"(row) {
      if (locked()) return;
      const marks = removalMarks(store, row);
      if (!marks.delete(row.key)) marks.add(row.key);
      saveSelection();
      redrawLine(row.key);
      updateSelectionUi();
    },
    "toggle-hints"(row) {
      if (!store.openHints.delete(row.key)) store.openHints.add(row.key);
      redrawLine(row.key);
    },
  };

  function onClick(ev) {
    const target = ev.target.closest("[data-rn-action]");
    if (!target || target.disabled) return;
    const action = target.dataset.rnAction;
    const row = rowOf(target);
    if (actions[action]) actions[action](target);
    else if (row) rowActions[action](row, target);
  }

  function onChange({ target }) {
    const row = rowOf(target);
    if (!row || locked()) return;
    if (target.hasAttribute("data-rn-unkeep") && target.checked) {
      // A file kept with the old "keep current name": ticking renames it after all.
      rememberTicks([row], true);
      decideModel(row, { fileKey: row.fileKey, keep: false });
    } else if (target.hasAttribute("data-rn-select") && canSelect(row)) {
      store.selected.set(row.key, target.checked);
      rememberTicks([row], target.checked);
      saveSelection();
      // The Apply count and the Select all/none toggles follow the selection.
      updateSelectionUi();
    }
  }

  /* A preview that does not load (a removed model's dead URL) becomes the empty tile. */
  function onMediaError({ target: media }) {
    media.closest(".cu-thumb").removeAttribute("data-rn-action");
    media.replaceWith(Object.assign(document.createElement("div"), { className: "cu-thumb-empty", textContent: "No preview" }));
  }

  function onInput({ target }) {
    const { rnDraft: field, rnBaseInput: base } = target.dataset;
    const row = field && rowOf(target);
    if (row) {
      store.drafts.get(row.key)[field] = target.value;
    } else if (base !== undefined) {
      store.baseDrafts.set(base, target.value);
      target.parentElement.querySelector('[data-rn-action="save-base"]').disabled = store.busy;
    }
  }

  function onKey(ev) {
    const { rnDraft: field, rnBaseInput: base } = ev.target.dataset;
    if (field && ev.key === "Enter") {
      ev.preventDefault();
      saveEdit(rowOf(ev.target));
    } else if (field && ev.key === "Escape") {
      ev.preventDefault();
      const row = rowOf(ev.target);
      if (row) closeEdit(row);
      render();
    } else if (base !== undefined && ev.key === "Enter") {
      ev.preventDefault();
      saveBaseCode(base);
    }
  }

  container.addEventListener("click", onClick);
  container.addEventListener("change", onChange);
  container.addEventListener("input", onInput);
  container.addEventListener("keydown", onKey);
  container.addEventListener("error", onMediaError, true); // load errors do not bubble
  // The Base codes fold is the only <details> here; a toggle event does not bubble either.
  container.addEventListener("toggle", (ev) => { store.baseOpen = ev.target.open; }, true);

  render();
  return { refresh, onJob, render, count: modelCount };
}

/* ---------------------------------------------------------------- styles */

function injectRenameStyles() {
  if (document.getElementById("ws-rename-styles")) return;
  const style = document.createElement("style");
  style.id = "ws-rename-styles";
  style.textContent = RENAME_CSS;
  document.head.appendChild(style);
}

const RENAME_CSS = `
  .cu-rn {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .cu-rn-hint {
    color: var(--cu-dust);
    font-size: 10.5px;
  }

  .cu-rn-mono {
    font-family: var(--cu-mono);
    font-size: 10.5px;
    overflow-wrap: anywhere;
  }

  .cu-rn-run {
    font-family: var(--cu-mono);
    font-size: 10.5px;
    color: var(--cu-ash);
    overflow-wrap: anywhere;
  }

  .cu-rn-banner {
    display: flex;
    flex-direction: column;
    gap: 7px;
    border: 1px solid var(--cu-seam-strong);
    border-radius: 5px;
    background: var(--cu-ink);
    padding: 8px 10px;
  }

  .cu-rn-banner[data-level="warn"] {
    border-color: rgba(210, 162, 76, 0.4);
    background: rgba(210, 162, 76, 0.06);
  }

  .cu-rn-banner[data-level="warn"] .cu-rn-banner-text {
    color: var(--cu-amber);
    font-weight: 600;
  }

  .cu-rn-banner-text {
    color: var(--cu-bone);
    font-size: 11px;
    overflow-wrap: anywhere;
  }

  .cu-rn-message {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 8px;
    font-size: 11px;
    color: var(--cu-ash);
    padding: 6px 9px;
    border-left: 2px solid var(--cu-seam-strong);
    overflow-wrap: anywhere;
  }

  .cu-rn-message[data-level="error"] {
    border-left-color: var(--cu-amber);
    color: var(--cu-amber);
  }

  /* The top of Rename: the Updates summary line, then two controls side by side
     like the Updates filter row. */
  .cu-rn .cu-rn-summary {
    margin-bottom: 0;
    overflow-wrap: anywhere;
  }

  .cu-rn-summary b {
    color: var(--cu-amber);
    font-weight: 500;
  }

  .cu-rn-folders {
    margin: 0 0 8px;
    font-size: 12px;
    color: var(--cu-ash);
  }

  .cu-rn-folder-move {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .cu-rn-head {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .cu-rn-controls {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 6px;
  }

  .cu-rn-controls > .cu-btn:only-child {
    grid-column: 1 / -1;
  }

  .cu-rn-result {
    border: 1px solid var(--cu-seam);
    border-radius: 5px;
    background: var(--cu-ink);
    padding: 8px 10px;
    display: flex;
    flex-direction: column;
    gap: 4px;
    align-items: flex-start;
  }

  .cu-rn-result .cu-label {
    margin: 4px 0 0;
  }

  .cu-rn-result-head {
    font-family: var(--cu-mono);
    font-size: 10.5px;
    color: var(--cu-bone);
  }

  .cu-rn-list {
    margin: 0;
    padding-left: 16px;
    color: var(--cu-ash);
    font-size: 11px;
    overflow-wrap: anywhere;
  }

  .cu-rn-section {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  /* Section heads are the Updates group band; Select all sits at its end. */
  .cu-rn .cu-rn-section-head {
    display: flex;
    align-items: flex-end;
    gap: 10px;
    margin: 6px 0 0;
    border-bottom: 1px solid var(--cu-seam-strong);
  }

  .cu-rn .cu-rn-section-head .cu-group-head {
    flex: 1 1 auto;
    min-width: 0;
    border-bottom: 0;
  }

  .cu-rn-section-tools {
    padding-bottom: 5px;
    white-space: nowrap;
  }

  .cu-rn-section-tools .cu-text-btn {
    font-size: 10px;
  }

  .cu-rn-bases > summary {
    font-family: var(--cu-mono);
    font-size: 10px;
    font-weight: 500;
    text-transform: uppercase;
    letter-spacing: 0.12em;
    color: var(--cu-ash);
  }

  .cu-rn-section-count {
    color: var(--cu-dust);
    letter-spacing: 0.04em;
    margin-left: 4px;
  }

  /* ---- Cards: the Updates card (.cu-item, .cu-thumb, .cu-versions) with a
     checkbox in front of each file line. ---- */

  .cu-rn-cards {
    display: flex;
    flex-direction: column;
    gap: 5px;
  }

  /* Thousands of cards: the browser skips laying out the ones off screen. */
  .cu-rn .cu-rn-card {
    content-visibility: auto;
    contain-intrinsic-size: auto 96px;
  }

  .cu-rn .cu-thumb:not([data-rn-action]) {
    cursor: default;
  }

  .cu-rn .cu-thumb:not([data-rn-action])::after {
    content: none;
  }

  .cu-rn-file {
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
  }

  .cu-rn .cu-versions .cu-rn-line {
    grid-template-columns: 14px 80px 60px minmax(0, 1fr);
    align-items: start;
  }

  /* The rail runs through the label dots, which sit after the checkbox. */
  .cu-rn .cu-versions::before {
    left: 23px;
  }

  .cu-rn .cu-rn-line > .cu-ver-label,
  .cu-rn .cu-rn-line > .cu-ver-base,
  .cu-rn-check {
    min-height: 17px;
    line-height: 17px;
  }

  .cu-rn-check {
    display: flex;
    align-items: center;
  }

  .cu-rn-check input {
    margin: 0;
  }

  .cu-rn .cu-rn-line .cu-ver-main {
    flex-wrap: wrap;
    align-items: flex-start;
    row-gap: 3px;
  }

  .cu-rn-names {
    display: flex;
    flex-direction: column;
    gap: 1px;
    min-width: 0;
    flex: 1 1 160px;
    line-height: 17px;
  }

  .cu-rn-names .cu-ver-link {
    flex: 0 1 auto;
    align-self: flex-start;
    max-width: 100%;
  }

  .cu-rn-new {
    color: var(--cu-bone);
    overflow-wrap: anywhere;
  }

  .cu-rn-arrow {
    color: var(--cu-dust);
    margin-right: 5px;
  }

  .cu-rn-diff {
    background: rgba(255, 255, 255, 0.1);
    color: var(--cu-bone);
    border-radius: 2px;
    padding: 0 1px;
  }

  .cu-rn .cu-rn-line .cu-inline-btn {
    margin-top: 1px;
  }

  .cu-rn-line-actions {
    display: inline-flex;
    flex-wrap: wrap;
    gap: 5px;
  }

  /* With a mouse, a line's buttons show while it is hovered or focused, or
     always when the line needs a look. Touch screens always show them. */
  @media (hover: hover) {
    .cu-rn-file:not([data-attention]) .cu-rn-line-actions {
      visibility: hidden;
    }

    .cu-rn-file:hover .cu-rn-line-actions,
    .cu-rn-file:focus-within .cu-rn-line-actions {
      visibility: visible;
    }
  }

  /* Unchanged and kept files: quiet. */
  .cu-rn-file.is-quiet .cu-copy-path {
    color: var(--cu-dust);
  }

  /* An extra copy ticked for removal is struck through. */
  .cu-rn-file[data-removing] .cu-rn-old {
    color: var(--cu-red-soft);
    text-decoration: line-through;
    text-decoration-color: var(--cu-red-soft);
  }

  /* The (!) that opens a line's hints. */
  .cu-rn-hint-btn {
    flex: 0 0 auto;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 2px;
    min-width: 16px;
    height: 16px;
    padding: 0 4px;
    margin-top: 1px;
    border-radius: 8px;
    border: 1px solid currentColor;
    background: transparent;
    font: 700 10px/1 var(--cu-mono);
    color: var(--cu-dust);
    cursor: pointer;
  }

  .cu-rn-hint-btn span {
    font-weight: 500;
    opacity: 0.8;
  }

  .cu-rn-hint-btn[data-level="warn"] {
    color: var(--cu-amber);
  }

  .cu-rn-hint-btn[data-level="block"] {
    color: var(--cu-red-soft);
  }

  .cu-rn-hint-btn[aria-expanded="true"],
  .cu-rn-hint-btn:hover {
    background: rgba(255, 255, 255, 0.06);
  }

  .cu-rn-hints {
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  .cu-rn .cu-ver-label[data-role="duplicate"] {
    color: var(--cu-red-soft);
  }

  .cu-rn .cu-ver-label[data-role="duplicate"]::before {
    border-style: dashed;
    border-color: var(--cu-red-soft);
  }

  /* A new name that clashes with another file's. */
  .cu-rn-new.is-conflict,
  .cu-rn-new.is-conflict .cu-rn-diff {
    color: var(--cu-red-soft);
  }

  /* Line buttons: small icons; the delete toggle is red while it is on. */
  .cu-rn-icon-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 22px;
    height: 20px;
    padding: 0;
    border: 1px solid var(--cu-seam-strong);
    border-radius: 4px;
    background: transparent;
    color: var(--cu-ash);
    cursor: pointer;
  }

  .cu-rn-icon-btn:hover {
    color: var(--cu-bone);
    background: rgba(255, 255, 255, 0.06);
  }

  .cu-rn-icon-btn:focus-visible {
    outline: 1px solid var(--cu-bone);
    outline-offset: 1px;
  }

  .cu-rn-trash[aria-pressed="true"] {
    color: #1b1b20;
    background: var(--cu-red-soft);
    border-color: var(--cu-red-soft);
  }

  .cu-rn-trash[aria-pressed="true"]:hover {
    color: #1b1b20;
    background: #f59a91;
  }

  /* Messages sit under their line, after the checkbox and the label. */
  .cu-rn .cu-rn-file .cu-issue-msg {
    margin: 0 0 1px 122px;
  }

  .cu-rn .cu-issue-msg[data-level="warn"],
  .cu-rn .cu-issue-msg[data-level="block"] {
    color: var(--cu-amber);
  }

  .cu-rn .cu-issue-msg[data-level="block"] {
    font-weight: 600;
  }

  .cu-rn .cu-issue-msg > button {
    margin-left: 4px;
  }

  .cu-rn .cu-rn-file .cu-rn-edit {
    margin-left: 20px;
  }

  @container cu-root (max-width: 430px) {
    .cu-rn .cu-versions .cu-rn-line {
      grid-template-columns: 14px 80px minmax(0, 1fr);
    }
  }

  /* A narrow sidebar: the names go under their label, across the card. */
  @container cu-root (max-width: 330px) {
    .cu-rn .cu-versions .cu-rn-line {
      grid-template-columns: 14px minmax(0, 1fr);
      row-gap: 0;
    }

    .cu-rn .cu-rn-line .cu-ver-main {
      grid-column: 2;
      padding-left: 14px;
    }

    .cu-rn .cu-rn-file .cu-issue-msg {
      margin-left: 20px;
    }
  }

  .cu-rn-chip {
    display: inline-flex;
    align-items: center;
    font-family: var(--cu-mono);
    font-size: 10px;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--cu-ash);
    border: 1px solid var(--cu-seam-strong);
    border-radius: 3px;
    padding: 1px 5px;
    line-height: 1.3;
  }

  .cu-rn-flag {
    font-size: 11px;
    color: var(--cu-amber);
    font-weight: 600;
    overflow-wrap: anywhere;
  }

  .cu-rn-actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 5px;
    margin-top: 2px;
  }

  .cu-rn .cu-inline-btn:disabled,
  .cu-rn .cu-text-btn:disabled {
    opacity: 0.35;
    cursor: default;
    pointer-events: none;
  }

  .cu-rn-edit {
    display: flex;
    flex-direction: column;
    gap: 5px;
    margin-top: 4px;
    padding: 7px;
    border: 1px solid var(--cu-seam);
    border-radius: 4px;
    background: var(--cu-ink);
  }

  .cu-rn-field {
    display: grid;
    grid-template-columns: 56px 1fr;
    align-items: center;
    column-gap: 6px;
    font-size: 10.5px;
    color: var(--cu-ash);
  }

  .cu-rn-field em {
    grid-column: 2;
    font-style: normal;
    font-size: 10px;
    color: var(--cu-dust);
  }

  .cu-rn input[type="text"] {
    box-sizing: border-box;
    width: 100%;
    min-width: 0;
    height: 24px;
    padding: 0 7px;
    border: 1px solid var(--cu-seam-strong);
    border-radius: 4px;
    background: var(--cu-raise);
    color: var(--cu-bone);
    font-family: var(--cu-mono);
    font-size: 10.5px;
  }

  .cu-rn input[type="text"]:focus {
    outline: none;
    border-color: var(--cu-dust);
  }

  .cu-rn-bases {
    border-top: 1px solid var(--cu-seam);
    padding-top: 6px;
  }

  .cu-rn-bases > summary {
    cursor: pointer;
    padding: 2px 0 6px;
    user-select: none;
  }

  .cu-rn-bases > summary:hover {
    color: var(--cu-bone);
  }

  .cu-rn-bases > .cu-rn-hint {
    margin-bottom: 6px;
  }

  .cu-rn-base {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto 90px auto;
    align-items: center;
    gap: 6px;
    padding: 3px 0;
  }

  .cu-rn-base-name {
    font-size: 11px;
    color: var(--cu-bone);
    overflow-wrap: anywhere;
  }

  .cu-rn-nocheck {
    display: inline-block;
    width: 13px;
  }
`;
