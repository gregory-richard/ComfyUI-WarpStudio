// The panel's Gallery: the models on disk as cards, in bands by base. A click
// puts one in the workflow: a LoRA in the prompt's list, an embedding in its
// prose, a checkpoint or diffusion model in a loader.
//
// Drawn in the panel's cu- styles, the way rename_view.js draws Rename. ComfyUI's
// app comes in through the options rather than an import, so the markup
// builders below can be tested in node.
import {
  CATEGORY_LABELS,
  NO_CATEGORY,
  arrange,
  cardKeyOf,
  cardModel,
  categoryOf,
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

/* How a model sits in its node: on, or parked (switched off with //). */
export const MARKS = {
  on: { label: "In the prompt" },
  parked: { label: "Parked in the prompt" },
};

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const escaper = (escapeHtml) => (value) => escapeHtml(value == null ? "" : String(value));

/** Only a link that opens a web page; anything else gets no ↗ at all. */
export function safeUrl(url) {
  return typeof url === "string" && /^https?:\/\//i.test(url) ? url : null;
}

/** One card, from cardModel's raw text and ui = { mark, versions, versionLabel, sort }.
 *
 * The whole card is the picture; the pill, the creator, the title and the numbers
 * lie over it, so every card is as tall as the next whatever it has to say. A
 * card without numbers keeps their row, empty. The picture only shows: Add, the
 * actions, the ↗ link and the version chip are buttons beside it.
 */
export function cardHtml(model, ui, escapeHtml) {
  const esc = escaper(escapeHtml);
  const { mark = null, versions = 1, versionLabel = "", sort = "", blur = false } = ui || {};
  const thumb = model.thumbnail
    ? `<img src="${esc(model.thumbnail)}" alt="" loading="lazy" decoding="async">`
    : `<span class="cu-g-noimg">${esc(model.stem)}</span>`;
  const badge =
    model.triggers > 0
      ? `<span class="cu-g-badge" title="${esc(plural(model.triggers, "trigger word"))}">⊕ ${esc(model.triggers)}</span>`
      : "";
  const more = model.moreBases > 0 ? ` +${model.moreBases}` : "";
  const pill = `<span class="cu-g-pill">${esc(`${model.typeLabel || ""} | ${model.base || ""}${more}`)}</span>`;
  const picture = /^https:\/\//i.test(model.creatorImage || "")
    ? `<img class="cu-g-avatar" src="${esc(model.creatorImage)}" alt="" loading="lazy" decoding="async">`
    : `<span class="cu-g-avatar">${esc(Array.from(model.creator || "")[0]?.toUpperCase() ?? "")}</span>`;
  const suffix = model.versionSuffix
    ? `<span class="cu-g-ver"> · ${esc(model.versionSuffix)}</span>`
    : "";
  const stat = (key, icon, noun, shown) => {
    const hot = sort === key ? " cu-g-hot" : "";
    const value = model.stats[key];
    return `<span class="cu-g-stat${hot}" title="${esc(`${value} ${noun}`)}"><i class="pi pi-${icon}" aria-hidden="true"></i>${esc(formatCount(shown))}</span>`;
  };
  const stats = model.stats
    ? stat("downloads", "download", "downloads", model.stats.downloads) +
      stat("comments", "comment", "comments", model.stats.comments) +
      stat("tipped", "bolt", "Buzz tipped", model.stats.tipped)
    : "";
  const likes = model.stats
    ? `<span class="cu-g-likes${sort === "likes" ? " cu-g-hot" : ""}" title="${esc(`${model.stats.likes} likes`)}"><i class="pi pi-thumbs-up" aria-hidden="true"></i>${esc(formatCount(model.stats.likes))}</span>`
    : `<span class="cu-g-likes"></span>`;
  const url = safeUrl(model.url);
  const link = url
    ? `<a class="cu-g-open" href="${esc(url)}" target="_blank" rel="noopener noreferrer" title="Open on Civitai" aria-label="${esc(`Open ${model.title} on Civitai`)}">↗</a>`
    : "";
  const chip =
    versions > 1
      ? `<button type="button" class="cu-g-vers" data-g-vers aria-haspopup="true" aria-expanded="false" aria-label="${esc(`${versions} versions, showing ${versionLabel}`)}" title="${esc(`${versions} versions`)}"><i class="pi pi-clone" aria-hidden="true"></i><span>${esc(versions)}</span></button>`
      : "";
  const marked = MARKS[mark] ? ` data-mark="${esc(mark)}"` : "";
  const blurred = blur ? ' data-mature="blur"' : "";
  return (
    `<div class="cu-g-card" data-g-key="${esc(model.card)}"${marked}${blurred}${model.missing ? " data-missing" : ""}>` +
    `<div class="cu-g-pick" title="${esc(model.stem)}">` +
    `<span class="cu-g-thumb">${thumb}</span>` +
    `<span class="cu-g-pills">${pill}</span>` +
    `<span class="cu-g-info">` +
    `<span class="cu-g-by">${picture}<span class="cu-g-creator">${esc(model.creator)}</span>${badge}</span>` +
    `<span class="cu-g-title">${esc(model.title)}${suffix}</span>` +
    `<span class="cu-g-foot"><span class="cu-g-stats">${stats}</span>${likes}</span>` +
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

/** The list a version chip opens: items are { id, label, date, current }. */
export function versionMenuHtml(items, escapeHtml) {
  const esc = escaper(escapeHtml);
  return items
    .map(
      (item) =>
        `<button type="button" class="cu-g-vitem" data-g-ver="${esc(item.id)}"${item.current ? ' aria-current="true"' : ""}>` +
        `<i class="pi pi-check cu-g-vcheck" aria-hidden="true"></i>` +
        `<span class="cu-g-vname">${esc(item.label)}</span>` +
        `<span class="cu-g-vdate">${esc(item.date)}</span></button>`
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
  const shown = TYPES.filter((type) => (types || []).includes(type));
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
    .map(
      (target, i) =>
        `<button type="button" class="cu-g-vitem" data-g-dest="${i}"${i === current ? ' aria-current="true"' : ""}>` +
        `<i class="pi pi-check cu-g-vcheck" aria-hidden="true"></i>` +
        `<span class="cu-g-vname" title="${esc(target.label)}">${esc(target.label)}</span></button>`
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
  const canvas = app?.canvas;
  if (!canvas || typeof canvas !== "object" || hooked.has(canvas)) return;
  hooked.add(canvas);
  const previous = canvas.onSelectionChange;
  canvas.onSelectionChange = function (...args) {
    const result = typeof previous === "function" ? previous.apply(this, args) : undefined;
    onSelection?.();
    return result;
  };
}

const graphOf = (app) => app?.canvas?.graph ?? app?.graph ?? null;

/* ---------------------------------------------------------------- the view */

/* options: { escapeHtml, app, filter() -> { bases }, query() -> string,
     categories() -> the ticked category keys ("" is No category), or null for all,
     arrange() -> { groupBy, sort }, stats() -> Map of model id to the check's numbers (see model_stats),
     includeDownloadable() -> boolean,
     onFacets(facets), onCount(), downloads() -> Map, canTrash() -> boolean,
     onDownload(name), onStop(requestId), onDelete(name, kind) -> Promise<"" | error> }
   Every option is optional; a missing one means its plain default.
   Returns { refresh, render, rerender, setQuery, count, downloadableCount, type,
     updateTarget, paintDownloads }. */
export function renderGalleryView(el, options) {
  const esc = escaper(options.escapeHtml);
  const app = options.app;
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
  let query = "";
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
  let openMenu = null; // { card, menu, chip }

  /* ---- what is listed ---- */

  function listOf(which) {
    if (!lib) return [];
    if (which !== "loras") return lib[which] || [];
    if (!absent || !options.includeDownloadable?.()) return lib.loras;
    const have = new Set(lib.loras.map((entry) => entry.id));
    return [...lib.loras, ...absent.filter((entry) => !have.has(entry.id))];
  }

  // The Mature content setting: "hide" takes a mature model out of every list and count here.
  const matureMode = () => String(options.matureMode?.() || "show");
  const allowed = (entries) =>
    matureMode() === "hide" ? entries.filter((entry) => !isMature(entry)) : entries;
  const listed = () => allowed(listOf(type));
  // Counted as cards, so the versions of one model are one.
  const hiddenModels = () =>
    matureMode() === "hide" ? stackEntries(listOf(type).filter(isMature)).length : 0;
  const availableTypes = () => TYPES.filter((t) => lib && lib[t].length > 0);

  function pickType() {
    const have = availableTypes();
    if (!have.includes(type)) type = have.includes("loras") ? "loras" : have[0] || "loras";
  }

  const facets = () => options.onFacets?.(galleryFacets(listed(), options.stats?.()));

  /* ---- the version a stack shows ---- */

  function shownOf(stack) {
    const id = chosen.get(stack.key);
    return stack.members.find((member) => member.id === id) || stack.members[0];
  }

  /* ---- target and marks ---- */

  // The Prompt + LoRAs nodes on screen, in the picker's order and by their group's name.
  const destinations = () =>
    reachableTargets(listTargets(app?.rootGraph ?? app?.graph), promptNodesOf(app));

  function stateIn(node, member) {
    if (type === "loras") return markIn(node, stemOf(member.id));
    if (type === "embeddings") return embeddingIn(node, stemOf(member.id)) ? "on" : null;
    return sameModelName(loadedModel(node), member.id) ? "on" : null;
  }

  /* The strongest state of any version in the stack: on, then parked, then none. */
  function markOf(hit, nodeOf) {
    const node = nodeOf(hit.model.kind);
    if (!node) return null;
    let best = null;
    for (const member of hit.stack.members) {
      const state = stateIn(node, member);
      if (state === "on") return "on";
      if (state === "parked") best = "parked";
    }
    return best;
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
    const any =
      loaderNodesOf(app, "checkpoints").length + loaderNodesOf(app, "diffusion_models").length;
    return { node: "", why: any ? COPY.pickLoader : COPY.noLoader };
  }

  function paintOne(hit, nodeOf) {
    const mark = markOf(hit, nodeOf);
    if (mark !== hit.mark) {
      hit.mark = mark;
      if (mark) hit.el.dataset.mark = mark;
      else delete hit.el.dataset.mark;
    }
    // A card that is not on this drive has nothing to add; Download is its button.
    const slot = hit.el.querySelector("[data-g-add]");
    if (!slot) return;
    const html = hit.el.hasAttribute("data-missing")
      ? ""
      : addButtonHtml(
          { type, mark, ...nodeName(nodeOf(hit.model.kind), hit.model.kind) },
          options.escapeHtml
        );
    if (html !== hit.add) {
      hit.add = html;
      slot.innerHTML = html;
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
    let html = "";
    if (lib) {
      let has;
      let count;
      if (type === "models") {
        has = Boolean(currentLoader(app, "checkpoints") || currentLoader(app, "diffusion_models"));
        count =
          loaderNodesOf(app, "checkpoints").length + loaderNodesOf(app, "diffusion_models").length;
      } else {
        has = Boolean(target);
        count = promptNodesOf(app).length;
        dests = destinations();
      }
      // The picker and the base filter share the line; with neither, the note says why.
      let parts = "";
      if (type !== "models" && dests.length) {
        const at = dests.findIndex((d) => d.node === target);
        parts += destinationHtml(dests, at, options.escapeHtml);
      }
      if (type !== "models" && connected && fitting.size > 0) {
        parts += onlyBaseHtml(connected.name, onlyBase, options.escapeHtml);
      }
      html = parts || targetHtml(type, has, count, options.escapeHtml);
    }
    if (html !== noteShown) {
      noteEl.innerHTML = html;
      noteShown = html;
    }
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
    let base = null;
    if (target && lib) {
      try {
        base = await connectedBase(target);
      } catch {
        base = null;
      }
    }
    if (seq !== targetSeq) return { redraw: false, baseChanged: false }; // a newer call has the answer
    // A model decides the workflow, so there is no band that fits it.
    const next =
      lib && type !== "models" ? new Set(fittingFamilies(listed(), base).keys()) : new Set();
    const before = fitTitle();
    const baseChanged =
      (base ? describeBase(base) : "") !== (connected ? describeBase(connected) : "");
    const same = next.size === fitting.size && [...next].every((name) => fitting.has(name));
    connected = base;
    fitting = next;
    drawNote(); // the base filter names the base just found
    return { redraw: !same || fitTitle() !== before, baseChanged };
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

  /* For callers that do not wait: the canvas hook, a click, the workflow watch.
     A changed base reorders the bands, but never on a click: the cards under
     the cursor stay put. */
  function follow(reorder = true) {
    updateTarget()
      .then(({ baseChanged }) => {
        if (reorder && baseChanged) render();
      })
      .catch((err) => console.warn("[Warp Studio] Gallery target:", err));
  }

  /* ---- loading ---- */

  async function loadAbsent() {
    try {
      absent = await missingLoras();
      absentError = "";
    } catch (err) {
      absent = null;
      absentError = `${COPY.missingFailed} ${err?.message || err}`;
    }
    isMature = matureTest(everyEntry());
  }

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
    const run = (async () => {
      try {
        if (lib) forget();
        const [lorasList, modelsList, embeddingsList] = await Promise.all([
          loras(),
          // An older server has no models index, and that is no reason for the rest to fail.
          models().catch(() => []),
          embeddings().catch(() => []),
        ]);
        if (seq !== generation) return; // a newer load has the answer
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
      if (seq !== generation) return;
      render();
      // The missing list is the slow one; it fills in behind the first paint.
      loadAbsent()
        .then(() => {
          if (seq !== generation) return;
          options.onCount?.();
          if (options.includeDownloadable?.() && type === "loras") {
            facets();
            return updateTarget().then(() => render());
          }
        })
        .catch((err) => console.warn("[Warp Studio] Gallery:", err));
    })().finally(() => {
      if (loading === run) loading = null;
    });
    loading = run;
    return run;
  }

  /* ---- rendering ---- */

  function fragment(html) {
    const template = document.createElement("template");
    template.innerHTML = html;
    return template.content;
  }

  function scroller() {
    for (let node = el.parentElement; node; node = node.parentElement) {
      if (/(auto|scroll)/.test(getComputedStyle(node).overflowY)) return node;
    }
    return document.scrollingElement;
  }

  /* ---- downloads and delete, painted in place ---- */

  // All of these go by the card's key.
  const painted = new Map(); // key -> the download state last painted, for "just downloaded"
  const justDone = new Set();
  const asking = new Map(); // key -> "confirming" | "deleting"
  const askTimers = new Map();
  const doneTimers = new Set();
  const notes = new Map(); // key -> why a delete failed

  function paintCard(hit) {
    const key = hit.model.card;
    const record = options.downloads?.().get(galleryKey(hit.model.key));
    const state = slotState(record);
    const before = painted.get(key);
    if (state === "done" && (before === "waiting" || before === "downloading")) {
      justDone.add(key);
      const timer = setTimeout(() => {
        doneTimers.delete(timer);
        justDone.delete(key);
        paintDownloads();
      }, DONE_FOR);
      doneTimers.add(timer);
    }
    painted.set(key, state);
    const ask = asking.get(key);
    const html = galleryActionHtml(
      hit.model,
      record,
      {
        canTrash: Boolean(options.canTrash?.()),
        confirming: ask === "confirming",
        deleting: ask === "deleting",
      },
      options.escapeHtml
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
    const confirming = ask === "confirming";
    // Delete's question is said in words over the picture, in red, until it lapses.
    const text =
      notes.get(key) || galleryStateText(record, { justDone: justDone.has(key), confirming });
    const bad = Boolean(notes.get(key)) || state === "error" || confirming;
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

  async function onAction(button, hit) {
    const { card: key, key: name, kind } = hit.model;
    const action = button.dataset.gAction;
    if (action === "download") {
      await options.onDownload?.(name);
    } else if (action === "stop") {
      await options.onStop?.(button.dataset.requestId || "");
    } else if (action === "source") {
      await options.onSource?.(name, kind);
    } else if (action === "delete") {
      const ask = asking.get(key);
      if (ask === "deleting") return;
      if (ask !== "confirming") {
        notes.delete(key);
        setAsking(key, "confirming");
        askTimers.set(
          key,
          setTimeout(() => setAsking(key, null), CONFIRM_FOR)
        );
        return;
      }
      setAsking(key, "deleting");
      const failure = await options.onDelete?.(name, kind);
      if (failure) notes.set(key, failure);
      // Success: the refresh has run and removed the card. Never repaint Delete under the
      // cursor in between; only an error, or a card the server kept, turns it back.
      if (failure || cards.has(key)) setAsking(key, null);
      else asking.delete(key);
    }
    paintDownloads();
  }

  /* One card for each stack, showing the version the stack is set to. A card is
     rebuilt only when what it draws changed; its mark is painted separately. */
  function cardsFor(stacks) {
    const nodeOf = nodeResolver();
    const { sort = "name" } = options.arrange?.() || {};
    const stats = options.stats?.();
    const wanted = stacks.map((stack) => {
      const member = shownOf(stack);
      const model = cardModel(
        member,
        member.model_id ? stats?.get?.(String(member.model_id)) : null
      );
      const ui = {
        mark: null,
        versions: stack.members.length,
        versionLabel: versionLabel(member),
        sort,
        blur: matureMode() === "blur" && isMature(member),
      };
      return { stack, model, html: cardHtml(model, ui, options.escapeHtml) };
    });
    const fresh = [];
    for (const item of wanted) {
      const hit = cards.get(item.model.card);
      if (hit && hit.html === item.html) {
        hit.model = item.model;
        hit.stack = item.stack;
        paintOne(hit, nodeOf); // it may have sat out of the page while the prompt changed
      } else fresh.push(item);
    }
    if (fresh.length) {
      // One parse for every new card, not one per card.
      const built = [...fragment(fresh.map((item) => item.html).join("")).children];
      fresh.forEach(({ stack, model, html }, i) => {
        const hit = {
          html,
          el: built[i],
          model,
          stack,
          mark: null,
          add: null,
          act: null,
          text: null,
        };
        cards.set(model.card, hit);
        paintCard(hit);
        paintOne(hit, nodeOf);
      });
    }
    return wanted.map((item) => cards.get(item.model.card).el);
  }

  /* The bands that exist whatever the filters hide: bases, or categories by label. */
  const foldedNow = (all, groupBy) => {
    const stats = options.stats?.();
    const name = (entry) => {
      if (groupBy !== "category") return groupOf(entry);
      const key = categoryOf({ members: [entry] }, stats);
      return key ? CATEGORY_LABELS[key] : NO_CATEGORY;
    };
    return foldedIn(readFolded(type), new Set(all.map(name)));
  };

  function render() {
    closeMenu();
    const box = el.isConnected ? scroller() : null;
    const top = box ? box.scrollTop : 0;
    let content;
    bandStacks = new Map();
    drawTypes();
    drawNote();
    if (!lib) {
      shown = 0;
      content = error
        ? fragment(`<div class="cu-g-error">${esc(`Could not load the gallery: ${error}`)}</div>`)
        : fragment(
            `<div class="cu-loading-note"><span class="cu-spinner" aria-hidden="true"></span>${esc(COPY.loading)}</div>`
          );
    } else {
      const inType = listOf(type);
      const all = allowed(inType);
      const filter = options.filter?.() || {};
      const visible = filterEntries(all, {
        query: typeof options.query === "function" ? options.query() || "" : query,
        bases: filter.bases ?? null,
        categories: options.categories?.() ?? null,
        stats: options.stats?.(),
      });
      // A file that is not on this drive has no sibling versions: it stands alone.
      const stacks = [
        ...stackEntries(visible.filter((entry) => !entry.missing)),
        ...visible
          .filter((entry) => entry.missing)
          .map((entry) => ({ key: `file:${cardKeyOf(entry)}`, members: [entry] })),
      ];
      const kept = filtering()
        ? stacks.filter((stack) => fitting.has(groupOf(stack.members[0])))
        : stacks;
      shown = kept.length;
      if (!kept.length) {
        content = fragment(
          `<div class="cu-empty">${esc(inType.length ? COPY.empty : COPY.none[type])}</div>`
        );
      } else {
        const { groupBy = "base", sort = "name" } = options.arrange?.() || {};
        const folded = groupBy === "none" ? new Set() : foldedNow(all, groupBy);
        const bands = arrange(kept, { groupBy, sort, fitting, stats: options.stats?.() });
        const title = fitTitle();
        content = fragment(
          bands
            .map((band) =>
              bandHtml(
                { base: band.base, entries: band.stacks },
                {
                  fits: band.fits,
                  quiet: fitting.size > 0 && !band.fits,
                  folded: folded.has(band.base),
                  fitTitle: title,
                  noun: NOUN[type],
                },
                options.escapeHtml
              )
            )
            .join("")
        );
        const grids = content.querySelectorAll(".cu-g-grid");
        bands.forEach((band, i) => {
          bandStacks.set(band.base, band.stacks);
          // A folded band draws no cards at all.
          if (!folded.has(band.base)) grids[i].append(...cardsFor(band.stacks));
        });
      }
    }
    const hidden = matureNotice(hiddenModels());
    if (hidden) content.append(fragment(`<div class="cu-mature-note">${esc(hidden)}</div>`));
    if (lib && absentError && type === "loras" && options.includeDownloadable?.()) {
      content.prepend(fragment(`<div class="cu-g-error">${esc(absentError)}</div>`));
    }
    bandsEl.replaceChildren(content);
    if (box && box.scrollTop !== top) box.scrollTop = top;
    options.onCount?.();
  }

  /* The type switch, drawn only when it changed so a focused button keeps focus.
     One type alone needs no switch. */
  function drawTypes() {
    const have = availableTypes();
    const html = have.length > 1 ? typeSwitchHtml(have, type, options.escapeHtml) : "";
    if (html !== typesShown) {
      typesEl.innerHTML = html;
      typesShown = html;
    }
  }

  /* ---- version lists ---- */

  function closeMenu() {
    if (!openMenu) return;
    openMenu.menu.remove();
    openMenu.chip?.setAttribute("aria-expanded", "false");
    openMenu = null;
    document.removeEventListener("click", onOutside, true);
    document.removeEventListener("keydown", onEscape, true);
  }

  function onOutside(ev) {
    if (openMenu && !openMenu.card.contains(ev.target)) closeMenu();
  }

  function onEscape(ev) {
    if (ev.key !== "Escape" || !openMenu) return;
    const chip = openMenu.chip;
    closeMenu();
    chip?.focus({ preventScroll: true });
  }

  function openVersions(card, hit, chip) {
    const same = openMenu?.card === card;
    closeMenu();
    if (same) return;
    const items = hit.stack.members.map((member) => ({
      id: member.id,
      label: versionLabel(member),
      date: typeof member.published === "string" ? member.published.slice(0, 10) : "",
      current: member.id === hit.model.key,
    }));
    const menu = document.createElement("div");
    menu.className = "cu-g-vmenu";
    menu.setAttribute("role", "group");
    menu.innerHTML = versionMenuHtml(items, options.escapeHtml);
    card.append(menu);
    // The list may reach over the cards beside it, toward the side with more room,
    // so a long name shows whole; never past the gallery's edge.
    const box = el.getBoundingClientRect();
    const at = card.getBoundingClientRect();
    const toRight = box.right - at.left - 12;
    const toLeft = at.right - box.left - 12;
    if (toRight >= toLeft) {
      menu.style.left = "6px";
      menu.style.right = "auto";
    }
    const room = Math.max(toRight, toLeft);
    if (room > 0) menu.style.maxWidth = `${Math.floor(room)}px`;
    chip.setAttribute("aria-expanded", "true");
    openMenu = { card, menu, chip };
    document.addEventListener("click", onOutside, true);
    document.addEventListener("keydown", onEscape, true);
    (menu.querySelector("[aria-current]") || menu.firstElementChild)?.focus({
      preventScroll: true,
    });
  }

  /* Picking a version: the card for that version takes the old one's place. */
  function pickVersion(card, hit, id) {
    closeMenu();
    if (id === hit.model.key) return;
    chosen.set(hit.stack.key, id);
    const [next] = cardsFor([hit.stack]);
    card.replaceWith(next);
    next.querySelector(".cu-g-vers")?.focus({ preventScroll: true });
  }

  /* ---- events ---- */

  /* After a deliberate change of what is listed: draw it now, then reorder the
     bands if the set that fits this workflow turned out different. */
  function settle() {
    retarget()
      .then(({ redraw }) => {
        if (redraw) render();
      })
      .catch((err) => console.warn("[Warp Studio] Gallery target:", err));
  }

  /* A click on a card's Add: put that model in the workflow. */
  function pickCard(hit, ev) {
    if (hit.model.missing) return; // not on this drive: nothing to use
    if (type === "models") {
      const loader = currentLoader(app, hit.model.kind);
      if (!loader) return;
      // Marked already (some version of this model is loaded): nothing to do.
      if (hit.stack.members.some((member) => sameModelName(loadedModel(loader), member.id))) return;
      // The widget's own callback can throw after the value is set, so the
      // marks are repainted either way. Every card repaints: the model that was
      // loaded before loses its mark now, not on the next watch tick.
      try {
        if (!setLoaderModel(loader, hit.model.key)) return;
        noteLoaderUsed(loader);
      } finally {
        paintTargets();
      }
    } else {
      const node = galleryTarget(app, destinations());
      if (node !== target) follow(false); // the selection moved without telling us
      if (!node) return;
      if (type === "embeddings") {
        // Any version of the stack already in the prompt counts, as for models.
        if (hit.stack.members.some((member) => embeddingIn(node, stemOf(member.id)))) return;
        if (!addEmbeddingToNode(node, hit.model.stem)) return;
      } else if (!cycleInNode(node, hit.model.stem)) return;
      noteUsed(node);
      target = node;
      paintOne(hit, nodeResolver());
    }
    // Adding moved focus into the node's box, and Add was drawn again. A press from
    // the keyboard (no pointer, so detail 0) gets it back, so the reader keeps their place.
    if (ev.detail === 0) hit.el.querySelector("[data-g-add-btn]")?.focus({ preventScroll: true });
  }

  bandsEl.addEventListener("click", (ev) => {
    const at = ev.target instanceof Element ? ev.target : null;
    if (!at) return;
    const card = at.closest("[data-g-key]");
    const hit = card ? cards.get(card.dataset.gKey) : null;
    const chip = at.closest("[data-g-vers]");
    const item = at.closest("[data-g-ver]");
    const add = at.closest("[data-g-add-btn]");
    const action = at.closest("[data-g-action]");
    const fold = at.closest("[data-g-fold]");
    if (fold) return toggleBand(fold.closest("[data-g-band]"));
    if (!card || !hit) return;
    if (item) return pickVersion(card, hit, item.dataset.gVer);
    if (chip) return openVersions(card, hit, chip);
    if (action) {
      // The action buttons are siblings of the face, so these clicks never reach its pick.
      if (action.disabled) return;
      onAction(action, hit).catch((err) => console.warn("[Warp Studio] Gallery action:", err));
      return;
    }
    if (add && !add.disabled) pickCard(hit, ev);
  });

  /* Folding in place: only this band's cards come or go, so nothing else moves. */
  function toggleBand(band) {
    const base = band?.dataset.gBand;
    if (base == null || !bandStacks.has(base)) return;
    const stored = toggleFolded(readFolded(type), base);
    writeStored(foldedKey(type), JSON.stringify(stored));
    const now = stored.includes(base);
    band.toggleAttribute("data-folded", now);
    const head = band.querySelector("[data-g-fold]");
    head?.setAttribute("aria-expanded", String(!now));
    head?.setAttribute("data-collapsed", String(now));
    const grid = band.querySelector(".cu-g-grid");
    if (now) grid.replaceChildren();
    else grid.append(...cardsFor(bandStacks.get(base)));
  }

  typesEl.addEventListener("click", (ev) => {
    const button = ev.target instanceof Element ? ev.target.closest("[data-g-type]") : null;
    const next = button?.dataset.gType;
    if (!next || next === type || !TYPES.includes(next)) return;
    type = next;
    writeStored(TYPE_KEY, type);
    facets();
    render();
    settle();
  });

  /* The picker: its button opens the list of nodes, an item makes that node the
     target. The list closes the way a card's version list does. */
  function openDestinations(wrap, chip) {
    const same = openMenu?.card === wrap;
    closeMenu();
    if (same || !dests.length) return;
    const current = dests.findIndex((d) => d.node === target);
    const menu = document.createElement("div");
    menu.className = "cu-g-vmenu cu-g-dmenu";
    menu.setAttribute("role", "group");
    menu.innerHTML = destinationMenuHtml(dests, current, options.escapeHtml);
    wrap.append(menu);
    chip.setAttribute("aria-expanded", "true");
    openMenu = { card: wrap, menu, chip };
    document.addEventListener("click", onOutside, true);
    document.addEventListener("keydown", onEscape, true);
    (menu.querySelector("[aria-current]") || menu.firstElementChild)?.focus({
      preventScroll: true,
    });
  }

  noteEl.addEventListener("click", (ev) => {
    const at = ev.target instanceof Element ? ev.target : null;
    if (at?.closest("[data-g-only]")) {
      onlyBase = !onlyBase;
      writeStored(ONLY_KEY, onlyBase ? "1" : "0");
      render();
      noteEl.querySelector("[data-g-only]")?.focus({ preventScroll: true });
      return;
    }
    const item = at?.closest("[data-g-dest]");
    if (item) {
      const picked = dests[Number(item.dataset.gDest)];
      closeMenu();
      if (!picked) return;
      chooseTarget(app, picked.node);
      follow();
      noteEl.querySelector("[data-g-dest-open]")?.focus({ preventScroll: true });
      return;
    }
    const chip = at?.closest("[data-g-dest-open]");
    if (chip) openDestinations(chip.closest(".cu-g-dest-wrap"), chip);
  });

  // A thumbnail that fails to load becomes the quiet stem box, in the same space.
  // Load errors do not bubble, hence the capture.
  bandsEl.addEventListener(
    "error",
    (ev) => {
      const img = ev.target;
      if (!(img instanceof HTMLImageElement)) return;
      if (img.classList.contains("cu-g-avatar")) {
        // A dead avatar falls back to what a creator without one gets: the initial.
        const hitCard = cards.get(img.closest("[data-g-key]")?.dataset.gKey);
        const initial = document.createElement("span");
        initial.className = "cu-g-avatar";
        initial.textContent = Array.from(hitCard?.model.creator || "")[0]?.toUpperCase() ?? "";
        img.replaceWith(initial);
        return;
      }
      if (!img.closest(".cu-g-thumb")) return;
      const hit = cards.get(img.closest("[data-g-key]")?.dataset.gKey);
      const blank = document.createElement("span");
      blank.className = "cu-g-noimg";
      blank.textContent = hit?.model.stem || "";
      img.replaceWith(blank);
    },
    true
  );

  /* ---- keeping up with the workflow ---- */

  // Every keystroke in a prompt box fires this, so it only schedules one repaint,
  // and only for the node the marks are about.
  let markTimer = 0;
  const onPromptChanged = (ev) => {
    if (type === "models" || !target || ev?.detail?.node !== target) return;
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
    for (const timer of doneTimers) clearTimeout(timer);
    doneTimers.clear();
    for (const timer of askTimers.values()) clearTimeout(timer);
    askTimers.clear();
    window.removeEventListener(PROMPT_CHANGED, onPromptChanged);
    closeMenu();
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
    setQuery(next) {
      query = String(next ?? "");
      render();
    },
    count: () => (lib ? shown : null),
    downloadableCount: () => (absent ? allowed(absent).length : 0),
    type: () => type,
    updateTarget,
    paintDownloads,
  };
}
