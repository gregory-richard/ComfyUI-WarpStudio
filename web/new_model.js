// Download a new model: paste a Civitai link, see the suggested name and folder, download.
//
// The server reads the link (/new-model/look) and names the model (/new-model/name):
// at once from what it knows, then with the naming model, which waits behind a running
// workflow. This box shows both, lets the user change them, and queues the download
// with the cards' own (/downloads, source "new"). The markup builders and
// rules are pure and take the panel's escapeHtml last; openNewModelBox is the only
// part that touches the page.

import { downloadRing, percent, recordMessage, waitingText } from "./model_actions.js";
import { flagInfo } from "./rename_view.js";
import { fileSize, paidChip, sizedImage } from "./updates_card.js";

export const NEW_MODEL_COPY = {
  button: "Download a new model from a link",
  title: "Download a new model",
  link: "Paste a Civitai link",
  intro: "Copy a model's link on Civitai and paste it here.",
  lookUp: "Look up",
  looking: "Asking Civitai…",
  naming:
    "The naming model is improving this name. You can download now: it finishes the name on the way.",
  namingWaits:
    "The naming model improves this name once your running workflow is done. You can download now: it finishes the name on the way.",
  namingRest:
    "The naming model is still improving the parts you didn't change. Download uses the name shown.",
  namingFirst: "The name is filled in for you. You can download now: the file is named on the way.",
  namingComing: "The rest of the name is on its way.",
  namingPlace: "filled in for you…",
  download: "Download",
  close: "Close",
  noVersion: "Civitai lists no version of this model.",
  noFile: "Civitai lists no model file for this version.",
  noFolder: "ComfyUI has no model folder for this file.",
  owned: (file) => `You already have this file: ${file.name}, in ${file.label}.`,
  restore: (file) =>
    `Only its info file is left (${file.name}, in ${file.label}). Download puts the model back beside it, under that name.`,
  paidElse: "Another version is free.",
  have: "You have",
  archived: "in your archive",
  noKey:
    "No Civitai API key is set. Some models can't be downloaded without one (Settings, Warp Studio, Civitai Network).",
  madeFolder: "new folder",
  also: (names) => `You also have ${names}`,
  show: "Show in Updates",
  showTip: "Its card lists every version you have: delete or archive the ones you don't need",
  hidden: "Mature picture hidden",
  sources: {
    ai: "Named by the naming model.",
    yours: "Named as you named it before.",
    check: "Named as the last check suggested.",
    plain: "No naming model is set up, so these are Civitai's own words.",
    civitai: "This type keeps Civitai's file name.",
  },
};

const PICTURE_WIDTH = 320;
const SHOWN_REQUESTS = 5;
const SEPARATOR = " - ";
// Windows refuses these in a file name.
const FORBIDDEN = new Set('<>:"/\\|?*');
const hasForbidden = (text) => [...text].some((ch) => FORBIDDEN.has(ch) || ch < " ");
const TYPE_NAMES = { TextualInversion: "Embedding", LORA: "LoRA" };

/* A part of a name as the server keeps it: lowercase, single spaces. */
export const formatPart = (text) =>
  String(text ?? "")
    .split(/\s+/)
    .filter(Boolean)
    .join(" ")
    .toLowerCase();

const extension = (name) => /\.[^.]+$/.exec(String(name || ""))?.[0] || "";
const lastFolder = (path) =>
  String(path || "")
    .split(/[\\/]/)
    .pop();

export const versionOf = (found, choice) =>
  (found?.versions || []).find((version) => version.versionId === choice?.versionId) || null;
export const fileOf = (found, choice) =>
  (versionOf(found, choice)?.files || []).find((file) => file.id === choice?.fileId) || null;

/* The folders to pick from: every one the library has, and the suggested one when it is still to be made. */
export function folderOptions(found, choice) {
  const folders = [...(found?.folders || [])];
  const place = choice?.place;
  if (place?.new) folders.unshift(place);
  return folders;
}

const folderOf = (found, choice) =>
  folderOptions(found, choice).find((folder) => folder.path === choice.folder) || null;

/* A folder that is still to be made is named after the tag: it follows the tag as it is typed. */
export function placeForTag(place, tag) {
  if (!place?.new || !tag) return place;
  const cut = (path) => path.slice(0, path.length - lastFolder(path).length);
  // Kept from the start: a slash typed into the tag must not move the folder.
  const parent = place.parent || { path: cut(place.path), label: cut(place.label) };
  if (hasForbidden(tag)) return { ...place, parent };
  return { ...place, parent, path: parent.path + tag, label: parent.label + tag };
}

/* What the box starts with for a version, and for another file of it: nothing typed yet. */
export function choiceFor(found, versionId, fileId = "") {
  const version = versionOf(found, { versionId });
  const id = fileId || version?.fileId || "";
  const place = version?.files.find((file) => file.id === id)?.place || null;
  return {
    versionId,
    fileId: id,
    place,
    folder: place?.path || "",
    creator: "",
    title: "",
    version: "",
    fileName: "",
    tag: version?.tag || "",
    // The name to keep, and until it is there the first one, without the naming model.
    name: null,
    draft: null,
    // The fields typed into: a name that arrives later leaves them alone.
    typed: [],
  };
}

/* Another file of the same version: what was typed stays. */
export function withFile(found, choice, fileId) {
  let next = choiceFor(found, choice.versionId, fileId);
  for (const field of choice.typed) {
    const sameKind = next.place?.modelType === choice.place?.modelType;
    if (field !== "folder" || sameKind) next = withTyped(next, field, choice[field]);
  }
  return next;
}

/* The suggested name put into every field nobody typed into. */
export function withName(found, choice, name) {
  const next = { ...choice, name, draft: null };
  for (const field of ["creator", "title", "version", "fileName", "tag"]) {
    if (!choice.typed.includes(field) && typeof name[field] === "string") next[field] = name[field];
  }
  if (next.tag !== choice.tag && !choice.typed.includes("folder")) {
    // The version's own name says another base than Civitai lists: its files go to that base's folder.
    const home = (found?.folders || []).find(
      (folder) => lastFolder(folder.path).toLowerCase() === next.tag
    );
    if (home) next.folder = home.path;
  }
  return next;
}

/* The first name, shown while the naming model works on a better one. */
export const withDraft = (found, choice, draft) => ({
  ...withName(found, choice, draft),
  name: null,
  draft,
});

/* One field typed into. */
export function withTyped(choice, field, value) {
  const next = { ...choice, [field]: value, typed: [...new Set([...choice.typed, field])] };
  if (field === "tag") {
    const place = placeForTag(choice.place, formatPart(value));
    if (choice.place && choice.folder === choice.place.path) next.folder = place.path;
    next.place = place;
  }
  return next;
}

/* Whether the version's file can be had now, and why not:
   { kind: "ready" | "restore" | "owned" | "blocked", text }. */
export function situation(found, choice, formatDate = (iso) => iso) {
  const version = versionOf(found, choice);
  if (!version) return { kind: "blocked", text: NEW_MODEL_COPY.noVersion };
  const file = fileOf(found, choice);
  if (file?.owned && !file.owned.infoOnly)
    return { kind: "owned", text: NEW_MODEL_COPY.owned(file.owned) };
  const paid = paidChip(version, { formatDate });
  if (paid) {
    const free = found.versions.some(
      (other) => !other.paid && other.files.some((entry) => entry.checked)
    );
    return {
      kind: "blocked",
      text: free ? `${paid.title} ${NEW_MODEL_COPY.paidElse}` : paid.title,
    };
  }
  if (!file) return { kind: "blocked", text: NEW_MODEL_COPY.noFile };
  if (!file.checked) return { kind: "blocked", text: file.reason };
  if (file.owned) return { kind: "restore", text: NEW_MODEL_COPY.restore(file.owned) };
  if (!choice.folder) return { kind: "blocked", text: NEW_MODEL_COPY.noFolder };
  return { kind: "ready", text: "" };
}

/* Nothing typed and at most a first name: the server names the file as it downloads it. */
const unnamed = (choice) =>
  !choice.name && !choice.typed.some((field) => field !== "folder" && field !== "tag");

function partProblem(choice, field) {
  const text = formatPart(choice[field]);
  if (!text && field !== "version") return `Type a ${field}.`;
  if (hasForbidden(text))
    return `The ${field} has a character Windows does not allow in file names.`;
  if (` ${text} `.includes(SEPARATOR))
    return `The ${field} has a " - " too many: it separates the parts of a name.`;
  return "";
}

/* What is wrong with the name as it stands, or "". The server checks it again. */
export function nameProblem(choice) {
  if (unnamed(choice)) return choice.typed.includes("tag") ? partProblem(choice, "tag") : "";
  if (choice.name?.fileName !== undefined) {
    const name = String(choice.fileName || "").trim();
    if (!name) return "Type a file name.";
    return hasForbidden(name) ? "The file name has a character Windows does not allow." : "";
  }
  const problems = ["creator", "title", "version", "tag"].map((field) =>
    partProblem(choice, field)
  );
  return problems.find(Boolean) || "";
}

/* The file's whole name as it will be on disk; "" while there is none. */
export function wholeName(found, choice) {
  const file = fileOf(found, choice);
  if (!file || (unnamed(choice) && !choice.draft)) return "";
  if (choice.name?.fileName !== undefined)
    return String(choice.fileName || "").trim() + extension(file.name);
  const [creator, title, version, tag] = ["creator", "title", "version", "tag"].map((name) =>
    formatPart(choice[name])
  );
  const words = version.split(" ").filter(Boolean);
  if (file.precision && words.at(-1) === file.precision) words.pop();
  const tail = [...words, file.precision].filter(Boolean).join(" ");
  return (
    [creator, title, tail].filter(Boolean).join(SEPARATOR) +
    (tag ? ` (${tag})` : "") +
    extension(file.name)
  );
}

/* What Download sends to /downloads. */
export function downloadPayload(found, choice) {
  const version = versionOf(found, choice);
  const file = fileOf(found, choice);
  const folder = folderOf(found, choice);
  const payload = {
    source: "new",
    modelId: found.modelId,
    versionId: choice.versionId,
    fileId: choice.fileId,
    modelType: folder?.modelType || file.place?.modelType || "",
    folder: choice.folder,
    tag: formatPart(choice.tag),
    precision: file.precision || "",
    label: [found.name, version.name].filter(Boolean).join(" · "),
  };
  if (file.owned?.infoOnly)
    return { ...payload, modelType: file.owned.modelType, infoPath: file.owned.path };
  if (unnamed(choice)) return { ...payload, own: found.own };
  const newName =
    choice.name?.fileName !== undefined
      ? { fileName: choice.fileName }
      : { creator: choice.creator, title: choice.title, version: choice.version };
  // The base the tag stands for: the version's own name may have said another than Civitai lists.
  const baseModel =
    (!choice.typed.includes("tag") && choice.name?.baseModel) || version.baseModel || "";
  return { ...payload, baseModel, newName };
}

/* What to look at in the suggested name, in words. Once a part is changed, the naming
   model's doubts are about a name that is gone. */
export function nameHints(found, choice) {
  const name = choice.name;
  if (!name || choice.typed.some((field) => field !== "folder")) return [];
  const row = {
    parts: { creator: name.creator, title: name.title, version: name.version, base: name.tag },
    uploader: name.uploader,
    baseModel: name.baseModel,
    liveTitle: found.name,
  };
  return (name.flags || []).map((flag) => {
    const [kind, word] = [flag.split(":")[0], flag.slice(flag.indexOf(":") + 1)];
    if (kind === "invented")
      return `The naming model added "${word}", which Civitai doesn't say. Please check it.`;
    if (kind === "other-version")
      return `"${word}" belongs to another version of this model. Please check it.`;
    if (kind === "unparsed")
      return "The naming model's answer could not be read. Please check the name.";
    return flagInfo(flag, row).text;
  });
}

// --- markup -----------------------------------------------------------------------

const option = (value, label, chosen, esc) =>
  `<option value="${esc(value)}"${value === chosen ? " selected" : ""}>${esc(label)}</option>`;
/* With one option there is nothing to pick: the list is greyed out. */
const select = (name, label, options) =>
  `<label class="cu-nm-field" data-nm-of="${name}"><span>${label}</span><select data-nm="${name}"${options.length > 1 ? "" : " disabled"}>${options.join("")}</select></label>`;
const input = (name, label, value, esc, extra = "") =>
  `<label class="cu-nm-field" data-nm-of="${name}"><span>${label}</span>` +
  `<input type="text" data-nm="${name}" value="${esc(value)}" autocomplete="off" spellcheck="false"${extra}></label>`;

export function newModelDialogHtml(escapeHtml) {
  const esc = escapeHtml;
  const copy = NEW_MODEL_COPY;
  return (
    `<form method="dialog" class="cu-dialog-body cu-nm" novalidate>` +
    `<div class="cu-nm-top"><strong>${esc(copy.title)}</strong>` +
    `<button type="button" class="cu-icon-btn" data-nm-act="close" title="${esc(copy.close)}" aria-label="${esc(copy.close)}"><i class="pi pi-times" aria-hidden="true"></i></button></div>` +
    `<div class="cu-nm-link"><input type="text" inputmode="url" data-nm="link" placeholder="${esc(copy.link)}" aria-label="${esc(copy.link)}" autocomplete="off" spellcheck="false">` +
    `<button type="button" class="cu-btn cu-btn-sm" data-nm-act="look">${esc(copy.lookUp)}</button></div>` +
    `<p class="cu-nm-note" data-nm-note role="status">${esc(copy.intro)}</p>` +
    `<div data-nm-body></div>` +
    `<div data-nm-requests></div>` +
    `<div class="cu-dialog-actions">` +
    `<button type="button" class="cu-btn cu-btn-sm cu-btn-ghost" data-nm-act="close">${esc(copy.close)}</button>` +
    `<button type="submit" class="cu-btn cu-btn-sm cu-btn-primary" data-nm-act="download" disabled>${esc(copy.download)}</button>` +
    `</div></form>`
  );
}

function pictureHtml(found, version, mature, esc) {
  const picture = (inner, extra = "") => `<div class="cu-nm-pic"${extra}>${inner}</div>`;
  if (found.nsfw && mature === "hide") return picture(`<span>${esc(NEW_MODEL_COPY.hidden)}</span>`);
  const url = sizedImage(version?.previewUrl, PICTURE_WIDTH);
  if (!url) return picture(`<i class="pi pi-image" aria-hidden="true"></i>`);
  const blur = found.nsfw && mature === "blur" ? ' data-mature="blur"' : "";
  return version.previewType === "video"
    ? picture(`<video src="${esc(url)}" muted loop autoplay playsinline></video>`, blur)
    : picture(`<img src="${esc(url)}" alt="" referrerpolicy="no-referrer">`, blur);
}

const versionLabel = (version) =>
  [version.name || version.versionId, version.baseModel, version.paid ? "paid" : ""]
    .filter(Boolean)
    .join(" · ");
const fileLabel = (file) => {
  // Two files of one precision and size still differ in their names.
  const size = fileSize(file.sizeKB);
  return [file.fp, size, file.short || file.name, file.checked ? "" : "unavailable"]
    .filter(Boolean)
    .join(" · ");
};

function haveHtml(found, choice, esc) {
  const names = new Map((found.versions || []).map((version) => [version.versionId, version.name]));
  const rows = (found.owned || []).filter(
    (own) => own.versionId !== choice.versionId || own.archived
  );
  if (!rows.length) return "";
  const said = rows
    .slice(0, 3)
    .map((own) => [
      names.get(own.versionId),
      own.archived ? `${own.name}, ${NEW_MODEL_COPY.archived}` : own.name,
    ])
    .map(([version, text]) => (version ? `${version} (${text})` : text));
  if (rows.length > 3) said.push(`${rows.length - 3} more`);
  return `<p class="cu-nm-have">${esc(`${NEW_MODEL_COPY.have}: ${said.join("; ")}.`)}</p>`;
}

/* A looked-up model: its picture, version, file, and the name and folder to check. */
export function newModelBodyHtml(found, choice, { mature = "show", formatDate } = {}, escapeHtml) {
  const esc = escapeHtml;
  const version = versionOf(found, choice);
  const file = fileOf(found, choice);
  const type = TYPE_NAMES[found.type] || found.type;
  const about = [type, version?.baseModel, found.creator ? `by ${found.creator}` : ""]
    .filter(Boolean)
    .join(" · ");
  const url = /^https:\/\//i.test(version?.url || found.url || "") ? version?.url || found.url : "";
  const title = url
    ? `<a class="cu-nm-title" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(found.name)}</a>`
    : `<span class="cu-nm-title">${esc(found.name)}</span>`;
  const head = (inner) =>
    `<div class="cu-nm-head">${pictureHtml(found, version, mature, esc)}<div class="cu-nm-about">${title}<span class="cu-nm-sub">${esc(about)}</span>${inner}</div></div>`;
  if (found.refused)
    return `${head("")}<p class="cu-nm-state" data-kind="blocked">${esc(found.refused)}</p>`;

  const files = version?.files || [];
  const picks =
    (found.versions.length
      ? select(
          "version-pick",
          "Version",
          found.versions.map((v) => option(v.versionId, versionLabel(v), choice.versionId, esc))
        )
      : "") +
    (files.length
      ? select(
          "file-pick",
          "File",
          files.map((f) => option(f.id, fileLabel(f), choice.fileId, esc))
        )
      : "");
  const now = situation(found, choice, formatDate);
  const state = now.text
    ? `<p class="cu-nm-state" data-kind="${now.kind}">${esc(now.text)}</p>`
    : "";
  if (now.kind !== "ready") return head(picks) + haveHtml(found, choice, esc) + state;

  // An empty field would ask to be filled in: until its name is there it can't be typed into.
  const waiting = (field) =>
    choice.name || choice.draft || choice.typed.includes(field)
      ? ""
      : ` placeholder="${esc(NEW_MODEL_COPY.namingPlace)}" readonly`;
  const named =
    choice.name?.fileName !== undefined
      ? input("fileName", "File name", choice.fileName, esc)
      : input("creator", "Creator", choice.creator, esc, waiting("creator")) +
        input("title", "Title", choice.title, esc, waiting("title")) +
        input("version", "Version", choice.version, esc, waiting("version"));
  const tag =
    version.newTag && choice.name?.fileName === undefined
      ? input(
          "tag",
          "Base tag",
          choice.tag,
          esc,
          ` title="${esc(`${version.baseModel || "This base"} is new here: its files end in this tag.`)}"`
        )
      : "";
  const folders = folderOptions(found, choice).map((folder) =>
    option(
      folder.path,
      folder.new ? `${folder.label} (${NEW_MODEL_COPY.madeFolder})` : folder.label,
      choice.folder,
      esc
    )
  );
  return (
    head(picks) +
    haveHtml(found, choice, esc) +
    `<div class="cu-nm-fields">${named}${tag}${select("folder", "Folder", folders)}</div>` +
    `<p class="cu-nm-name" data-nm-name title="${esc(file.name)}"></p>` +
    `<ul class="cu-nm-hints" data-nm-hints></ul>`
  );
}

/* The lines under the name: where it comes from, what to check in it, what is wrong with it.
   `waits`: the naming model waits behind a running workflow. */
export function hintsHtml(found, choice, { hasKey = true, waits = false } = {}, escapeHtml) {
  const problem = nameProblem(choice);
  const name = choice.name;
  const lines = [];
  // Before the first name is there, a part still empty isn't a mistake yet. A tag never waits for it.
  const coming = !name && !choice.draft && !unnamed(choice) && problem.startsWith("Type a ");
  if (problem && !coming) lines.push(["problem", problem]);
  if (!name) {
    const copy = NEW_MODEL_COPY;
    const changed = !unnamed(choice) || problem;
    if (!choice.draft) lines.push(["wait", changed ? copy.namingComing : copy.namingFirst]);
    else if (changed) lines.push(["wait", copy.namingRest]);
    else lines.push(["wait", waits ? copy.namingWaits : copy.naming]);
  } else {
    lines.push(...nameHints(found, choice).map((text) => ["check", text]));
    if (!choice.typed.length)
      lines.push(["", name.note || NEW_MODEL_COPY.sources[name.source] || ""]);
  }
  if (!hasKey) lines.push(["", NEW_MODEL_COPY.noKey]);
  return lines
    .filter(([, text]) => text)
    .map(([kind, text]) => `<li data-kind="${kind}">${escapeHtml(text)}</li>`)
    .join("");
}

/* "v2 and v1", "v4, v3 and 2 more". */
function listed(names) {
  const shown = names.length > 3 ? [...names.slice(0, 2), `${names.length - 2} more`] : names;
  if (shown.length < 2) return shown.join("");
  return `${shown.slice(0, -1).join(", ")} and ${shown[shown.length - 1]}`;
}

/* A download that ended: nothing is replaced, so it names the versions that are still there. */
function doneText(record) {
  const also = record.alsoHere?.length ? NEW_MODEL_COPY.also(listed(record.alsoHere)) : "";
  const parts = ["Downloaded", recordMessage(record), also].filter(Boolean);
  return parts.map((part) => part.replace(/\.$/, "")).join(". ") + (parts.length > 1 ? "." : "");
}

/* The new models asked for so far, the latest first: waiting, downloading, done or failed. */
export function requestsHtml(records, escapeHtml) {
  const esc = escapeHtml;
  const rows = [...(records || [])]
    .filter((record) => record.source === "new" && record.state !== "stopped")
    .reverse()
    .slice(0, SHOWN_REQUESTS);
  return rows
    .map((record) => {
      const active = record.state === "waiting" || record.state === "downloading";
      const pct = record.state === "downloading" ? percent(record) : null;
      const mark =
        record.state === "downloading"
          ? downloadRing(pct)
          : `<i class="pi ${{ done: "pi-check", error: "pi-exclamation-triangle" }[record.state] || "pi-clock"}" aria-hidden="true"></i>`;
      const said = {
        waiting: waitingText(record) || "Waiting",
        downloading: pct ? `${pct}%` : "Starting…",
        done: doneText(record),
        error: recordMessage(record) || "It failed.",
      }[record.state];
      return (
        `<div class="cu-nm-req" data-state="${esc(record.state)}">${mark}` +
        `<span class="cu-nm-req-text"><span>${esc(record.fileName || record.name)}</span><small>${esc(said)}</small></span>` +
        (active
          ? `<button type="button" class="cu-text-btn" data-nm-stop="${esc(record.id)}">${record.state === "waiting" ? "Cancel" : "Stop"}</button>`
          : "") +
        (record.state === "done" && record.alsoHere?.length
          ? `<button type="button" class="cu-text-btn" data-nm-show="${esc(record.modelId)}" title="${esc(NEW_MODEL_COPY.showTip)}">${NEW_MODEL_COPY.show}</button>`
          : "") +
        `</div>`
      );
    })
    .join("");
}

// --- the box ----------------------------------------------------------------------

/**
 * Open the box over the page. `deps`: postJson(path, payload, signal), queue(payload)
 * (rejects with the server's refusal), stop(id), records() (the download records),
 * show(modelId) (its card in Updates, once the box is closed),
 * mature(), hasKey(), formatDate(iso), escapeHtml, onClose(), watchQueue(listener)
 * (tells how many jobs ComfyUI's queue holds as it changes; returns how to stop).
 * Returns { paint(), isOpen() }: paint redraws the downloads as they go.
 */
export function openNewModelBox(root, deps) {
  const { escapeHtml } = deps;
  const dialog = root.ownerDocument.createElement("dialog");
  dialog.className = "cu-dialog cu-src-dialog cu-nm-dialog";
  dialog.setAttribute("aria-label", NEW_MODEL_COPY.title);
  dialog.innerHTML = newModelDialogHtml(escapeHtml);
  root.appendChild(dialog);
  const at = (selector) => dialog.querySelector(selector);
  const link = at('[data-nm="link"]');
  const note = at("[data-nm-note]");
  const body = at("[data-nm-body]");
  const requests = at("[data-nm-requests]");
  const download = at('[data-nm-act="download"]');

  let found = null;
  let choice = null;
  let sending = false;
  // Each question has its own signal; a new question takes the last one's place.
  let looking = null;
  let naming = null;
  // The naming model's own job counts as one: with another in the queue, it waits.
  let waits = false;

  const say = (text, kind = "") => {
    note.textContent = text;
    note.dataset.kind = kind;
    note.hidden = !text;
  };
  const ready = () =>
    Boolean(found && choice && !sending && !found.refused) &&
    (situation(found, choice).kind === "restore" ||
      (situation(found, choice).kind === "ready" && !nameProblem(choice)));

  /* The parts that follow every key typed; the fields themselves stay as they are. */
  const paintName = () => {
    download.disabled = !ready();
    const name = at("[data-nm-name]");
    if (!name) return;
    name.textContent = wholeName(found, choice) || "…";
    at("[data-nm-hints]").innerHTML = hintsHtml(
      found,
      choice,
      { hasKey: deps.hasKey(), waits },
      escapeHtml
    );
  };
  const paintBody = () => {
    const held = body.contains(dialog.ownerDocument.activeElement)
      ? dialog.ownerDocument.activeElement.dataset.nm
      : "";
    body.innerHTML = found
      ? newModelBodyHtml(
          found,
          choice,
          { mature: deps.mature(), formatDate: deps.formatDate },
          escapeHtml
        )
      : "";
    if (held) at(`[data-nm="${held}"]`)?.focus();
    paintName();
  };
  const paintFolders = () => {
    const folder = at('[data-nm="folder"]');
    if (!folder) return;
    const place = choice.place;
    const made = place?.new ? folder.options[0] : null;
    if (made) {
      made.value = place.path;
      made.textContent = `${place.label} (${NEW_MODEL_COPY.madeFolder})`;
    }
    folder.value = choice.folder;
  };
  // Compared with the text last drawn: innerHTML reads back quotes in another spelling.
  let drawn = "";
  const paint = () => {
    const html = requestsHtml(deps.records(), escapeHtml);
    if (html === drawn) return;
    drawn = html;
    const { nmStop, nmShow } = dialog.ownerDocument.activeElement?.dataset || {};
    requests.innerHTML = html;
    if (nmStop) at(`[data-nm-stop="${CSS.escape(nmStop)}"]`)?.focus({ preventScroll: true });
    if (nmShow) at(`[data-nm-show="${CSS.escape(nmShow)}"]`)?.focus({ preventScroll: true });
  };

  /* A name that arrived, put into the fields. Those typed into keep their text and the cursor. */
  const fillFields = () => {
    for (const field of ["creator", "title", "version", "tag"]) {
      const box = at(`[data-nm="${field}"]`);
      if (!box) continue;
      box.placeholder = "";
      box.readOnly = false;
      if (!choice.typed.includes(field)) box.value = choice[field];
    }
    if (choice.name?.fileName !== undefined) paintBody();
    else paintFolders();
    paintName();
  };

  const askName = async () => {
    naming?.abort();
    naming = null;
    if (!found || found.refused || situation(found, choice).kind !== "ready") return;
    const turn = (naming = new AbortController());
    const question = {
      modelId: found.modelId,
      versionId: choice.versionId,
      fileId: choice.fileId,
      modelType: folderOf(found, choice)?.modelType || fileOf(found, choice).place?.modelType || "",
      own: found.own,
    };
    const ask = (quick) =>
      deps.postJson("/warp-studio/updater/new-model/name", { ...question, quick }, turn.signal);
    // The first name, at once. If it can't be had, the question after it says why.
    const first = await ask(true).catch(() => null);
    if (turn.signal.aborted) return;
    if (first) {
      // Only Civitai's plain words leave the naming model something to do.
      const done = first.source !== "plain";
      choice = (done ? withName : withDraft)(found, choice, first);
      fillFields();
      if (done) return;
    }
    try {
      const name = await ask(false);
      if (turn.signal.aborted) return;
      choice = withName(found, choice, name);
    } catch (error) {
      if (turn.signal.aborted) return;
      // No suggestion: the fields are there to type into.
      choice = withName(found, choice, {
        source: "",
        note: error?.message || String(error),
        flags: [],
      });
    }
    fillFields();
  };
  const start = (next) => {
    choice = next;
    paintBody();
    askName();
  };

  const look = async () => {
    const url = link.value.trim();
    if (!url) {
      link.focus();
      return;
    }
    looking?.abort();
    naming?.abort();
    const turn = (looking = new AbortController());
    found = null;
    choice = null;
    paintBody();
    say(NEW_MODEL_COPY.looking, "wait");
    try {
      const answer = await deps.postJson(
        "/warp-studio/updater/new-model/look",
        { url },
        turn.signal
      );
      if (turn.signal.aborted) return;
      found = answer;
      say("");
      start(choiceFor(found, found.versionId));
    } catch (error) {
      if (!turn.signal.aborted) say(error?.message || String(error), "problem");
    }
  };

  const send = async () => {
    if (!ready()) return;
    const payload = downloadPayload(found, choice);
    const sent = found;
    sending = true;
    paintName();
    try {
      await deps.queue(payload);
      if (found !== sent || choice.versionId !== payload.versionId) {
        // Another link or version was picked meanwhile: it stays.
        sending = false;
        paintName();
        paint();
        return;
      }
      // The server goes on with it: the box is free for the next link.
      naming?.abort();
      found = null;
      choice = null;
      link.value = "";
      say(NEW_MODEL_COPY.intro);
      sending = false;
      paintBody();
      paint();
      link.focus();
    } catch (error) {
      sending = false;
      say(error?.message || String(error), "problem");
      paintName();
    }
  };

  link.addEventListener("paste", (event) => {
    // A pasted link takes the place of the one that is there.
    const text = event.clipboardData?.getData("text").trim();
    if (text && /civitai|:\/\//i.test(text)) {
      event.preventDefault();
      link.value = text;
    }
    setTimeout(look, 0);
  });
  link.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    look();
  });
  // A picture Civitai no longer has leaves its place empty, not broken. (Load errors don't bubble.)
  body.addEventListener(
    "error",
    (event) => {
      if (event.target.closest?.(".cu-nm-pic")) event.target.remove();
    },
    true
  );
  body.addEventListener("input", (event) => {
    const field = event.target.dataset.nm;
    if (!field || !choice || event.target.tagName !== "INPUT") return;
    choice = withTyped(choice, field, event.target.value);
    if (field === "tag") paintFolders();
    paintName();
  });
  body.addEventListener("change", (event) => {
    const field = event.target.dataset.nm;
    if (field === "version-pick") start(choiceFor(found, event.target.value));
    else if (field === "file-pick") start(withFile(found, choice, event.target.value));
    else if (field === "folder") {
      choice = withTyped(choice, "folder", event.target.value);
      paintName();
    }
  });
  dialog.querySelector("form").addEventListener("submit", (event) => {
    event.preventDefault();
    send();
  });
  // A press that starts in a field and ends beside the box (selecting text) doesn't close it.
  let pressedBeside = false;
  dialog.addEventListener("pointerdown", (event) => {
    pressedBeside = event.target === dialog;
  });
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog && pressedBeside) {
      dialog.close();
      return;
    }
    const stop = event.target.closest?.("[data-nm-stop]");
    if (stop) {
      stop.disabled = true;
      // A stop that failed leaves the row as it was: its button can be pressed again.
      deps.stop(stop.dataset.nmStop).finally(() => (stop.disabled = false));
    }
    const show = event.target.closest?.("[data-nm-show]")?.dataset.nmShow;
    if (show) {
      dialog.close();
      deps.show(show);
      return;
    }
    const act = event.target.closest?.("[data-nm-act]")?.dataset.nmAct;
    if (act === "close") dialog.close();
    else if (act === "look") look();
  });
  const unwatch = deps.watchQueue((jobs) => {
    if (!dialog.isConnected) {
      unwatch(); // the panel was closed with the box
      return;
    }
    if (waits === jobs > 1) return;
    waits = jobs > 1;
    if (choice && !choice.name) paintName();
  });
  dialog.addEventListener("close", () => {
    unwatch();
    looking?.abort();
    naming?.abort();
    dialog.remove();
    deps.onClose();
  });

  paint();
  dialog.showModal();
  link.focus();
  // Closing the panel takes the box off the page without a close event.
  return { paint, isOpen: () => dialog.isConnected && dialog.open };
}

// The panel's style template ends with this.
export const NEW_MODEL_CSS = `
    /* ---- Download a new model: the box a pasted link opens ---- */

    /* Held at its top: the link field stays put while the box grows below it. */
    .cu-nm-dialog {
      --cu-nm-top: min(12vh, 110px);
      box-sizing: border-box;
      margin-top: var(--cu-nm-top);
      max-height: calc(100vh - var(--cu-nm-top) - 16px);
      overflow: auto;
      scrollbar-width: thin;
      scrollbar-color: var(--cu-seam-strong) transparent;
    }

    .cu-nm {
      display: flex;
      flex-direction: column;
      gap: 12px;
      font-size: 12px;
    }

    .cu-nm p {
      margin: 0;
    }

    .cu-nm-top {
      display: flex;
      align-items: center;
      justify-content: space-between;
      font-size: 13px;
    }

    .cu-nm-link {
      display: flex;
      gap: 6px;
    }

    .cu-nm input,
    .cu-nm select {
      flex: 1 1 auto;
      box-sizing: border-box;
      width: 100%;
      min-width: 0;
      height: 28px;
      margin: 0;
      padding: 0 8px;
      border: 1px solid var(--cu-seam-strong);
      border-radius: 6px;
      background: var(--cu-ink);
      color: var(--cu-bone);
      font-family: var(--cu-body);
      font-size: 12px;
    }

    .cu-nm input:focus-visible,
    .cu-nm select:focus-visible {
      outline: 1px solid var(--cu-bone);
      outline-offset: 0;
    }

    .cu-nm select:disabled {
      opacity: 0.55;
      cursor: default;
    }

    .cu-nm input::placeholder {
      color: var(--cu-dust);
    }

    .cu-nm-note,
    .cu-nm-have,
    .cu-nm-sub {
      color: var(--cu-ash);
      line-height: 1.45;
    }

    .cu-nm-note[data-kind="problem"],
    .cu-nm-hints [data-kind="problem"] {
      color: var(--cu-red-soft);
    }

    .cu-nm [data-nm-body]:empty,
    .cu-nm [data-nm-requests]:empty {
      display: none;
    }

    .cu-nm [data-nm-body] {
      display: flex;
      flex-direction: column;
      gap: 12px;
    }

    .cu-nm-head {
      display: flex;
      gap: 12px;
    }

    .cu-nm-pic {
      display: flex;
      align-items: center;
      justify-content: center;
      flex: 0 0 112px;
      height: 148px;
      border-radius: 6px;
      overflow: hidden;
      background: var(--cu-ink);
      color: var(--cu-dust);
      font-size: 10.5px;
      text-align: center;
    }

    .cu-nm-pic img,
    .cu-nm-pic video {
      width: 100%;
      height: 100%;
      object-fit: cover;
    }

    .cu-nm-pic[data-mature="blur"] img,
    .cu-nm-pic[data-mature="blur"] video {
      filter: blur(14px);
    }

    .cu-nm-about {
      display: flex;
      flex-direction: column;
      flex: 1 1 auto;
      gap: 7px;
      min-width: 0;
    }

    .cu-nm-title {
      color: var(--cu-bone);
      font-size: 14px;
      font-weight: 600;
      line-height: 1.3;
      overflow-wrap: anywhere;
      text-decoration: none;
    }

    a.cu-nm-title:hover {
      text-decoration: underline;
    }

    .cu-nm-fields {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
      gap: 8px 12px;
    }

    .cu-nm-fields .cu-nm-field:last-child:nth-child(odd) {
      grid-column: 1 / -1;
    }

    .cu-nm-field {
      display: grid;
      grid-template-columns: 58px minmax(0, 1fr);
      align-items: center;
      gap: 6px;
      color: var(--cu-ash);
    }

    .cu-nm-name {
      padding: 8px 10px;
      border-radius: 6px;
      background: var(--cu-ink);
      color: var(--cu-bone);
      font-family: var(--cu-mono);
      font-size: 11px;
      line-height: 1.5;
      overflow-wrap: anywhere;
    }

    .cu-nm-note[hidden] {
      display: none;
    }

    .cu-nm-hints {
      display: flex;
      flex-direction: column;
      gap: 4px;
      margin: 0;
      padding: 0;
      list-style: none;
      color: var(--cu-ash);
      line-height: 1.45;
    }

    .cu-nm-hints:empty {
      display: none;
    }

    .cu-nm-hints [data-kind="check"],
    .cu-nm-state[data-kind="blocked"] {
      color: var(--cu-amber);
    }

    .cu-nm-state {
      line-height: 1.45;
      overflow-wrap: anywhere;
    }

    .cu-nm-state[data-kind="owned"] {
      color: var(--cu-moss);
    }

    .cu-nm [data-nm-requests] {
      display: flex;
      flex-direction: column;
      gap: 8px;
      padding-top: 10px;
      border-top: 1px solid var(--cu-seam);
    }

    .cu-nm-req {
      display: flex;
      align-items: center;
      gap: 8px;
    }

    .cu-nm-req > .cu-dl-ring,
    .cu-nm-req > .pi {
      flex: 0 0 16px;
      width: 16px;
      margin: 0;
      color: var(--cu-ash);
      font-size: 12px;
      text-align: center;
    }

    .cu-nm-req[data-state="done"] > .pi {
      color: var(--cu-moss);
    }

    .cu-nm-req[data-state="error"] > .pi,
    .cu-nm-req[data-state="error"] small {
      color: var(--cu-red-soft);
    }

    .cu-nm-req-text {
      display: flex;
      flex-direction: column;
      flex: 1 1 auto;
      min-width: 0;
      overflow-wrap: anywhere;
    }

    .cu-nm-req small {
      color: var(--cu-ash);
      font-size: 10.5px;
    }
`;
