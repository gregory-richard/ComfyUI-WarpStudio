// The Rename view's logic without its markup: what a file's flags say, which card and
// section it is in, and what Apply would do with it.
//
// Pure on purpose, so node can test it and rename_view.js only has to draw. A `store` here
// is the view's state (createRenameStore), a `row` one file of the dry run.

const NAMED = new Set(["change", "unchanged"]);

const KEPT_REASONS = {
  "not-on-civitai": "Not on Civitai",
  "release-gone": "Release gone from Civitai",
  "not-main-file": "Not the main model file",
  "type-mismatch": "Type doesn't fit the folder",
  "kept-by-you": "Current name kept by you",
  "dry-run-again": "Run a new dry run to name it again",
  // A model file without Civitai info, listed because its folder moves to a new tag folder.
  "no-civitai-info": "No Civitai info",
};

/* Where the preview fallback found a file's info (the "found:<source>" flag), as in Updates. */
const FOUND_SOURCES = {
  "ai-toolkit": "your ai-toolkit training",
  huggingface: "Hugging Face",
  civarchive: "civarchive",
};

export function count(n) {
  return Number(n || 0).toLocaleString("en-US");
}

export function plural(n, one, many = `${one}s`) {
  return `${count(n)} ${n === 1 ? one : many}`;
}

export function fileName(path) {
  return String(path || "")
    .split(/[\\/]/)
    .pop();
}

export const isHttps = (url) => /^https:\/\//i.test(url || "");

const lower = (text) => String(text ?? "").toLowerCase();
const quoted = (items) => items.map((item) => `"${item}"`).join(", ");

/* ---- flags ---- */

/* "base-word:pony" -> ["base-word", "pony"]. */
export function flagParts(flag) {
  const [kind, ...rest] = String(flag || "").split(":");
  return [kind, rest.join(":")];
}

const hasFlag = (row, kind) => (row.flags || []).some((flag) => flagParts(flag)[0] === kind);

/* The other named rows a clash flag is about, found in the dry run's rows. */
const otherRows = (row, rows, match) =>
  rows.filter((other) => other.key !== row.key && NAMED.has(other.status) && match(other));

/* Same file name as the server judges it: exact on Linux, ignoring case on Windows and macOS (and when the server did not say). */
function collisionText({ row, rows, caseSensitive }) {
  const spelled = caseSensitive ? String : lower;
  const place = ({ folder, newStem }) => `${spelled(folder)}\n${spelled(newStem)}`;
  const mine = place(row);
  const peers = otherRows(row, rows, (other) => place(other) === mine);
  if (!peers.length) return "Another file in this folder would get the same name";
  const files = peers.length === 1 ? "Another file" : "Other files";
  return `${files} in this folder, ${quoted(peers.map((other) => other.oldStem))}, would get the same new name.`;
}

/* What two models must share to clash, as the server's _title_key: the whole name and the model type. */
function titleKey({ parts, modelType }) {
  const { creator = "", title = "", version = "", precision = "", base = "" } = parts;
  return JSON.stringify([creator, title, `${version} ${precision}`.trim(), base, modelType || ""]);
}

function titleClashText({ row, rows }) {
  const key = titleKey(row);
  const peers = otherRows(
    row,
    rows,
    (other) => other.modelId !== row.modelId && titleKey(other) === key
  );
  const titles = [...new Set(peers.map((other) => other.liveTitle || other.oldStem))];
  if (!titles.length) return "Another model by this creator gets the same title.";
  return titles.length === 1
    ? `Another model by this creator, ${quoted(titles)}, gets the same title.`
    : `Other models by this creator, ${quoted(titles)}, get the same title.`;
}

function versionClashText({ row, rows }) {
  const same = (other) =>
    ["version", "precision", "base"].every(
      (name) => (other.parts[name] ?? "") === (row.parts[name] ?? "")
    );
  const peers = otherRows(
    row,
    rows,
    (other) => other.modelId === row.modelId && other.versionId !== row.versionId && same(other)
  );
  const names = quoted([...new Set(peers.map((other) => other.oldStem))]);
  return `Another version of this model${names && `, ${names},`} gets the same version and base code; edit one of the versions.`;
}

const partWord = (name) => (name === "base" ? "base code" : name);

/* One kind of flag: its text, or a function of { arg, row, parts, rows, caseSensitive }, and
   the buttons its line offers. "block": the name cannot be applied as it is; "warn": check it. */
const block = (text) => ({ level: "block", text });
const warn = (text, action) => ({ level: "warn", text, action });
const info = (text, action) => ({ level: "info", text, action });

const FLAGS = {
  // What the naming model answered.
  invented: warn(({ arg }) =>
    /^v\d/i.test(arg)
      ? `The naming model added "${arg}", which is not in Civitai's version name, so this isn't ticked`
      : `The naming model added "${arg}", which is not in Civitai's title, version names or file names (made up, or translated), so this isn't ticked`
  ),
  "other-version": warn(
    ({ arg }) => `"${arg}" belongs to another version of this model, so this isn't ticked`
  ),
  unparsed: warn(
    "The naming model's answer could not be read, so this name is a fallback. Edit it or ask again."
  ),
  "ask-again": info("The naming model names this model again on the next dry run"),

  // The new name as a file name.
  empty: block(({ arg, row }) =>
    // Civitai's title is the card's header.
    arg === "title" && row.liveTitle
      ? "The AI gave no title. Type one, or press Ask again."
      : `The ${partWord(arg)} is empty`
  ),
  separator: block(({ arg, parts }) =>
    arg
      ? `The ${partWord(arg)} "${parts[arg] ?? ""}" contains " - "`
      : 'A part starts or ends with "-", which adds an extra " - " to the name'
  ),
  forbidden: block(
    ({ arg, parts }) =>
      `The ${partWord(arg)} "${parts[arg] ?? ""}" has a character Windows does not allow in file names`
  ),
  reserved: block(({ row }) => `"${row.newStem || ""}" is a name Windows reserves`),
  trailing: block("The new name ends with a dot or a space"),
  "non-ascii": warn(
    "The new name has emojis or non-English letters; plain letters, digits, spaces, dots and hyphens are safest"
  ),

  // Words that don't belong where they are.
  "base-word": warn(({ arg }) => `“${arg}” is a base-model name — usually it doesn't belong here`),
  "version-format": warn(({ arg }) => `Write ${arg.replace(/(\.0+)+$/, "")} instead of ${arg}`),
  "creator-in-title": warn(
    ({ arg }) => `“${arg}” is the creator's name; it doesn't belong in the title`
  ),
  "title-in-version": warn(({ arg }) => `The version repeats the title (“${arg}”)`),
  "noise-word": warn(
    ({ arg }) => `Write ${arg.startsWith("h") ? "high" : "low"} instead of ${arg}`
  ),
  "glued-name": warn(
    ({ arg }) => `“${arg}” is the model's own name; the new title doesn't keep it whole`
  ),
  "base-number": warn(({ arg }) => `“${arg}” is the base model's number, not a version`),
  "type-word": warn(
    ({ arg }) => `“${arg}” says what kind of file it is; it doesn't belong in the name`
  ),

  // Who made it.
  "creator-from-file-name": info(
    "Civitai has no creator for this model; taken from your file name"
  ),
  "maker-from-description": info(
    ({ row, parts: { creator = "" } }) =>
      // The card's header already says who uploaded it.
      row.uploader
        ? `The description names ${creator} as the model's maker, so the name starts with ${creator}.`
        : `The maker "${creator}" comes from the model's description, not the uploader`,
    "use-maker"
  ),
  "maker-unknown": warn(
    ({ row }) =>
      `This looks like an official model uploaded by ${row.uploader || "someone else"}, but the description doesn't say who made it. Set the creator yourself.`
  ),
  "maker-not-in-description": warn(
    ({ parts }) => `"${parts.creator || ""}" is not named in the description; check who made it`
  ),

  // Its base code.
  "new-base-code": info(
    ({ row, parts }) =>
      `New base code "${parts.base || ""}"${row.baseModel ? ` for ${row.baseModel}` : ""}`,
    "base-link"
  ),
  "base-conflict": warn(
    ({ arg, row }) =>
      `Civitai lists this version as ${row.baseModel || "another base"}, but its name says "${arg}"; the base in the new name may be wrong`
  ),
  "base-unsure": warn(
    ({ arg }) =>
      `Its name ends in "${arg}", the old code of more than one base type, and nothing says which it is, so it stays where it is. Pick its tag, or keep it as it is:`,
    "pick-tag"
  ),
  "base-from-folder": info(
    ({ parts }) => `Its info names no base model: the tag "${parts.base || ""}" is its folder's`
  ),
  "base-from-new-folder": info(
    ({ parts }) =>
      `Its info names no base model: the tag "${parts.base || ""}" is the one of the folder it moves to`
  ),
  "base-from-name": info(
    ({ parts }) =>
      `Its info names no base model: the tag "${parts.base || ""}" is the one its name ends in`
  ),

  // Where its info comes from.
  "file-not-in-release": info(
    "This file is not in the Civitai release (a conversion or a re-upload?)"
  ),
  found: info(
    ({ arg }) =>
      `Not on Civitai: named from ${FOUND_SOURCES[arg] || arg || "another source"}, so this isn't ticked`,
    "found-link"
  ),

  // The same name twice.
  collision: block(collisionText),
  exists: block("A file with the new name is already in the folder"),
  "title-clash": warn(titleClashText),
  "version-clash": warn(versionClashText),
};

const CLASHES = ["collision", "exists", "title-clash", "version-clash"];

/* Whether the new name clashes with another file's (shown red); other flags are warnings. */
export const hasClash = (row) => CLASHES.some((kind) => hasFlag(row, kind));

/* One flag code in plain words: {text, level, action?}.
   rows (the whole dry run, optional) lets a clash name the other file or model;
   caseSensitive (the status's word for this PC) decides which names are the same. */
export function flagInfo(flag, row, rows = [], caseSensitive = false) {
  const [kind, arg] = flagParts(flag);
  const { level, text, action } = FLAGS[kind] || warn(String(flag));
  const context = { arg, row, parts: row.parts || {}, rows, caseSensitive };
  const said = { level, text: typeof text === "function" ? text(context) : text };
  return action ? { ...said, action } : said;
}

/* ---- what a file's line says ---- */

/* Why a kept, duplicate or error row is not renamed, in words. A duplicate's
   text is only shown when its kept copy is not on the same card. */
export function reasonText(row, byKey) {
  if (row.status === "duplicate") {
    const kept = byKey.get(row.survivorKey);
    const name = kept ? kept.oldStem : fileName(row.survivorPath || row.survivorKey);
    return name ? `Extra copy of "${name}"` : "Extra copy of another file";
  }
  if (row.status === "error") return row.reason || "The lookup failed.";
  return KEPT_REASONS[row.reason] || row.reason || "Kept";
}

/* Named from info found outside Civitai: the "found:<source>" flag, or, once its
   name is applied and nothing is left to judge, the link to where it was found. */
export function isFound(row) {
  return typeof row.foundUrl === "string" || hasFlag(row, "found");
}

/* Where the Found label of a file listed without its "found:" flag (its name applied, or its own) links
   to: the page its info was found on, or "" (the flag's hint has the link otherwise). */
export function foundLink(row) {
  return isHttps(row.foundUrl) && !hasFlag(row, "found") ? row.foundUrl : "";
}

/* Whether a file's line lists its flags: a named file's, and a kept file's (flagged only when it
   needs you, base-unsure), under the reason it is kept. */
export function listsFlags(row) {
  return NAMED.has(row.status) || row.status === "kept";
}

/* What you chose for a file whose name ends in an old code two types shared (row.tagChoice: the tag
   you picked, or "" for as it is), once it is no longer held; "" while it is, or without a choice. */
export function tagChoiceText(row) {
  if (typeof row.tagChoice !== "string" || hasFlag(row, "base-unsure")) return "";
  return row.tagChoice
    ? `You picked its tag: ${row.tagChoice}. Ask again to decide anew.`
    : "You keep it as it is, under its name and where it is. Ask again to decide anew.";
}

/* The hints under a file's line, in order: {text, level, action?} as flagInfo gives them;
   a plain remark has no level. */
export function fileHints(row, card, store) {
  const hints = [];
  const say = (text, level = "") => hints.push({ text, level });
  if (NAMED.has(row.status)) {
    if (row.baseFrom === "version-name") {
      const base = row.parts.base;
      say(
        `Civitai lists this version as ${row.civitaiBaseModel || "another base"}, but its own name says ${base || "otherwise"}, so the name uses ${base || "that"}.`
      );
    }
    if (row.nameSource === "file") {
      say(
        "The naming model couldn't tell this model's versions apart, so this keeps your own name, in the scheme's shape."
      );
    }
  } else if (row.status === "duplicate") {
    // The kept copy is the line above; only an older dry run may lack it here.
    if (!card.rows.some((other) => other.key === row.survivorKey))
      say(reasonText(row, store.byKey));
    if (row.nameMatchesInfo === false) say("This name doesn't match its Civitai info.", "warn");
  } else {
    say(reasonText(row, store.byKey), row.status === "error" ? "block" : "");
  }
  if (listsFlags(row)) {
    for (const flag of row.flags || []) {
      hints.push(flagInfo(flag, row, store.rows, store.status.caseSensitive));
    }
  }
  if (tagChoiceText(row) && !isRemoving(store, row)) say(tagChoiceText(row), "info");
  return hints;
}

/* A file that only moves with its folder keeps its name (only an old code at its
   end may give way to the current tag); editing or re-asking about it would be
   undone by the next plan, so its card offers neither. */
export function canEditName(row) {
  return NAMED.has(row.status) && !row.beforeMove;
}

const TOKEN = /\s+|[A-Za-z0-9]+|[^A-Za-z0-9\s]/g;

/* The new name in pieces, {text, changed}: words and marks not in the old name
   (a longest common run of tokens, case counts) are changed. */
export function nameDiff(oldStem, newStem) {
  const a = oldStem.match(TOKEN) || [];
  const b = newStem.match(TOKEN) || [];
  const changed = new Array(b.length).fill(true);
  if (a.length * b.length <= 40000) {
    const table = Array.from({ length: a.length + 1 }, () => new Array(b.length + 1).fill(0));
    for (let i = a.length - 1; i >= 0; i -= 1) {
      for (let j = b.length - 1; j >= 0; j -= 1) {
        table[i][j] =
          a[i] === b[j] ? table[i + 1][j + 1] + 1 : Math.max(table[i + 1][j], table[i][j + 1]);
      }
    }
    for (let i = 0, j = 0; i < a.length && j < b.length; ) {
      if (a[i] === b[j]) {
        changed[j] = false;
        i += 1;
        j += 1;
      } else if (table[i + 1][j] >= table[i][j + 1]) i += 1;
      else j += 1;
    }
  }
  // A space is part of a change exactly when it sits between two changed words.
  // (Never two spaces in a row: TOKEN takes them together.)
  const marks = b.map((token, j) =>
    /^\s/.test(token) ? Boolean(changed[j - 1] && changed[j + 1]) : changed[j]
  );
  const pieces = [];
  b.forEach((token, j) => {
    const last = pieces.at(-1);
    if (last?.changed === marks[j]) last.text += token;
    else pieces.push({ text: token, changed: marks[j] });
  });
  return pieces;
}

/* ---- cards and sections ---- */

const SECTION_ORDER = ["look", "change", "unchanged", "kept"];
const lookRank = (row) => (row.status === "error" ? 0 : row.status === "duplicate" ? 1 : 2);

export function sectionOf(row) {
  // A kept file is flagged only when it needs you (base-unsure): then it needs a look.
  if (row.status === "error" || row.status === "duplicate" || row.flags?.length) return "look";
  return row.status;
}

/* A row's card: its model's, or its own for a file without a model (no Civitai info). */
export function cardIdOf(row) {
  return row.modelId ? `m:${row.modelId}` : `r:${row.key}`;
}

/* Rows of one model in card order: each extra copy right under the copy it
   duplicates (when that copy is on the card), everything else as listed. */
function cardOrder(rows) {
  const keys = new Set(rows.map((row) => row.key));
  const isExtra = (row) => row.status === "duplicate" && keys.has(row.survivorKey);
  const extras = rows.filter(isExtra);
  return rows
    .filter((row) => !isExtra(row))
    .flatMap((row) => [row, ...extras.filter((extra) => extra.survivorKey === row.key)]);
}

/* One card per model, in the order the models first appear: {id, rows, section, rank}. */
export function modelCards(rows) {
  const cards = new Map();
  for (const row of rows) {
    const id = cardIdOf(row);
    if (!cards.has(id)) cards.set(id, []);
    cards.get(id).push(row);
  }
  return [...cards].map(([id, own]) => {
    // A card goes in the most urgent section any of its rows is in.
    const sections = own.map(sectionOf);
    return {
      id,
      rows: cardOrder(own),
      section: SECTION_ORDER.find((section) => sections.includes(section)),
      rank: Math.min(...own.map(lookRank)),
    };
  });
}

/* ``pinned`` (card id -> section) keeps cards where they were shown: a decision
   (an edit, Ask again) must not send a card off to another section. */
export function groupCards(rows, pinned = new Map()) {
  const sections = { look: [], change: [], unchanged: [], kept: [] };
  for (const card of modelCards(rows)) sections[pinned.get(card.id) || card.section].push(card);
  // Errors and duplicates first: they need a decision before anything else.
  sections.look.sort((a, b) => a.rank - b.rank);
  return sections;
}

/* What a card's header and thumbnail show: the Civitai title (else the title
   parsed from the current name), the uploader, the type and the first preview. */
export function cardInfo({ rows }) {
  const first = (field) => rows.find((row) => row[field])?.[field] || "";
  const parsed = rows.find((row) => !NAMED.has(row.status) && row.parts?.title);
  const preview = rows.find((row) => row.previewUrl);
  return {
    title: first("liveTitle") || parsed?.parts.title || rows[0].oldStem,
    creator: first("uploader"),
    modelType: first("modelType"),
    previewUrl: preview?.previewUrl || "",
    previewType: preview?.previewType === "video" ? "video" : "image",
    nsfw: rows.some((row) => row.nsfw),
    folder: rows[0].folder,
  };
}

/* ---- the panel's filters ---- */

/* The rows the filters let through: {types, bases} are lists, or null for all.
   An extra copy without a base model of its own takes its kept copy's. */
export function filterRows(rows, { types, bases }, byKey) {
  if (!types && !bases) return rows;
  const baseOf = (row) => row.baseModel || byKey.get(row.survivorKey)?.baseModel || "";
  return rows.filter(
    (row) =>
      (!types || types.includes(row.modelType || "")) && (!bases || bases.includes(baseOf(row)))
  );
}

/* The filter options the rows offer: their model types and base models. */
export function rowFacets(rows) {
  const offered = (field) => [...new Set(rows.map((row) => row[field]).filter(Boolean))].sort();
  return { modelTypes: offered("modelType"), baseModels: offered("baseModel") };
}

/* The rows shown under the panel's Types/Bases filters (store.visibleKeys, set on
   every render; none set shows everything). Apply acts on shown rows only. */
export function shownRows(store) {
  const { rows, visibleKeys } = store;
  return visibleKeys ? rows.filter((row) => visibleKeys.has(row.key)) : rows;
}

/* ---- what Apply does ---- */

/* A row cannot be ticked while its new name is unsafe or impossible: it is edited first. */
export function canSelect(row) {
  return (
    row?.status === "change" &&
    !(row.flags || []).some((flag) => FLAGS[flagParts(flag)[0]]?.level === "block")
  );
}

/* Removing a copy needs the send2trash package, which a symlinked install may lack.
   An older server that does not say counts as able. */
export function canRemoveDuplicates(store) {
  return store.status?.canRemoveDuplicates !== false;
}

/* Where a file's delete toggle is kept: a duplicate's is its "remove extra copy" choice,
   any other file's a deletion. */
export const removalMarks = (store, row) =>
  row.status === "duplicate" ? store.removeDup : store.deleteKeys;

/* Whether Apply moves this file to the Recycle Bin. */
export const isRemoving = (store, row) =>
  canRemoveDuplicates(store) && removalMarks(store, row).has(row.key);

const keysOf = (rows) => rows.map((row) => row.key);

export function selectedKeys(store) {
  return keysOf(
    shownRows(store).filter(
      (row) => canSelect(row) && store.selected.get(row.key) && !store.deleteKeys.has(row.key)
    )
  );
}

export function duplicateKeys(store) {
  return keysOf(
    shownRows(store).filter((row) => row.status === "duplicate" && isRemoving(store, row))
  );
}

/* Entries the user deletes (their file and sidecars to the Recycle Bin). */
export function deleteKeys(store) {
  return keysOf(
    shownRows(store).filter((row) => row.status !== "duplicate" && isRemoving(store, row))
  );
}

/* The dry run already chose which copy is the extra one: an extra copy starts
   marked for removal when removing is possible at all, the dry run picked the
   kept copy by its name (rows of older dry runs carry no survivorPath), and
   the copies are known to be one file by a Civitai file id or a stored hash. */
function defaultRemoveDup(store) {
  if (!canRemoveDuplicates(store)) return new Set();
  const sure = (row) =>
    row.status === "duplicate" && row.survivorPath && ["file", "hash"].includes(row.sameFileBy);
  return new Set(keysOf(store.rows.filter(sure)));
}

/* The folder moves a dry run plans, one per (current folder, new folder) pair,
   the busiest first (ties keep the order the pairs first appear in). `files`
   counts the files planned to move, `moving` those Apply moves: the keys in
   `selected` (Apply's selection, selectedKeys), or all of them without one. */
export function folderMoves(rows, selected = null) {
  const moves = new Map();
  for (const row of rows) {
    if (row.status !== "change" || !row.newFolder) continue;
    const id = `${row.folder}\n${row.newFolder}`;
    if (!moves.has(id)) moves.set(id, { from: row.folder, to: row.newFolder, files: 0, moving: 0 });
    const move = moves.get(id);
    move.files += 1;
    if (!selected || selected.has(row.key)) move.moving += 1;
  }
  return [...moves.values()].sort((a, b) => b.files - a.files);
}

/* "zit → z-image-turbo · 137 files", or "· 120 of 137 files" when Apply moves fewer.
   Only the part of the two paths that differs; the tooltip has them whole. */
export function folderMoveText({ from, to, files, moving }) {
  const [old, now] = [from, to].map((path) => path.split(/[\\/]/));
  const last = Math.min(old.length, now.length) - 1;
  let same = 0;
  while (same < last && old[same] === now[same]) same += 1;
  const sep = from.includes("\\") ? "\\" : "/";
  const some = moving === files ? "" : `${count(moving)} of `;
  return `${old.slice(same).join(sep)} → ${now.slice(same).join(sep)} · ${some}${plural(files, "file")}`;
}

/* ---- the rows and the choices made for them ---- */

/* A dry run's rows as the server lists them, with the choices it suggests. */
export function setRows(store, rows) {
  store.rows = rows;
  store.byKey = new Map(rows.map((row) => [row.key, row]));
  store.selected = new Map(rows.map((row) => [row.key, Boolean(row.selected)]));
  store.removeDup = defaultRemoveDup(store);
  store.deleteKeys = new Set();
}

/* Rows a decision returned replace the old ones by key; peers whose
   collision state changed come back too. The server does not know which rows
   the user unchecked, so a row that was already selectable keeps the user's
   choice; the server's default applies only to a row that just became
   selectable, and a row that no longer is gets unchecked. */
export function replaceRows(store, rows) {
  for (const row of rows) {
    const previous = store.byKey.get(row.key);
    if (previous) store.rows[store.rows.indexOf(previous)] = row;
    else store.rows.push(row);
    store.byKey.set(row.key, row);
    if (!canSelect(row)) store.selected.set(row.key, false);
    else if (!canSelect(previous)) store.selected.set(row.key, Boolean(row.selected));
  }
}

/* The user's choices for one dry run: checkbox overrides as differences from
   the server's default `selected` (selectable rows only), the extra copies marked
   for removal and the files to delete. Null for the defaults: nothing worth storing. */
export function selectionState(store) {
  const overrides = {};
  for (const row of store.rows) {
    const on = store.selected.get(row.key);
    if (canSelect(row) && on !== Boolean(row.selected)) overrides[row.key] = on;
  }
  const { removeDup, deleteKeys: deleted } = store;
  const suggested = defaultRemoveDup(store);
  const untouched =
    !Object.keys(overrides).length &&
    !deleted.size &&
    removeDup.size === suggested.size &&
    [...removeDup].every((key) => suggested.has(key));
  return untouched ? null : { overrides, removeDup: [...removeDup], delete: [...deleted] };
}

/* Put saved choices back; a row that is gone or no longer selectable stays as it
   is (unchecked). The saved extra copies replace the default ticks: a copy the
   user unticked stays unticked; only rows still listed as extra copies get marked. */
export function restoreSelection(store, saved) {
  for (const [key, on] of Object.entries(saved.overrides)) {
    if (canSelect(store.byKey.get(key))) store.selected.set(key, Boolean(on));
  }
  const listed = (keys) => (keys || []).filter((key) => store.byKey.has(key));
  store.removeDup = new Set(
    listed(saved.removeDup).filter((key) => store.byKey.get(key).status === "duplicate")
  );
  store.deleteKeys = new Set(listed(saved.delete));
}

/* Mark files as ticked or unticked, each by its own path (row.key): copies in two folders share a fileKey. */
export function keepUnticked(unticked, rows, on) {
  for (const row of rows) {
    if (on) unticked.delete(row.key);
    else unticked.add(row.key);
  }
  return unticked;
}

/* Up to 1.3.1 the unticked files were kept by fileKey: those become the keys of the files listed now. */
export function perFileUnticked(unticked, rows) {
  const old = rows.filter(
    (row) => row.fileKey && row.fileKey !== row.key && unticked.has(row.fileKey)
  );
  keepUnticked(unticked, old, false);
  for (const row of old) unticked.delete(row.fileKey);
  return unticked;
}

/* ---- decisions ---- */

/* The decision for an inline edit, or null when nothing changed. Creator and
   title are per model; the version is per version, or per file for a version
   with several files in the list. */
export function editPayload(jobId, row, draft, rows) {
  const changed = {};
  for (const name of ["creator", "title", "version"]) {
    const next = String(draft[name] ?? "").trim();
    if (next !== String(row.parts?.[name] ?? "")) changed[name] = next;
  }
  if (!Object.keys(changed).length) return null;
  if ("version" in changed) {
    changed.versionId = row.versionId;
    const hasSibling = rows.some(
      (other) =>
        other.versionId === row.versionId &&
        other.fileKey !== row.fileKey &&
        NAMED.has(other.status)
    );
    if (hasSibling) changed.fileKey = row.fileKey;
  }
  return { jobId, modelId: row.modelId, ...changed };
}

/* The decision for that file alone, never its model's (a file without Civitai info has none):
   a tag of its code, "" to keep it as it is, or null to ask again. */
export function tagPayload(jobId, row, choice) {
  const decision = choice === null ? { askAgain: true } : { tag: choice };
  return { jobId, fileKey: row.fileKey, ...decision };
}

/* Base models to list in the Base codes section: the saved table plus the
   ones rows flag as new, with the code the naming model suggested. */
export function baseCodeEntries(baseCodes, rows) {
  const entries = new Map(
    Object.entries(baseCodes).map(([base, code]) => [
      base,
      { base, code: code ?? "", isNew: false },
    ])
  );
  for (const { baseModel: base, parts, flags } of rows) {
    if (!base || !flags?.includes("new-base-code") || entries.has(base)) continue;
    entries.set(base, { base, code: parts?.base || "", isNew: true });
  }
  return [...entries.values()].sort((a, b) => b.isNew - a.isNew || a.base.localeCompare(b.base));
}
