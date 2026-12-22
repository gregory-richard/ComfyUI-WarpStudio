// The panel's Gallery: the models on disk as cards, in bands by base. A click
// puts one in the workflow: a LoRA in the prompt's list, an embedding in its
// prose, a checkpoint or diffusion model in a loader.
//
// Drawn in the panel's cu- styles, the way rename_view.js draws Rename. ComfyUI's
// app comes in through the options rather than an import, so the markup
// builders below can be tested in node.
import {
  arrange,
  bandOf,
  cardKeyOf,
  cardModel,
  filterEntries,
  foldedIn,
  formatCount,
  galleryFacets,
  matureNotice,
  matureTest,
  stackEntries,
  toggleFolded,
  versionLabel,
} from "./gallery_core.js";
import { embeddings, forget, loras, missingLoras, models } from "./library.js";
import {
  CONFIRM_FOR,
  DONE_FOR,
  galleryActionHtml,
  galleryKey,
  galleryStateText,
  slotState,
} from "./model_actions.js";
import { connectedBase, describeBase, fittingFamilies, groupOf } from "./model_base.js";
import {
  PROMPT_CHANGED,
  addEmbeddingToNode,
  chooseTarget,
  currentLoader,
  cycleInNode,
  embeddingIn,
  galleryTarget,
  loadedModel,
  loaderNodesOf,
  markIn,
  noteLoaderUsed,
  noteUsed,
  promptNodesOf,
  reachableTargets,
  sameModelName,
  setLoaderModel,
} from "./prompt_target.js";
import { listTargets } from "./prompt_writer_core.js";
import { stemOf } from "./text.js";

const TYPE_KEY = "warpstudio.gallery.type";
const ONLY_KEY = "warpstudio.gallery.onlyBase";
const foldedKey = (type) => `warpstudio.gallery.folded.${type}`;
const TYPES = ["loras", "models", "embeddings"];
const TYPE_LABEL = { loras: "LoRAs", models: "Models", embeddings: "Embeddings" };
const NOUN = { loras: "LoRA", models: "model", embeddings: "embedding" };
const MARK_DELAY = 80;
const WATCH_EVERY = 1000;

export const COPY = {
  loading: "Loading the gallery…",
  empty: "Nothing matches. Clear the search or the filters.",
  none: {
    loras: "No LoRAs found.",
    models: "No models found.",
    embeddings: "No embeddings found.",
  },
  missingFailed: "Could not load the LoRAs that are not on this drive:",
  noPrompt: "No Prompt + LoRAs node in this workflow",
  addsTo: "Adds to",
  addTo: (node) => `Add to ${node}`,
  parkIn: (node) => `Park in ${node}`,
  turnOnIn: (node) => `Turn on in ${node}`,
  inNode: (node) => `In ${node}`,
  loadIn: (node) => `Load in ${node}`,
  loadedIn: (node) => `Loaded in ${node}`,
  only: (base) => `Only ${base}`,
  noLoader: "No model loader in this workflow",
  pickLoader: "Select a Load Diffusion Model or Load Checkpoint node",
};

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const escaper = (escapeHtml) => (value) => escapeHtml(value == null ? "" : String(value));

/** Only a link that opens a web page; anything else gets no ↗ at all. */
export function safeUrl(url) {
  return typeof url === "string" && /^https?:\/\//i.test(url) ? url : null;
}

const initialOf = (creator) => Array.from(creator || "")[0]?.toUpperCase() ?? "";

/* The creator's picture, or a disc with the initial. */
function avatarHtml({ creatorImage, creator }, esc) {
  return /^https:\/\//i.test(creatorImage || "")
    ? `<img class="cu-g-avatar" src="${esc(creatorImage)}" alt="" loading="lazy" decoding="async">`
    : `<span class="cu-g-avatar">${esc(initialOf(creator))}</span>`;
}

/* The Civitai numbers of a card's last row; the one the cards are sorted by is brighter. */
function numbersHtml(stats, sort, esc) {
  if (!stats) return `<span class="cu-g-stats"></span><span class="cu-g-likes"></span>`;
  const number = (key, className, icon, noun) =>
    `<span class="${className}${sort === key ? " cu-g-hot" : ""}" title="${esc(`${stats[key]} ${noun}`)}">` +
    `<i class="pi pi-${icon}" aria-hidden="true"></i>${esc(formatCount(stats[key]))}</span>`;
  return (
    `<span class="cu-g-stats">` +
    number("downloads", "cu-g-stat", "download", "downloads") +
    number("comments", "cu-g-stat", "comment", "comments") +
    number("tipped", "cu-g-stat", "bolt", "Buzz tipped") +
    `</span>${number("likes", "cu-g-likes", "thumbs-up", "likes")}`
  );
}

/** One card, from cardModel's raw text and ui = { mark, versions, versionLabel, sort, blur }.
 *
 * The whole card is the picture; the pill, the creator, the title and the numbers
 * lie over it, so every card is as tall as the next whatever it has to say. A
 * card without numbers keeps their row, empty. The picture only shows: Add, the
 * actions, the ↗ link and the version chip are buttons beside it.
 */
export function cardHtml(model, ui, escapeHtml) {
  const esc = escaper(escapeHtml);
  const { mark = null, versions = 1, versionLabel = "", sort = "", blur = false } = ui;
  const thumb = model.thumbnail
    ? `<img src="${esc(model.thumbnail)}" alt="" loading="lazy" decoding="async">`
    : `<span class="cu-g-noimg">${esc(model.stem)}</span>`;
  const badge =
    model.triggers > 0
      ? `<span class="cu-g-badge" title="${esc(plural(model.triggers, "trigger word"))}">⊕ ${esc(model.triggers)}</span>`
      : "";
  const more = model.moreBases > 0 ? ` +${model.moreBases}` : "";
  const suffix = model.versionSuffix
    ? `<span class="cu-g-ver"> · ${esc(model.versionSuffix)}</span>`
    : "";
  const url = safeUrl(model.url);
  const link = url
    ? `<a class="cu-g-open" href="${esc(url)}" target="_blank" rel="noopener noreferrer" title="Open on Civitai" aria-label="${esc(`Open ${model.title} on Civitai`)}">↗</a>`
    : "";
  const chip =
    versions > 1
      ? `<button type="button" class="cu-g-vers" data-g-vers aria-haspopup="true" aria-expanded="false" aria-label="${esc(`${versions} versions, showing ${versionLabel}`)}" title="${esc(`${versions} versions`)}"><i class="pi pi-clone" aria-hidden="true"></i><span>${esc(versions)}</span></button>`
      : "";
  const marked = mark ? ` data-mark="${esc(mark)}"` : "";
  const blurred = blur ? ' data-mature="blur"' : "";
  return (
    `<div class="cu-g-card" data-g-key="${esc(model.card)}"${marked}${blurred}${model.missing ? " data-missing" : ""}>` +
    `<div class="cu-g-pick" title="${esc(model.stem)}">` +
    `<span class="cu-g-thumb">${thumb}</span>` +
    `<span class="cu-g-pills"><span class="cu-g-pill"><span class="cu-g-ptype">${esc(model.typeLabel)} | </span>${esc(model.base)}${more}</span></span>` +
    `<span class="cu-g-info">` +
    `<span class="cu-g-by">${avatarHtml(model, esc)}<span class="cu-g-creator">${esc(model.creator)}</span>${badge}</span>` +
    `<span class="cu-g-title">${esc(model.title)}${suffix}</span>` +
    `<span class="cu-g-foot">${numbersHtml(model.stats, sort, esc)}</span>` +
    `</span>` +
    `</div>${link}<span class="cu-g-layer">${chip}</span>` +
    // Empty slots, siblings of the face, painted in place: Add, then the actions.
    `<span class="cu-g-acts"><span class="cu-g-add" data-g-add></span><span class="cu-g-act" data-g-act></span></span>` +
    `<span class="cu-g-over"><span class="cu-g-state" role="status"></span></span>` +
    `</div>`
  );
}

/** A card's Add button: { type, mark, node, why }. node names where a click goes
 *  ("" when nowhere, and why says so). A LoRA cycles on, parked, on; an embedding
 *  or a model that is in already can't go in twice. */
export function addButtonHtml({ type, mark = null, node = "", why = "" }, escapeHtml) {
  const esc = escaper(escapeHtml);
  const make = (icon, title, attrs = "") =>
    `<button type="button" class="cu-icon-btn cu-g-btn cu-g-addbtn" data-g-add-btn${attrs} title="${esc(title)}" aria-label="${esc(title)}"><i class="pi ${icon}" aria-hidden="true"></i></button>`;
  if (!node) return make("pi-plus", why, " disabled");
  if (type === "loras") {
    if (mark === "on") return make("pi-check", COPY.parkIn(node), " data-on");
    if (mark === "parked") return make("pi-pause", COPY.turnOnIn(node), " data-parked");
    return make("pi-plus", COPY.addTo(node));
  }
  if (type === "embeddings") {
    return mark === "on"
      ? make("pi-check", COPY.inNode(node), " data-on disabled")
      : make("pi-plus", COPY.addTo(node));
  }
  return mark === "on"
    ? make("pi-check", COPY.loadedIn(node), " data-on disabled")
    : make("pi-plus", COPY.loadIn(node));
}

/** The base filter: only the bands made for the workflow's model, or all of them. */
export function onlyBaseHtml(base, pressed, escapeHtml) {
  const esc = escaper(escapeHtml);
  return (
    `<button type="button" class="cu-g-only" data-g-only aria-pressed="${pressed ? "true" : "false"}">` +
    `<i class="pi pi-filter" aria-hidden="true"></i>${esc(COPY.only(base))}</button>`
  );
}

/* One line of an open list; the current one is checked. */
const menuItem = (attr, current, inner) =>
  `<button type="button" class="cu-g-vitem" ${attr}${current ? ' aria-current="true"' : ""}>` +
  `<i class="pi pi-check cu-g-vcheck" aria-hidden="true"></i>${inner}</button>`;

/** The list a version chip opens: items are { id, label, date, current }. */
export function versionMenuHtml(items, escapeHtml) {
  const esc = escaper(escapeHtml);
  return items
    .map(({ id, label, date, current }) =>
      menuItem(
        `data-g-ver="${esc(id)}"`,
        current,
        `<span class="cu-g-vname">${esc(label)}</span><span class="cu-g-vdate">${esc(date)}</span>`
      )
    )
    .join("");
}

/** A band: the Updates group band, then an empty grid for its cards.
 *
 * The marker is always in the head and only shown or hidden, so marking a band
 * never changes its height. A folded band keeps its head and an empty grid. With
 * no base (one flat grid) there is no head at all.
 */
export function bandHtml(
  band,
  { fits = false, quiet = false, folded = false, fitTitle = "", noun = "LoRA" } = {},
  escapeHtml
) {
  const esc = escaper(escapeHtml);
  const head =
    band.base == null
      ? ""
      : `<div class="cu-group-head-wrap"><button type="button" class="cu-group-head cu-g-band-head" data-g-fold aria-expanded="${!folded}" data-collapsed="${folded}">` +
        `<span class="cu-group-caret" aria-hidden="true">▾</span>` +
        `<span class="cu-group-name">${esc(band.base)}</span>` +
        `<span class="cu-g-fit" title="${esc(fits ? fitTitle : "")}">for this workflow</span>` +
        `<span class="cu-group-count">${esc(plural(band.entries.length, noun))}</span>` +
        `</button></div>`;
  return (
    `<section class="cu-g-band" data-g-band="${esc(band.base)}" data-workflow="${fits}"${quiet ? " data-quiet" : ""}${folded ? " data-folded" : ""}>` +
    `${head}<div class="cu-g-grid"></div></section>`
  );
}

/** The switch at the top: one button for each type that has files. */
export function typeSwitchHtml(types, current, escapeHtml) {
  const esc = escaper(escapeHtml);
  const shown = TYPES.filter((type) => types.includes(type));
  if (!shown.length) return "";
  return (
    `<div class="cu-g-types" role="group" aria-label="Type">` +
    shown
      .map(
        (type) =>
          `<button type="button" class="cu-g-type" data-g-type="${esc(type)}" aria-pressed="${type === current}">${esc(TYPE_LABEL[type])}</button>`
      )
      .join("") +
    `</div>`
  );
}

/** The note above the bands: only when no node can take a click, and why.
 *  Several Prompt + LoRAs nodes get the picker instead, which always names one. */
export function targetHtml(type, hasTarget, nodeCount, escapeHtml) {
  if (hasTarget) return "";
  const loader = type === "models";
  let text;
  if (nodeCount > 0) text = loader ? COPY.pickLoader : "";
  else text = loader ? COPY.noLoader : COPY.noPrompt;
  return escaper(escapeHtml)(text);
}

/** The picker: the Prompt + LoRAs node a click goes to, as a button that lists
 *  the others. targets are { label } in the picker's order; current is an index. */
export function destinationHtml(targets, current, escapeHtml) {
  const esc = escaper(escapeHtml);
  const label = targets[current]?.label ?? "";
  return (
    `<span class="cu-g-dest-wrap">` +
    `<button type="button" class="cu-g-dest" data-g-dest-open aria-haspopup="true" aria-expanded="false" title="${esc(`${COPY.addsTo} ${label}`)}">` +
    `<span class="cu-g-dest-lead">${esc(COPY.addsTo)}</span>` +
    `<span class="cu-g-dest-name">${esc(label)}</span>` +
    `<i class="pi pi-chevron-down" aria-hidden="true"></i></button></span>`
  );
}

/** The picker's list, in the version list's look: every node, the target checked. */
export function destinationMenuHtml(targets, current, escapeHtml) {
  const esc = escaper(escapeHtml);
  return targets
    .map(({ label }, i) =>
      menuItem(
        `data-g-dest="${i}"`,
        i === current,
        `<span class="cu-g-vname" title="${esc(label)}">${esc(label)}</span>`
      )
    )
    .join("");
}

/* ---------------------------------------------------------------- storage */

// localStorage can throw or be empty (private windows, blocked site data).
function readStored(key) {
  try {
    return globalThis.localStorage?.getItem(key) ?? null;
  } catch {
    return null;
  }
}

function writeStored(key, value) {
  try {
    globalThis.localStorage?.setItem(key, value);
  } catch {
    /* not remembered; the view works the same */
  }
}

function readFolded(type) {
  try {
    return JSON.parse(readStored(foldedKey(type)) ?? "null");
  } catch {
    return null;
  }
}

/* ---------------------------------------------------------------- canvas */

// The canvas has one onSelectionChange slot. It is chained once per canvas and
// calls whichever view was mounted last: the panel builds a new one each time
// the sidebar tab opens, and the old ones must not keep listening.
const hooked = new WeakSet();
let onSelection = null;
// The view mounted last. Older ones stop their watch and their listeners.
let mounted = null;

function hookSelection(app) {
  const canvas = app.canvas;
  if (!canvas || hooked.has(canvas)) return;
  hooked.add(canvas);
  const previous = canvas.onSelectionChange;
  canvas.onSelectionChange = function (...args) {
    const result = previous?.apply(this, args);
    onSelection?.();
    return result;
  };
}

const graphOf = (app) => app.canvas?.graph ?? app.graph ?? null;

const LOADER_KINDS = ["checkpoints", "diffusion_models"];
const loaderCount = (app) =>
  LOADER_KINDS.reduce((sum, kind) => sum + loaderNodesOf(app, kind).length, 0);

/* ---------------------------------------------------------------- page */

function fragment(html) {
  const template = document.createElement("template");
  template.innerHTML = html;
  return template.content;
}

function scrollerOf(el) {
  for (let node = el.parentElement; node; node = node.parentElement) {
    if (/(auto|scroll)/.test(getComputedStyle(node).overflowY)) return node;
  }
  return document.scrollingElement;
}

/* The one open list: a card's versions, or the picker's nodes. It closes on a click
   outside its host, and on Escape, which gives its button the focus back. */
function popupList() {
  let open = null; // { host, menu, button }

  function close() {
    if (!open) return;
    open.menu.remove();
    open.button.setAttribute("aria-expanded", "false");
    open = null;
    document.removeEventListener("click", onOutside, true);
    document.removeEventListener("keydown", onEscape, true);
  }

  function onOutside(ev) {
    if (!open.host.contains(ev.target)) close();
  }

  function onEscape(ev) {
    if (ev.key !== "Escape") return;
    const { button } = open;
    close();
    button.focus({ preventScroll: true });
  }

  /* Its button was pressed: opens the list and returns it, or closes it when it was open. */
  function toggle(host, button, className, html) {
    const wasOpen = open?.host === host;
    close();
    if (wasOpen) return null;
    const menu = document.createElement("div");
    menu.className = className;
    menu.setAttribute("role", "group");
    menu.innerHTML = html;
    host.append(menu);
    button.setAttribute("aria-expanded", "true");
    open = { host, menu, button };
    document.addEventListener("click", onOutside, true);
    document.addEventListener("keydown", onEscape, true);
    (menu.querySelector("[aria-current]") || menu.firstElementChild).focus({ preventScroll: true });
    return menu;
  }

  return { close, toggle };
}

/* The version list may reach over the cards beside it, toward the side with more room,
   so a long name shows whole; never past the gallery's edge. */
function reachOut(menu, card, gallery) {
  const box = gallery.getBoundingClientRect();
  const at = card.getBoundingClientRect();
  const toRight = box.right - at.left - 12;
  const toLeft = at.right - box.left - 12;
  if (toRight >= toLeft) {
    menu.style.left = "6px";
    menu.style.right = "auto";
  }
  const room = Math.max(toRight, toLeft);
  if (room > 0) menu.style.maxWidth = `${Math.floor(room)}px`;
}

/* A picture that fails to load gives its place to what a card without one shows:
   the creator's initial, or the file's stem. */
function replacePicture(img, model) {
  const avatar = img.classList.contains("cu-g-avatar");
  const blank = document.createElement("span");
  blank.className = avatar ? "cu-g-avatar" : "cu-g-noimg";
  blank.textContent = avatar ? initialOf(model?.creator) : (model?.stem ?? "");
  img.replaceWith(blank);
}

/* ---------------------------------------------------------------- the view */

/* options: { escapeHtml, app, filter() -> { bases }, query() -> string,
     categories() -> the ticked category keys ("" is No category), or null for all,
     arrange() -> { groupBy, sort }, stats() -> Map of model id to the check's numbers (see model_stats),
     includeDownloadable() -> boolean, matureMode() -> "show" | "blur" | "hide",
     onFacets(facets), onCount(), downloads() -> Map, canTrash() -> boolean,
     onDownload(name), onStop(requestId), onDelete(name, kind) -> Promise<"" | error>,
     onSource(name, kind) }
   Returns { refresh, render, rerender, setQuery, count, downloadableCount, type,
     updateTarget, paintDownloads }. */
export function renderGalleryView(el, options) {
  const { app, escapeHtml } = options;
  const esc = escaper(escapeHtml);
  const token = {};
  mounted = token;
  el.classList.add("cu-g");
  el.innerHTML =
    `<div class="cu-g-top">` +
    `<div data-g-types></div>` +
    `<div class="cu-summary cu-g-note" data-g-note></div>` +
    `</div><div class="cu-g-bands" data-g-bands></div>`;
  const typesEl = el.querySelector("[data-g-types]");
  const noteEl = el.querySelector("[data-g-note]");
  const bandsEl = el.querySelector("[data-g-bands]");

  let lib = null; // { loras, models, embeddings }; null until the first load
  let absent = null; // the LoRAs that are not on this drive; null until loaded
  let absentError = "";
  let isMature = matureTest([]);
  let error = "";
  let shown = 0;
  let loading = null;
  let generation = 0;
  let type = TYPES.includes(readStored(TYPE_KEY)) ? readStored(TYPE_KEY) : "loras";

  let target = null; // the Prompt + LoRAs node of the prompt types
  let connected = null;
  let fitting = new Set();
  let targetSeq = 0;
  let dests = []; // the picker's nodes, as drawn: { node, label }
  let onlyBase = readStored(ONLY_KEY) !== "0"; // on unless turned off
  // Only the workflow's base is listed: when it is on and a model is known.
  const filtering = () => onlyBase && type !== "models" && fitting.size > 0;
  let noteShown = "";
  let typesShown = "";

  // Cards are built once and moved between renders, so a search never reloads
  // a thumbnail that is already on screen. Rebuilt only when their text changes.
  const cards = new Map(); // card key -> { html, el, model, stack, mark, ... }
  const chosen = new Map(); // stack key -> the id of the version the card shows
  let bandStacks = new Map(); // base -> its stacks, as last drawn
  const popup = popupList();

  /* ---- what is listed ---- */

  function listOf(which) {
    if (!lib) return [];
    if (which !== "loras" || !absent || !options.includeDownloadable()) return lib[which];
    const have = new Set(lib.loras.map((entry) => entry.id));
    return [...lib.loras, ...absent.filter((entry) => !have.has(entry.id))];
  }

  // The Mature content setting: "hide" takes a mature model out of every list and count here.
  const hiding = () => options.matureMode() === "hide";
  const allowed = (entries) => (hiding() ? entries.filter((entry) => !isMature(entry)) : entries);
  const listed = () => allowed(listOf(type));
  // Counted as cards, so the versions of one model are one.
  const hiddenModels = () => (hiding() ? stackEntries(listOf(type).filter(isMature)).length : 0);
  const availableTypes = () => TYPES.filter((t) => lib?.[t].length > 0);

  function pickType() {
    const have = availableTypes();
    if (!have.includes(type)) type = have[0] || "loras";
  }

  const facets = () => options.onFacets(galleryFacets(listed(), options.stats()));

  /* ---- the version a stack shows ---- */

  function shownOf(stack) {
    const id = chosen.get(stack.key);
    return stack.members.find((member) => member.id === id) || stack.members[0];
  }

  /* ---- target and marks ---- */

  // The Prompt + LoRAs nodes on screen, in the picker's order and by their group's name.
  const destinations = () =>
    reachableTargets(listTargets(app.rootGraph ?? app.graph), promptNodesOf(app));

  function stateIn(node, member) {
    if (type === "loras") return markIn(node, stemOf(member.id));
    if (type === "embeddings") return embeddingIn(node, stemOf(member.id)) ? "on" : null;
    return sameModelName(loadedModel(node), member.id) ? "on" : null;
  }

  /* The strongest state of any version in the stack: on, then parked, then none. */
  function markOf(stack, node) {
    if (!node) return null;
    const states = stack.members.map((member) => stateIn(node, member));
    return ["on", "parked"].find((state) => states.includes(state)) ?? null;
  }

  /* What the Add button calls the node a click goes to, or why there is none. */
  function nodeName(node, kind) {
    if (type !== "models") {
      if (!node) return { node: "", why: COPY.noPrompt };
      return { node: dests.find((d) => d.node === node)?.label || node.title || "Prompt + LoRAs" };
    }
    if (node) {
      const fallback = kind === "checkpoints" ? "Load Checkpoint" : "Load Diffusion Model";
      return { node: node.title || fallback };
    }
    return { node: "", why: loaderCount(app) ? COPY.pickLoader : COPY.noLoader };
  }

  /* A card's mark and its Add button. */
  function paintOne(hit, nodeOf) {
    const { kind, missing } = hit.model;
    const node = nodeOf(kind);
    const mark = markOf(hit.stack, node);
    if (mark !== hit.mark) {
      hit.mark = mark;
      if (mark) hit.el.dataset.mark = mark;
      else delete hit.el.dataset.mark;
    }
    // A card that is not on this drive has nothing to add; Download is its button.
    const html = missing ? "" : addButtonHtml({ type, mark, ...nodeName(node, kind) }, escapeHtml);
    if (html !== hit.add) {
      hit.add = html;
      hit.el.querySelector("[data-g-add]").innerHTML = html;
    }
  }

  function nodeResolver() {
    if (type !== "models") return () => target;
    const found = new Map();
    return (kind) => {
      if (!found.has(kind)) found.set(kind, currentLoader(app, kind));
      return found.get(kind);
    };
  }

  /* The marks and the disabled state of every card on screen. */
  function paintTargets() {
    const nodeOf = nodeResolver();
    for (const hit of cards.values()) if (hit.el.isConnected) paintOne(hit, nodeOf);
  }

  function drawNote() {
    const html = lib ? noteHtml() : "";
    if (html === noteShown) return;
    noteEl.innerHTML = html;
    noteShown = html;
  }

  /* The picker and the base filter share the line; with neither, the note says why. */
  function noteHtml() {
    if (type === "models") {
      const has = LOADER_KINDS.some((kind) => currentLoader(app, kind));
      return targetHtml(type, has, loaderCount(app), escapeHtml);
    }
    dests = destinations();
    const at = dests.findIndex((d) => d.node === target);
    const picker = dests.length ? destinationHtml(dests, at, escapeHtml) : "";
    const only =
      connected && fitting.size > 0 ? onlyBaseHtml(connected.name, onlyBase, escapeHtml) : "";
    return (
      picker + only || targetHtml(type, Boolean(target), promptNodesOf(app).length, escapeHtml)
    );
  }

  const fitTitle = () => (connected ? `Made for ${describeBase(connected)}` : "");

  /* The target and what fits its model. Says whether the fit marks need
     redrawing, and whether the connected base itself changed. */
  async function retarget() {
    hookSelection(app);
    const seq = ++targetSeq;
    target = type === "models" ? null : galleryTarget(app, destinations());
    drawNote();
    paintTargets();
    const base = target && lib ? await connectedBase(target).catch(() => null) : null;
    if (seq !== targetSeq) return { redraw: false, baseChanged: false }; // a newer call has the answer
    const before = { title: fitTitle(), fitting };
    connected = base;
    // A model decides the workflow, so there is no band that fits it.
    fitting = new Set(lib && type !== "models" ? fittingFamilies(listed(), base).keys() : []);
    drawNote(); // the base filter names the base just found
    const baseChanged = fitTitle() !== before.title;
    const sameFit =
      fitting.size === before.fitting.size &&
      [...fitting].every((name) => before.fitting.has(name));
    return { redraw: baseChanged || !sameFit, baseChanged };
  }

  /* Only the fit marks: the bands keep their order until the next render, so
     selecting a node never moves the cards under the cursor. */
  function drawFits() {
    const title = fitTitle();
    for (const band of bandsEl.querySelectorAll("[data-g-band]")) {
      const fits = fitting.has(band.dataset.gBand);
      band.dataset.workflow = String(fits);
      band.toggleAttribute("data-quiet", fitting.size > 0 && !fits);
      const mark = band.querySelector(".cu-g-fit");
      if (mark) mark.title = fits ? title : "";
    }
  }

  /* Resolves to { baseChanged }: the caller decides whether to reorder the bands. */
  async function updateTarget() {
    const listing = () => (filtering() ? [...fitting].sort().join("\n") : null);
    const before = listing();
    const { redraw, baseChanged } = await retarget();
    // With the base filter on, another base lists other cards; otherwise only the marks move.
    if (listing() !== before) render();
    else if (redraw) drawFits();
    return { baseChanged };
  }

  const targetFailed = (err) => console.warn("[Warp Studio] Gallery target:", err);

  /* For callers that do not wait: the canvas hook, a click, the workflow watch.
     A changed base reorders the bands, but never on a click: the cards under
     the cursor stay put. */
  function follow(reorder = true) {
    updateTarget()
      .then(({ baseChanged }) => {
        if (reorder && baseChanged) render();
      })
      .catch(targetFailed);
  }

  /* After a deliberate change of what is listed: draw it now, then reorder the
     bands if the set that fits this workflow turned out different. */
  function settle() {
    retarget()
      .then(({ redraw }) => {
        if (redraw) render();
      })
      .catch(targetFailed);
  }

  /* ---- loading ---- */

  const everyEntry = () => [
    ...(lib ? [...lib.loras, ...lib.models, ...lib.embeddings] : []),
    ...(absent || []),
  ];

  /* Loads the three lists. The first load takes the shared cache (the prompt may
     have filled it); every later one asks the server again, so a model added
     since shows up. The cards on screen stay until the new lists are in. */
  function refresh(force = false) {
    // A forced refresh (after a delete) never takes an in-flight load: its list may predate the change.
    if (loading && !force) return loading;
    const seq = ++generation;
    const run = load(() => seq !== generation).finally(() => {
      if (loading === run) loading = null;
    });
    loading = run;
    return run;
  }

  /* `outdated` says a newer load has started: that one has the answer. */
  async function load(outdated) {
    try {
      if (lib) forget();
      const [lorasList, modelsList, embeddingsList] = await Promise.all([
        loras(),
        // An older server has no models index, and that is no reason for the rest to fail.
        models().catch(() => []),
        embeddings().catch(() => []),
      ]);
      if (outdated()) return;
      lib = { loras: lorasList, models: modelsList, embeddings: embeddingsList };
      isMature = matureTest(everyEntry());
      error = "";
      pickType();
      const keys = new Set(everyEntry().map(cardKeyOf));
      for (const key of cards.keys()) if (!keys.has(key)) cards.delete(key);
      facets();
    } catch (err) {
      // A failed reload keeps the gallery that works; only a first load shows the error.
      if (!lib) error = err?.message || String(err);
      else console.warn("[Warp Studio] Could not reload the gallery:", err);
    }
    await retarget();
    if (outdated()) return;
    render();
    // The missing list is the slow one; it fills in behind the first paint.
    loadAbsent(outdated).catch((err) => console.warn("[Warp Studio] Gallery:", err));
  }

  async function loadAbsent(outdated) {
    try {
      absent = await missingLoras();
      absentError = "";
    } catch (err) {
      absent = null;
      absentError = `${COPY.missingFailed} ${err?.message || err}`;
    }
    isMature = matureTest(everyEntry());
    if (outdated()) return;
    options.onCount();
    if (!options.includeDownloadable() || type !== "loras") return;
    facets();
    await updateTarget();
    render();
  }

  /* ---- downloads and delete, painted in place ---- */

  // All of these go by the card's key.
  const painted = new Map(); // key -> the download state last painted, for "just downloaded"
  const justDone = new Map(); // key -> the timer that ends its "Downloaded"
  const asking = new Map(); // key -> "confirming" | "deleting"
  const askTimers = new Map();
  const notes = new Map(); // key -> why a delete failed

  /* A download that ended since the last paint says so for a moment. */
  function noteDone(key, state) {
    const before = painted.get(key);
    painted.set(key, state);
    if (state !== "done" || (before !== "waiting" && before !== "downloading")) return;
    clearTimeout(justDone.get(key));
    const lapse = () => {
      justDone.delete(key);
      paintDownloads();
    };
    justDone.set(key, setTimeout(lapse, DONE_FOR));
  }

  /* A card's actions and its state line. */
  function paintCard(hit) {
    const { card: key, key: name } = hit.model;
    const record = options.downloads().get(galleryKey(name));
    const state = slotState(record);
    noteDone(key, state);
    const confirming = asking.get(key) === "confirming";
    const deleting = asking.get(key) === "deleting";
    const canTrash = options.canTrash();
    const html = galleryActionHtml(
      hit.model,
      record,
      { canTrash, confirming, deleting },
      escapeHtml
    );
    if (html !== hit.act) {
      hit.act = html;
      const box = hit.el.querySelector("[data-g-act]");
      const focused = document.activeElement;
      const held = box.contains(focused) ? focused.dataset.gAction : "";
      box.innerHTML = html;
      // Delete asks first: from the keyboard, the same key answers it.
      if (held) box.querySelector(`[data-g-action="${held}"]`)?.focus({ preventScroll: true });
    }
    // Delete's question is said in words over the picture, in red, until it lapses.
    const failure = notes.get(key);
    const text = failure || galleryStateText(record, { justDone: justDone.has(key), confirming });
    const bad = Boolean(failure) || state === "error" || confirming;
    if (text !== hit.text || bad !== hit.bad) {
      hit.text = text;
      hit.bad = bad;
      const stateEl = hit.el.querySelector(".cu-g-state");
      stateEl.textContent = text;
      stateEl.toggleAttribute("data-error", bad);
    }
  }

  function paintDownloads() {
    for (const hit of cards.values()) paintCard(hit);
  }

  function setAsking(key, value) {
    clearTimeout(askTimers.get(key));
    if (value) asking.set(key, value);
    else asking.delete(key);
    const hit = cards.get(key);
    if (hit) paintCard(hit);
  }

  /* The first press only asks, for a few seconds; the second one deletes. */
  async function onDelete({ card: key, key: name, kind }) {
    const ask = asking.get(key);
    if (ask === "deleting") return;
    if (ask !== "confirming") {
      notes.delete(key);
      setAsking(key, "confirming");
      const lapse = () => setAsking(key, null);
      askTimers.set(key, setTimeout(lapse, CONFIRM_FOR));
      return;
    }
    setAsking(key, "deleting");
    const failure = await options.onDelete(name, kind);
    if (failure) notes.set(key, failure);
    // Success: the refresh has run and removed the card. Never repaint Delete under the
    // cursor in between; only an error, or a card the server kept, turns it back.
    if (failure || cards.has(key)) setAsking(key, null);
    else asking.delete(key);
    paintDownloads();
  }

  async function onAction({ dataset }, model) {
    if (dataset.gAction === "delete") return onDelete(model);
    if (dataset.gAction === "download") await options.onDownload(model.key);
    else if (dataset.gAction === "stop") await options.onStop(dataset.requestId);
    else if (dataset.gAction === "source") await options.onSource(model.key, model.kind);
    paintDownloads();
  }

  /* ---- rendering ---- */

  /* What a stack's card draws; its mark is painted separately. */
  function cardOf(stack) {
    const member = shownOf(stack);
    const numbers = member.model_id ? options.stats().get(String(member.model_id)) : null;
    const model = cardModel(member, numbers);
    const ui = {
      versions: stack.members.length,
      versionLabel: versionLabel(member),
      sort: options.arrange().sort,
      blur: options.matureMode() === "blur" && isMature(member),
    };
    return { stack, model, html: cardHtml(model, ui, escapeHtml) };
  }

  /* One card for each stack, showing the version the stack is set to. A card is
     rebuilt only when what it draws changed. */
  function cardsFor(stacks) {
    const nodeOf = nodeResolver();
    const wanted = stacks.map(cardOf);
    const fresh = wanted.filter((item) => cards.get(item.model.card)?.html !== item.html);
    // One parse for every new card, not one per card.
    const built = [...fragment(fresh.map((item) => item.html).join("")).children];
    fresh.forEach((item, i) => {
      const hit = { ...item, el: built[i], mark: null, add: null, act: null, text: null };
      cards.set(item.model.card, hit);
      paintCard(hit);
    });
    return wanted.map(({ stack, model }) => {
      const hit = Object.assign(cards.get(model.card), { stack, model });
      paintOne(hit, nodeOf); // it may have sat out of the page while the prompt changed
      return hit.el;
    });
  }

  function render() {
    popup.close();
    const box = el.isConnected ? scrollerOf(el) : null;
    const top = box?.scrollTop;
    bandStacks = new Map();
    shown = 0;
    drawTypes();
    drawNote();
    bandsEl.replaceChildren(lib ? listContent() : waitingContent());
    if (box && box.scrollTop !== top) box.scrollTop = top;
    options.onCount();
  }

  function waitingContent() {
    return error
      ? fragment(`<div class="cu-g-error">${esc(`Could not load the gallery: ${error}`)}</div>`)
      : fragment(
          `<div class="cu-loading-note"><span class="cu-spinner" aria-hidden="true"></span>${esc(COPY.loading)}</div>`
        );
  }

  /* The bands, or why there are none, between the notes about what is left out. */
  function listContent() {
    const inType = listOf(type);
    const all = allowed(inType);
    const stacks = stacksOf(all);
    shown = stacks.length;
    const content = shown
      ? bandsContent(stacks, all)
      : fragment(
          `<div class="cu-empty">${esc(inType.length ? COPY.empty : COPY.none[type])}</div>`
        );
    const hidden = matureNotice(hiddenModels());
    if (hidden) content.append(fragment(`<div class="cu-mature-note">${esc(hidden)}</div>`));
    if (absentError && type === "loras" && options.includeDownloadable()) {
      content.prepend(fragment(`<div class="cu-g-error">${esc(absentError)}</div>`));
    }
    return content;
  }

  /* The entries the search and the filters leave, as stacks. */
  function stacksOf(entries) {
    const visible = filterEntries(entries, {
      query: options.query(),
      bases: options.filter().bases,
      categories: options.categories(),
      stats: options.stats(),
    });
    const stacks = [
      ...stackEntries(visible.filter((entry) => !entry.missing)),
      // A file that is not on this drive has no sibling versions: it stands alone.
      ...visible
        .filter((entry) => entry.missing)
        .map((entry) => ({ key: `file:${cardKeyOf(entry)}`, members: [entry] })),
    ];
    return filtering() ? stacks.filter((stack) => fitting.has(groupOf(stack.members[0]))) : stacks;
  }

  function bandsContent(stacks, all) {
    const { groupBy, sort } = options.arrange();
    const stats = options.stats();
    const bands = arrange(stacks, { groupBy, sort, fitting, stats });
    // Folds go by the bands that exist whatever the filters hide.
    const names = all.map((entry) => bandOf({ members: [entry] }, groupBy, stats));
    const folded = foldedIn(groupBy === "none" ? [] : readFolded(type), names);
    const look = (band) => ({
      fits: band.fits,
      quiet: fitting.size > 0 && !band.fits,
      folded: folded.has(band.base),
      fitTitle: fitTitle(),
      noun: NOUN[type],
    });
    const content = fragment(
      bands
        .map((band) => bandHtml({ base: band.base, entries: band.stacks }, look(band), escapeHtml))
        .join("")
    );
    const grids = content.querySelectorAll(".cu-g-grid");
    bands.forEach((band, i) => {
      bandStacks.set(band.base, band.stacks);
      // A folded band draws no cards at all.
      if (!folded.has(band.base)) grids[i].append(...cardsFor(band.stacks));
    });
    return content;
  }

  /* The type switch, drawn only when it changed so a focused button keeps focus.
     One type alone needs no switch. */
  function drawTypes() {
    const have = availableTypes();
    const html = have.length > 1 ? typeSwitchHtml(have, type, escapeHtml) : "";
    if (html === typesShown) return;
    typesEl.innerHTML = html;
    typesShown = html;
  }

  /* ---- clicks ---- */

  function openVersions(card, hit, chip) {
    const items = hit.stack.members.map((member) => ({
      id: member.id,
      label: versionLabel(member),
      date: typeof member.published === "string" ? member.published.slice(0, 10) : "",
      current: member.id === hit.model.key,
    }));
    const menu = popup.toggle(card, chip, "cu-g-vmenu", versionMenuHtml(items, escapeHtml));
    if (menu) reachOut(menu, card, el);
  }

  /* Picking a version: the card for that version takes the old one's place. */
  function pickVersion(card, hit, id) {
    popup.close();
    if (id === hit.model.key) return;
    chosen.set(hit.stack.key, id);
    const [next] = cardsFor([hit.stack]);
    card.replaceWith(next);
    next.querySelector(".cu-g-vers").focus({ preventScroll: true });
  }

  /* A click on a card's Add: put that model in the workflow. */
  function pickCard(hit, ev) {
    const added = type === "models" ? loadModel(hit) : addToPrompt(hit);
    // Adding moved focus into the node's box, and Add was drawn again. A press from
    // the keyboard (no pointer, so detail 0) gets it back, so the reader keeps their place.
    if (added && ev.detail === 0) {
      hit.el.querySelector("[data-g-add-btn]")?.focus({ preventScroll: true });
    }
  }

  /* Whether the model went into its loader. */
  function loadModel({ model, stack }) {
    const loader = currentLoader(app, model.kind);
    if (!loader) return false;
    // Marked already (some version of this model is loaded): nothing to do.
    if (stack.members.some((member) => sameModelName(loadedModel(loader), member.id))) return false;
    // The widget's own callback can throw after the value is set, so the
    // marks are repainted either way. Every card repaints: the model that was
    // loaded before loses its mark now, not on the next watch tick.
    try {
      if (!setLoaderModel(loader, model.key)) return false;
      noteLoaderUsed(loader);
      return true;
    } finally {
      paintTargets();
    }
  }

  /* Whether the prompt changed: a LoRA goes on, parked, on; an embedding is added once. */
  function addToPrompt(hit) {
    const { model, stack } = hit;
    const node = galleryTarget(app, destinations());
    if (node !== target) follow(false); // the selection moved without telling us
    if (!node) return false;
    if (type === "loras") {
      if (!cycleInNode(node, model.stem)) return false;
    } else {
      // Any version of the stack already in the prompt counts, as for models.
      if (stack.members.some((member) => embeddingIn(node, stemOf(member.id)))) return false;
      if (!addEmbeddingToNode(node, model.stem)) return false;
    }
    noteUsed(node);
    target = node;
    paintOne(hit, nodeResolver());
    return true;
  }

  /* Folding in place: only this band's cards come or go, so nothing else moves. */
  function toggleBand(band) {
    const base = band.dataset.gBand;
    const stored = toggleFolded(readFolded(type), base);
    writeStored(foldedKey(type), JSON.stringify(stored));
    const folded = stored.includes(base);
    band.toggleAttribute("data-folded", folded);
    const head = band.querySelector("[data-g-fold]");
    head.setAttribute("aria-expanded", String(!folded));
    head.setAttribute("data-collapsed", String(folded));
    band
      .querySelector(".cu-g-grid")
      .replaceChildren(...(folded ? [] : cardsFor(bandStacks.get(base))));
  }

  bandsEl.addEventListener("click", (ev) => {
    const button = ev.target.closest("button");
    if (!button || button.disabled) return;
    const { gFold, gVer, gVers, gAction, gAddBtn } = button.dataset;
    if (gFold !== undefined) return toggleBand(button.closest("[data-g-band]"));
    const card = button.closest("[data-g-key]");
    const hit = cards.get(card.dataset.gKey);
    if (!hit) return; // its model is gone; the next render takes the card away
    if (gVer !== undefined) pickVersion(card, hit, gVer);
    else if (gVers !== undefined) openVersions(card, hit, button);
    else if (gAddBtn !== undefined) pickCard(hit, ev);
    else if (gAction) {
      onAction(button, hit.model).catch((err) =>
        console.warn("[Warp Studio] Gallery action:", err)
      );
    }
  });

  // Load errors do not bubble, hence the capture.
  bandsEl.addEventListener(
    "error",
    ({ target: img }) =>
      replacePicture(img, cards.get(img.closest("[data-g-key]").dataset.gKey)?.model),
    true
  );

  typesEl.addEventListener("click", (ev) => {
    const next = ev.target.closest("[data-g-type]")?.dataset.gType;
    if (!next || next === type) return;
    type = next;
    writeStored(TYPE_KEY, type);
    facets();
    render();
    settle();
  });

  noteEl.addEventListener("click", (ev) => {
    const button = ev.target.closest("button");
    if (!button) return;
    const { gOnly, gDest, gDestOpen } = button.dataset;
    if (gOnly !== undefined) {
      onlyBase = !onlyBase;
      writeStored(ONLY_KEY, onlyBase ? "1" : "0");
      render();
      noteEl.querySelector("[data-g-only]")?.focus({ preventScroll: true });
    } else if (gDestOpen !== undefined) {
      // The picker: its list makes one of its nodes the target.
      const at = dests.findIndex((d) => d.node === target);
      const html = destinationMenuHtml(dests, at, escapeHtml);
      popup.toggle(button.closest(".cu-g-dest-wrap"), button, "cu-g-vmenu cu-g-dmenu", html);
    } else if (gDest !== undefined) {
      const picked = dests[Number(gDest)];
      popup.close();
      if (!picked) return; // taken out of the workflow while the list was open
      chooseTarget(app, picked.node);
      follow();
      noteEl.querySelector("[data-g-dest-open]")?.focus({ preventScroll: true });
    }
  });

  /* ---- keeping up with the workflow ---- */

  // Every keystroke in a prompt box fires this, so it only schedules one repaint,
  // and only for the node the marks are about.
  let markTimer = 0;
  const onPromptChanged = (ev) => {
    if (type === "models" || !target || ev.detail?.node !== target) return;
    clearTimeout(markTimer);
    markTimer = setTimeout(paintTargets, MARK_DELAY);
  };
  window.addEventListener(PROMPT_CHANGED, onPromptChanged);

  // Switching workflow tabs, or opening a subgraph, swaps the canvas's graph
  // without a selection change. Watched while the view is on screen; it ends
  // when the view is replaced or taken out of the page.
  let lastGraph = graphOf(app);
  let detached = 0;
  const watch = setInterval(() => {
    if (mounted !== token) return stop();
    if (!el.isConnected) {
      // The panel builds the view before it attaches it; give that a moment.
      if (++detached > 5) stop();
      return;
    }
    detached = 0;
    if (el.getClientRects().length === 0) return; // hidden: no work until it shows again
    const graph = graphOf(app);
    if (graph !== lastGraph) {
      lastGraph = graph;
      follow();
    } else if (type === "models") {
      paintTargets(); // a loader's own widget changes without an event
    }
  }, WATCH_EVERY);

  function stop() {
    clearInterval(watch);
    clearTimeout(markTimer);
    for (const timer of [...justDone.values(), ...askTimers.values()]) clearTimeout(timer);
    window.removeEventListener(PROMPT_CHANGED, onPromptChanged);
    popup.close();
  }

  onSelection = () => {
    if (mounted === token) follow();
  };
  follow();
  render();
  return {
    refresh,
    render,
    // For a changed arrangement or downloadable choice: the bases may differ too.
    rerender() {
      if (lib) facets();
      render();
      settle();
    },
    // The search itself is read through options.query().
    setQuery: () => render(),
    count: () => (lib ? shown : null),
    downloadableCount: () => (absent ? allowed(absent).length : 0),
    type: () => type,
    updateTarget,
    paintDownloads,
  };
}
