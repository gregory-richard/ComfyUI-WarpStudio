// 🌀 Prompt Writer: a chat-style pop-up, opened from the ✨ AI Prompt Writer button above
// the prompt of each 🌀 Prompt + LoRAs, where an LLM writes and rewrites an image prompt.
//
// It exists only in the frontend, so it never takes part in a queued prompt.
// Every network call goes through the /warp-studio/llm routes; the browser never
// sees an API key. Chats live in the ComfyUI user folder, never in a workflow.
//
// What a write depends on is module-level, not part of the pop-up: several
// chats can write at once, and all of them carry on after it is closed.
//
// This module holds the state: the chats, the writes under way and the open
// pop-up. What needs none of it is in the prompt_writer_*.js beside it.

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { loras as loraLibrary } from "./library.js";
import { connectedBase, connectedModelName } from "./model_base.js";
import { button, el, icon, iconButton, labelledButton } from "./prompt_dom.js";
import { BOX_WIDGETS, LIST_WIDGET, TEXT_WIDGET, textareaOf } from "./prompt_target.js";
import {
  CHATS_FILE,
  CURRENT_PROMPT,
  KIND_WRITTEN,
  LORA_SCOPES,
  NEW_PROMPT,
  addVersion,
  adoptStore,
  adoptText,
  branchOf,
  canFold,
  clearFailure,
  createChat,
  deleteChat,
  deleteVersion,
  dropQuestion,
  editVersion,
  emptyStore,
  failuresOf,
  foldedCount,
  hasFollowUps,
  isStore,
  keepSystemPrompt,
  keptPaths,
  latestChatFor,
  markSent,
  mergeStores,
  mergedDraft,
  nextVersionNumber,
  normalizeStore,
  openQuestion,
  printsOf,
  recordFailure,
  renameChat,
  replaceVersion,
  sentOf,
  setAutoTitle,
  setVersionTitle,
  shownFailure,
  sortedChats,
  stampChanges,
  startOptions,
  startValue,
  toggleFold,
  unfoldTo,
  untitledVersions,
  versionOf,
  visibleVersions,
} from "./prompt_chats.js";
import { postJson, readJson, streamJson } from "./prompt_writer_api.js";
import {
  changesView,
  compare,
  comparisons,
  rowLine,
  versionBase,
} from "./prompt_writer_changes.js";
import {
  addPiece,
  addTriggerLine,
  appendLoraTag,
  buildLoraLists,
  cannotSeeImages,
  disableLoraTag,
  enableLoraTag,
  folderChoice,
  isLoraListed,
  listTargets,
  loraScopeCounts,
  removeLoraTag,
  removeTriggerLine,
  resolveSuggestions,
  resolveTarget,
  targetLoraTags,
  targetOffLoraTags,
} from "./prompt_writer_core.js";
import { findModel, loadLists, settingsPanel } from "./prompt_writer_gear.js";
import { NEXT, drawGraph, svgEl } from "./prompt_writer_graph.js";
import { infoDialog } from "./prompt_writer_info.js";
import {
  cardHead,
  metaToggle,
  requestText,
  said,
  secondsEl,
  secondsSince,
  stepTurns,
  thumbUrl,
  timeAgo,
  turnLines,
  versionsWord,
} from "./prompt_writer_parts.js";
import {
  HIDDEN_SETTINGS,
  LORA_SCOPE_NAMES,
  SETTING_DIR,
  SETTING_LORA_SCOPE,
  baseUrl,
  chosenModel,
  chosenSystemPrompt,
  chosenTemperature,
  chosenThinking,
  loraScope,
  setSetting,
} from "./prompt_writer_settings.js";
import { COMPOSER_PAD, INPUT_LINE, STYLE } from "./prompt_writer_styles.js";
import { askTitle, titleKind, titleOf } from "./prompt_writer_titles.js";
import { guardHeaders } from "./request_guard.js";
import { pathField } from "./settings_fields.js";
import { remember } from "./warp_route.js";
import { nodeKeyOf, onTabShown } from "./workflow_tab.js";

const MAX_IMAGES = 8;
const MAX_UNSEEN = 200;
const STOPPED = "Stopped, and kept here because the input already holds something else.";
const FLASH_MS = 600;
const TICK_MS = 1000;
const TOAST_MS = 4000;
const LIVE_MS = 100;

// The input's height, in lines plus its padding and border.
const INPUT_CHROME = 19;
const INPUT_MIN_LINES = 3;
const INPUT_MAX_LINES = 10;

const PLACEHOLDER_WRITE = "Describe the prompt, or the change you want. Ctrl+Enter sends.";
const PLACEHOLDER_ANSWER = "Answer the question. Ctrl+Enter sends.";
const ATTACH_TITLE = "Add images (or drop or paste them here)";
const REWIND_TITLE = "Take this request back into the input";
const followedTitle = (n) =>
  `Versions were made from v${n}, so writing over it would change what they came from. Recreate writes a new version beside it instead.`;

// --- State that outlives the pop-up -------------------------------------------

let store = null;
let storeLoad = null;
let saving = false;
let saveAgain = false;
// Each chat as the file was last known to hold it (printsOf): what tells a save which chats changed here.
let known = new Map();
// False once the server turned out to have no chats route (started before it had one).
let chatsRoute = true;
let ticker = null;
let loraRun = 0;

/** chat id → the running job. */
const jobs = new Map();
/** chat id → the node it was written from (originOf), until the chat is opened. */
const unseen = new Map();
/** chat id → the unsent composer. */
const drafts = new Map();
/** Prompt + LoRAs node → the row its AI Prompt Writer button sits in. */
const bars = new WeakMap();
/** An AI Prompt Writer button → its node. */
const buttonNodes = new WeakMap();

/** The open pop-up: its elements and what it is showing. Null while closed. */
let view = null;

// --- Small helpers ------------------------------------------------------------

function uid() {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

function ensureStyle() {
  if (document.getElementById("ws-prompt-writer-style")) return;
  document.head.appendChild(el("style", { id: "ws-prompt-writer-style", textContent: STYLE }));
}

function toast(severity, summary, detail, life = TOAST_MS) {
  app.extensionManager?.toast?.add?.({ severity, summary, detail, life });
}

function redraw() {
  app.canvas?.setDirty?.(true, true);
  app.graph?.setDirtyCanvas?.(true, true);
}

/** Records the current graph as one undo step, where the frontend allows it. */
function checkpoint() {
  const tracker =
    app.extensionManager?.workflow?.activeWorkflow?.changeTracker ??
    app.workflowManager?.activeWorkflow?.changeTracker;
  // Newer frontends renamed it, and warn about the old name.
  if (tracker?.captureCanvasState) tracker.captureCanvasState();
  else tracker?.checkState?.();
}

function flash(node) {
  const before = node.boxcolor;
  node.boxcolor = "#6f6";
  redraw();
  setTimeout(() => {
    node.boxcolor = before;
    redraw();
  }, FLASH_MS);
}

function tick() {
  if (!jobs.size) {
    clearInterval(ticker);
    ticker = null;
  }
  if (!view) return;
  for (const span of view.modal.querySelectorAll("[data-started]")) {
    span.textContent = secondsSince(Number(span.dataset.started));
  }
}

// --- Persistence --------------------------------------------------------------

/** The chats in the file; null while there is no file. */
async function readChatsFile() {
  const response = await api.getUserData(CHATS_FILE);
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const raw = await response.json();
  if (!isStore(raw)) throw new Error("not a chat file this version can read");
  return normalizeStore(raw);
}

async function readStore() {
  store = (await readChatsFile()) ?? emptyStore();
  known = printsOf(store);
}

/**
 * Sends the chats to be merged with the file (see prompt_chats.js) and answers
 * with what the file then holds. The server merges under a lock, so two tabs
 * cannot lose each other's chats.
 */
async function pushStore(body) {
  if (!chatsRoute) return mergeIntoFile(body);
  const response = await api.fetchApi("/warp-studio/llm/chats", {
    method: "POST",
    headers: guardHeaders({ "Content-Type": "application/json" }),
    body,
  });
  // 405: ComfyUI's static files answer a POST to a path no route has.
  if (response.status === 404 || response.status === 405) {
    chatsRoute = false;
    return mergeIntoFile(body);
  }
  const out = await readJson(response);
  if (out.error) throw new Error(String(out.error));
  if (!isStore(out.store)) throw new Error("the server sent no chats back");
  return out.store;
}

/**
 * For a server started before the route: merged here just before writing. That
 * narrows the window in which another tab's save is lost; it cannot close it.
 */
async function mergeIntoFile(body) {
  const file = (await readChatsFile()) ?? emptyStore();
  const merged = mergeStores(file, normalizeStore(JSON.parse(body)), Date.now());
  await api.storeUserData(CHATS_FILE, merged, {
    stringify: true,
    overwrite: true,
    throwOnError: true,
  });
  return merged;
}

/** Shows what another tab saved: a new or newer chat, or the open one gone. */
function showAdopted(changed) {
  if (!view) return;
  if (!changed.has(view.chatId)) renderRail();
  else if (currentChat()) refresh(view.chatId);
  else openNextChat();
}

/** The open chat is gone, deleted here or in another tab: the next one opens, or a new one. */
function openNextChat() {
  // Nothing typed in it is saved any more.
  view.editors = [];
  const next = sortedChats(store)[0];
  if (next) selectChat(next.id);
  else newChat();
}

/** Takes in what other tabs saved, when the Prompt Writer opens again. Writes nothing. */
async function pullStore() {
  if (!store || saving) return;
  try {
    const response = await api.getUserData(CHATS_FILE);
    if (!response.ok) return;
    const raw = await response.json();
    // A save that started meanwhile takes it all in anyway.
    if (!isStore(raw) || saving) return;
    // Every tombstone here is kept: one a failed save never wrote must not be lost.
    const out = adoptStore(store, normalizeStore(raw), { prints: known, deleted: new Set() });
    known = out.known;
    if (out.changed.size) showAdopted(out.changed);
  } catch (error) {
    console.warn("[WarpPipe] reading chats saved elsewhere", error);
  }
}

/** A failed read is left unloaded, so a later save cannot overwrite the file. */
function ensureStore() {
  if (store) return Promise.resolve();
  storeLoad ??= readStore().finally(() => {
    storeLoad = null;
  });
  return storeLoad;
}

async function save() {
  if (!store) return;
  if (saving) {
    saveAgain = true;
    return;
  }
  saving = true;
  try {
    do {
      saveAgain = false;
      stampChanges(store, known, Date.now());
      const sent = sentOf(store);
      const merged = await pushStore(JSON.stringify(store));
      const out = adoptStore(store, normalizeStore(merged), sent);
      known = out.known;
      if (out.changed.size) showAdopted(out.changed);
    } while (saveAgain);
  } catch (error) {
    console.error("[WarpPipe] saving chats", error);
    toast("error", "Could not save chats", String(error?.message ?? error), 6000);
  } finally {
    saving = false;
  }
}

// --- The Write button on each prompt ------------------------------------------

/** What names the node a chat is written from: a key that outlives an undo, else the node itself. */
function originOf(node) {
  return nodeKeyOf(node) ?? node;
}

function syncButton(node) {
  const element = bars.get(node)?.firstElementChild;
  if (!element) return;
  const origin = jobs.size || unseen.size ? originOf(node) : null;
  const writing = [...jobs.values()].some((job) => job.origin === origin);
  const finished = [...unseen.values()].includes(origin);
  element.classList.toggle("is-writing", writing);
  element.classList.toggle("has-unseen", finished);
  const title = writing
    ? "Prompt Writer: writing…"
    : finished
      ? "Prompt Writer: a prompt is ready"
      : "Open the Prompt Writer";
  if (element.title !== title) element.title = title;
}

/** Every button on the page: the node a chat came from may be another object by now. */
function syncButtons() {
  for (const element of document.querySelectorAll(".wpw-open")) {
    syncButton(buttonNodes.get(element));
  }
}

function markUnseen(chatId, origin) {
  remember(unseen, chatId, origin, MAX_UNSEEN);
  syncButtons();
}

function markSeen(chatId) {
  if (unseen.delete(chatId)) syncButtons();
}

/**
 * The AI Prompt Writer button for this node, in the row it floats in, made
 * once. The caller puts it in the prompt box's holder; it sits just above it.
 * On a narrow node it says only "✨ AI".
 */
export function writeBarFor(node) {
  if (!bars.has(node)) bars.set(node, makeWriteBar(node));
  syncButton(node);
  return bars.get(node);
}

function makeWriteBar(node) {
  ensureStyle();
  // The canvas selects and drags on the same press underneath.
  const keep = (event) => event.stopPropagation();
  const element = el(
    "button",
    {
      type: "button",
      class: "wpw-open",
      onPointerdown: keep,
      onDblclick: keep,
      onClick: (event) => {
        event.preventDefault();
        event.stopPropagation();
        openPromptWriter(node);
      },
    },
    "✨ AI",
    el("span", { class: "wpw-open-more", text: " Prompt Writer" })
  );
  buttonNodes.set(element, node);
  return el("div", { class: "wpw-open-bar" }, element);
}

// --- Drafts and the base of the next write ------------------------------------

function draftOf(chatId) {
  let draft = drafts.get(chatId);
  if (!draft) {
    draft = { text: "", images: [], base: null, uploading: 0, note: null };
    drafts.set(chatId, draft);
  }
  return draft;
}

/** What was typed before the chats were read belongs to the chat that opens. */
function takeEarlyText(chatId) {
  const early = drafts.get(null);
  if (!early) return;
  drafts.delete(null);
  const draft = draftOf(chatId);
  draft.text = mergedDraft(early, draft, MAX_IMAGES).text;
}

function currentChat() {
  if (!view || !store) return null;
  return store.chats.find((chat) => chat.id === view.chatId) ?? null;
}

/** What the next write starts from, as the input's "Edit …" says: startValue of its choice. */
function chosenStart(chat) {
  return startValue(chat, draftOf(chat.id).base);
}

/** The text a step starts from, or "" when its version is gone or it had none. */
function textOf(chat, versionId) {
  return versionOf(chat, versionId)?.text ?? "";
}

/** What a Write sends: a new request, or the answer to the question the AI asked. */
function nextStep(chat, draft) {
  const typed = draft.text.trim();
  return chat.pending ? answerStep(chat, typed) : requestStep(chat, draft, typed);
}

function answerStep(chat, answer) {
  if (!answer) return { error: "Type your answer first." };
  const { request, images, baseId, turns, question, replaceId } = chat.pending;
  return {
    request,
    images,
    baseId,
    baseText: textOf(chat, baseId),
    turns: [...turns, { question, answer }],
    answer,
    // A Retry that was asked a question still writes over its version.
    replaceId,
  };
}

function requestStep(chat, draft, request) {
  const start = chosenStart(chat);
  const fromNode = start === CURRENT_PROMPT;
  const baseText = fromNode ? String(targetWidget(TEXT_WIDGET)?.value ?? "") : textOf(chat, start);
  if (fromNode && !baseText.trim()) return { error: "That Prompt + LoRAs is empty." };
  if (!request && !baseText.trim()) return { error: "Type what you want first." };
  return {
    request,
    images: [...draft.images],
    baseId: start === NEW_PROMPT ? null : start,
    // The node's text, which becomes a version of the chat when the request is sent.
    nodeText: fromNode ? baseText : null,
    baseText,
    turns: [],
    answer: null,
  };
}

function setNote(chatId, text, isError = false) {
  draftOf(chatId).note = text ? { text, isError } : null;
  if (view?.chatId === chatId) renderNote();
}

// --- What the LLM is told about LoRAs -----------------------------------------

/** The lists a write for this node would send; null when there is nothing to send. */
async function loraListsFor(node, scope) {
  try {
    const [entries, base] = await Promise.all([loraLibrary(), connectedBase(node)]);
    return buildLoraLists(entries, base, targetLoraTags(node), {
      scope,
      listed: targetOffLoraTags(node),
    });
  } catch (error) {
    console.warn("[WarpPipe] LoRA library", error);
    return null;
  }
}

/** Done once per request, so a Retry repeats what failed. */
async function attachLoras(spec) {
  if (spec.loraRefs) return;
  spec.loraRefs = new Map();
  if (spec.loraScope === "off") return;
  const lists = await loraListsFor(spec.loraNode, spec.loraScope);
  if (!lists) return;
  spec.payload.loras = { available: lists.available, active: lists.active };
  spec.loraRefs = lists.refs;
  spec.activeLoras = lists.activeChips;
}

// --- Writing ------------------------------------------------------------------

/** Is there a model to ask? Says so in the note when there is none. */
function hasModel(chat) {
  if (chosenModel()) return true;
  setNote(chat.id, "Pick a model first.", true);
  return false;
}

function hostOf(url) {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

/**
 * Everything one request needs, with the model and settings chosen now: a
 * Retry may be because of the model. `step` is what is asked and what it edits.
 */
function writeSpec(chat, step, images) {
  const model = chosenModel();
  const systemPrompt = chosenSystemPrompt();
  const temperature = chosenTemperature();
  const thinkingLevel = chosenThinking();
  const scope = loraScope();
  return {
    request: step.request,
    images,
    baseId: step.baseId,
    // The version a Retry writes over; null for a new version.
    replaceId: step.replaceId ?? null,
    turns: step.turns,
    answer: step.answer,
    model,
    systemPrompt,
    temperature,
    thinkingLevel,
    server: hostOf(baseUrl()),
    origin: view.origin,
    loraScope: scope,
    loraNode: view.targetNode,
    payload: {
      base_url: baseUrl(),
      model,
      system_prompt: systemPrompt,
      temperature,
      reasoning_effort: thinkingLevel,
      idea: step.request,
      previous_result: step.baseText,
      references: images,
      turns: step.turns,
      // For the request log on the server.
      chat_id: chat.id,
      lora_scope: scope,
    },
  };
}

/** The images a request sends: none when the model chosen now is known to be blind. */
function imagesFor(images) {
  const names = (images ?? []).filter((name) => typeof name === "string");
  // An unloaded or cleared model list says nothing: keep the images then.
  if (!names.length || !cannotSeeImages(findModel(chosenModel()))) {
    return { images: names, note: null };
  }
  return {
    images: [],
    note: { text: "Images left out: this model cannot see images.", isError: false },
  };
}

function startWrite(chat) {
  if (jobs.has(chat.id)) return;
  flushEdits();
  refreshTargets();
  const draft = draftOf(chat.id);
  if (!hasModel(chat)) return;
  if (draft.uploading) {
    setNote(chat.id, "Wait for the images to finish uploading.", true);
    return;
  }
  const step = nextStep(chat, draft);
  if (step.error) {
    setNote(chat.id, step.error, true);
    view.input.focus();
    return;
  }
  if (step.nodeText != null) {
    const base = adoptText(chat, step.nodeText, {
      id: uid(),
      now: Date.now(),
      source: targetNow()?.label ?? null,
    });
    step.baseId = base.id;
    save();
  }

  // An answer goes with the images its request sent, unless the model changed to one that cannot see.
  const { images, note } = imagesFor(step.images);
  const spec = writeSpec(chat, step, images);

  draft.text = "";
  if (step.answer == null) {
    draft.images = [];
    draft.base = null;
  }
  draft.note = note;
  view.input.value = "";
  growInput();
  launch(chat, spec);
}

/** Why no other request can go out now, or null: an answer to a question is typed in the input. */
function waitingFor(chat) {
  if (jobs.has(chat.id)) return "Wait for the write in progress to finish";
  if (chat.pending) return "Answer the question below first";
  return null;
}

/**
 * A version the AI wrote, written again from its own base and images: over
 * itself with its own request and answers (Retry), or as a new version beside
 * it (Recreate), with the request as it was or as you changed it. Sent at once.
 */
function writeAgainNow(chat, version, { replace, request = version.request }) {
  if (waitingFor(chat)) return;
  flushEdits();
  refreshTargets();
  if (!hasModel(chat)) return;
  // Typing in it just now may have made a version from it.
  if (replace && hasFollowUps(chat, version.id)) {
    setNote(chat.id, followedTitle(version.n), true);
    return;
  }
  const asked = String(request ?? "").trim();
  if (!asked && !version.baseId) {
    setNote(chat.id, "Type what you want first.", true);
    return;
  }
  const changed = asked !== String(version.request ?? "").trim();
  const step = {
    request: changed ? asked : version.request,
    baseId: version.baseId,
    baseText: textOf(chat, version.baseId),
    replaceId: replace ? version.id : null,
    // The answers were to its own request; a changed one may be asked again.
    turns: changed ? [] : version.questions,
    answer: null,
  };
  const { images, note } = imagesFor(version.images);
  const spec = writeSpec(chat, step, images);
  spec.titleAsked = true;
  // Same request, same title: a Retry keeps its own, a Recreate takes it along.
  // A changed request is a request of its own: it is named, and a Stop puts it in the input.
  spec.fromVersion = !changed;
  spec.title = changed ? null : version.title;
  if (view.recreating?.id === version.id) view.recreating = null;
  draftOf(chat.id).note = note;
  launch(chat, spec);
}

/**
 * Runs one request; `spec` is everything it needs, so a Retry can repeat it.
 * `retry` says it is the failed request itself. That one, and a failed answer
 * to the question answered now, leaves the chat; any other failure stays.
 */
async function launch(chat, spec, { retry = false } = {}) {
  const answered = spec.answer != null && chat.failure?.answer != null;
  if ((retry || answered) && clearFailure(chat)) save();
  const job = {
    ...spec,
    chatId: chat.id,
    controller: new AbortController(),
    startedAt: Date.now(),
    dropped: false,
    thinking: "",
    text: "",
    tokens: 0,
  };
  jobs.set(chat.id, job);
  syncButtons();
  ticker ??= setInterval(tick, TICK_MS);
  refresh(chat.id);
  askForTitles(chat, spec);

  const { out, message, cancelled } = await requestWrite(job, spec);

  jobs.delete(chat.id);
  syncButtons();
  if (job.dropped) return;

  if (cancelled) {
    // A Retry or Recreate came from a version, which still holds its request: nothing to give back.
    if (!spec.fromVersion) takeBack(chat, spec);
  } else if (!out) {
    recordFailure(chat, spec, message, Date.now());
    save();
    toast("error", "Prompt failed", chat.title, 6000);
  } else if (out.question) {
    askQuestion(chat, spec, out);
  } else {
    finish(chat, spec, out);
  }
  refresh(chat.id);
}

/** Asked while the prompt is written, so the titles are there when it is done. */
function askForTitles(chat, spec) {
  const named = chat.versions.some((v) => v.kind === KIND_WRITTEN);
  if (!named && !spec.titleAsked && spec.answer == null) {
    spec.titleAsked = true;
    nameChat(chat, spec);
  }
  // The version's own title.
  if (!spec.title && !spec.fromVersion) askTitle(spec.request, titleKind(spec));
}

/** Answers with {out}, what the model wrote or asked; {message}, what went wrong; or {cancelled}. */
async function requestWrite(job, spec) {
  const { signal } = job.controller;
  try {
    await attachLoras(spec);
    const out = await streamJson("/warp-studio/llm/write", spec.payload, signal, (piece) => {
      addPiece(job, piece);
      paintLiveSoon();
    });
    if (out.error) return { message: String(out.error) };
    const answer = String(out.question ?? out.text ?? "").trim();
    return answer ? { out } : { message: "The model returned no text." };
  } catch (error) {
    if (error?.name === "AbortError") return { cancelled: true };
    return { message: String(error?.message ?? error) };
  }
}

function finish(chat, spec, out) {
  const written = {
    now: Date.now(),
    text: String(out.text),
    model: spec.model,
    systemPrompt: spec.systemPrompt,
    // What it was written with, and the system prompt's text as the server read it.
    temperature: spec.temperature,
    thinkingLevel: spec.thinkingLevel,
    loraScope: spec.loraScope,
    server: spec.server,
    systemPromptKey: keepSystemPrompt(chat, out.system_prompt_text),
    cost: out.cost,
    seconds: out.seconds,
    usage: out.usage,
    suggestions: resolveSuggestions(out.suggestions, spec.loraRefs),
    activeLoras: spec.activeLoras ?? [],
    questions: spec.turns ?? [],
    reasoning: String(out.reasoning ?? ""),
  };
  const version = writeOver(chat, spec, written) ?? addWritten(chat, spec, written);
  unfoldTo(chat, version.id);
  dropQuestion(chat);
  nameVersion(chat, version, spec);
  // The new answer is the one open card.
  if (view?.chatId === chat.id) view.open = version.id;
  keepAnswer(chat, spec);
  toast("success", "Prompt ready", chat.title);
}

/**
 * A Retry writes over its version. Null when something was made from it
 * meanwhile or it is gone: then the answer is a new version, so nothing is lost.
 */
function writeOver(chat, spec, written) {
  if (!spec.replaceId || hasFollowUps(chat, spec.replaceId)) return null;
  const version = replaceVersion(chat, spec.replaceId, written);
  if (version) comparisons.delete(version.id);
  return version;
}

function addWritten(chat, spec, written) {
  return addVersion(chat, {
    id: uid(),
    request: spec.request,
    // A Recreate keeps the title of the version it wrote again: same request.
    title: spec.title ?? "",
    images: spec.images,
    baseId: spec.baseId,
    ...written,
  });
}

/** Saves the answer, and marks the chat when it is not the one on screen. */
function keepAnswer(chat, spec) {
  // The first version titles the chat with its first words; a generated title wins.
  if (spec.aiTitle) setAutoTitle(chat, spec.aiTitle);
  save();
  if (view?.chatId !== chat.id) markUnseen(chat.id, spec.origin);
}

/** The AI asked instead of writing: the step waits in the chat for the answer. */
function askQuestion(chat, spec, out) {
  openQuestion(chat, spec, String(out.question), Date.now());
  keepAnswer(chat, spec);
  toast("info", "The AI has a question", chat.title);
}

/** Ask the cheap model for a title while the prompt is written. On failure the first words stay. */
async function nameChat(chat, spec) {
  if (chat.titleEdited) return;
  const source = spec.request || spec.payload?.previous_result || "";
  // Named for what its first prompt shows; a first version that is a new prompt shares this answer.
  const named = await askTitle(source, "chat");
  spec.aiTitle = named;
  if (!setAutoTitle(chat, named)) return;
  save();
  if (!view) return;
  renderRail();
  if (view.chatId === chat.id) renderTitle();
}

/** A version gets its title when the cheap model answers; until then its request stands in. */
function nameVersion(chat, version, spec) {
  if (version.title || !version.request) return;
  askTitle(version.request, titleKind(spec)).then((title) => giveTitle(chat, version, title));
}

/**
 * A title for a version that still has none, saved and shown. In place: drawing
 * the chat again would take the caret out of the box you type in.
 */
function giveTitle(chat, version, title) {
  if (!title || version.title || !chat.versions.includes(version)) return;
  setVersionTitle(version, title);
  save();
  if (view?.chatId !== chat.id) return;
  const line = cardOf(version.id)?.querySelector(".wpw-head-text");
  if (line) {
    line.textContent = rowLine(chat, version);
    line.classList.remove("is-empty");
  }
  renderStart(chat);
}

// Naming the versions from before titles: once per page, and again only if it could not finish.
let titlesNamed = false;
const NAMING_AT_ONCE = 3;

/**
 * Every version the AI wrote that has no title yet gets one, a few at a time,
 * in the background: the versions from before titles were kept. Only with a
 * server that names edits for what they change (it says which kind it named);
 * with an older one nothing is named, and the next opening after a restart
 * tries again.
 */
async function nameUntitled() {
  if (titlesNamed || !store) return;
  titlesNamed = true;
  const todo = untitledVersions(store);
  let named = 0;
  const work = async () => {
    while (todo.length && titlesNamed) {
      const { chat, version } = todo.shift();
      const kind = titleKind(version);
      const out = await titleOf(version.request, kind);
      if (!out) continue;
      if (out.kind !== kind) {
        if (titlesNamed) {
          console.warn(
            "[WarpPipe] Prompt Writer: restart ComfyUI to name the older versions; the server does not name edits yet."
          );
        }
        titlesNamed = false;
        return;
      }
      if (!version.title) named++;
      giveTitle(chat, version, out.title);
    }
  };
  await Promise.all(Array.from({ length: NAMING_AT_ONCE }, work));
  if (named) console.info(`[WarpPipe] Prompt Writer: named ${named} older versions.`);
}

/** After Stop, the request goes back into the composer, or stays with the chat when that is in use. */
function takeBack(chat, spec) {
  const draft = draftOf(chat.id);
  if (draft.text.trim() || draft.images.length || draft.uploading) {
    recordFailure(chat, spec, STOPPED, Date.now());
    save();
  } else {
    fillDraft(chat, spec);
  }
}

/** Put a request back into the composer with its images and starting point, or an answer back. */
function fillDraft(chat, spec) {
  const draft = draftOf(chat.id);
  const answering = spec.answer != null;
  const merged = mergedDraft(
    draft,
    {
      text: (answering ? spec.answer : spec.request) ?? "",
      images: answering ? [] : (spec.images ?? []).filter((name) => typeof name === "string"),
    },
    MAX_IMAGES
  );
  draft.text = merged.text;
  draft.images = merged.images;
  if (!answering) draft.base = spec.baseId ?? NEW_PROMPT;
  if (merged.overflow) {
    draft.note = { text: `At most ${MAX_IMAGES} images per request.`, isError: true };
  }
  if (view?.chatId === chat.id) {
    view.input.value = draft.text;
    growInput();
  }
}

/** Show the composer again after a request moved back into it. */
function focusComposer() {
  renderRail();
  renderChat(false);
  focusAtEnd(view.input);
}

function focusAtEnd(field) {
  field.focus();
  field.setSelectionRange(field.value.length, field.value.length);
}

/** The request of a step that waits for an answer goes back into the input instead. */
function rewindQuestion(chat) {
  if (jobs.has(chat.id)) return;
  const step = dropQuestion(chat);
  if (!step) return;
  // A failed answer goes with its question.
  if (chat.failure?.answer != null) clearFailure(chat);
  fillDraft(chat, step);
  save();
  focusComposer();
}

/** The same for a request that failed, which never became a version. */
function rewindFailure(chat) {
  const failure = chat.failure;
  clearFailure(chat);
  if (failure) fillDraft(chat, failure);
  save();
  focusComposer();
}

/** A failed request built again from what the chat kept, so a Retry works after a reload too. */
function retrySpec(chat, failure) {
  const step = { ...failure, baseText: textOf(chat, failure.baseId) };
  const spec = writeSpec(chat, step, imagesFor(failure.images).images);
  spec.titleAsked = true;
  return spec;
}

// --- Images -------------------------------------------------------------------

async function uploadImage(file) {
  const body = new FormData();
  body.append("image", file);
  const response = await api.fetchApi("/upload/image", { method: "POST", body });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const data = await response.json();
  return data.subfolder ? `${data.subfolder}/${data.name}` : data.name;
}

async function addImages(chatId, files) {
  const images = imagesIn(files);
  if (!images.length) return;
  const draft = draftOf(chatId);
  const room = Math.max(0, MAX_IMAGES - draft.images.length - draft.uploading);
  if (images.length > room) setNote(chatId, `At most ${MAX_IMAGES} images per request.`, true);
  const chips = () => {
    if (view?.chatId === chatId) renderChips();
  };
  const accepted = images.slice(0, room);
  draft.uploading += accepted.length;
  chips();
  for (const file of accepted) {
    try {
      // The draft may hold another list by the time the upload is done.
      const name = await uploadImage(file);
      draft.images.push(name);
    } catch (error) {
      setNote(chatId, `Upload failed: ${error?.message ?? error}`, true);
    }
    draft.uploading -= 1;
    chips();
  }
}

function imagesIn(files) {
  return [...(files ?? [])].filter((file) => file.type.startsWith("image/"));
}

function pickImages() {
  const chatId = view.chatId;
  // No chat yet while they are being read.
  if (!chatId) return;
  const input = el("input", { type: "file", accept: "image/*", multiple: true });
  input.addEventListener("change", () => addImages(chatId, input.files));
  input.click();
}

function hasFiles(event) {
  return [...(event.dataTransfer?.types ?? [])].includes("Files");
}

// --- Rendering ----------------------------------------------------------------

function refresh(chatId) {
  if (!view) return;
  renderRail();
  if (view.chatId !== chatId) return;
  renderTitle();
  renderChat(true);
}

/** The conversation and what is under it. `stick` scrolls to its end. */
function renderChat(stick) {
  renderConvo(stick);
  renderChips();
  renderSend();
  renderNote();
}

function renderTitle() {
  const chat = currentChat();
  view.title.textContent = chat?.title || "New chat";
}

function failedText(failure) {
  return failure.message === STOPPED ? "Stopped" : "Failed";
}

function renderRail() {
  if (view.railRenaming) return;
  const top = view.chats.scrollTop;
  view.chats.replaceChildren(...sortedChats(store).map(railRow));
  view.chats.scrollTop = top;
}

const MENU_W = 130;
const MENU_H = 76;

function openChatMenu(chat, anchor) {
  if (closesPopover(chat.id)) return;
  const root = el(
    "div",
    { class: "wpw-pop wpw-chat-menu" },
    button(
      "Rename",
      thenClose(() => beginRailRename(chat)),
      "wpw-menu-item"
    ),
    button(
      "Delete",
      thenClose(() => {
        view.confirmDelete = chat.id;
        renderRail();
      }),
      "wpw-menu-item is-danger"
    )
  );
  const box = anchor.getBoundingClientRect();
  const below = box.bottom + 2 + MENU_H <= window.innerHeight;
  root.style.top = `${below ? box.bottom + 2 : box.top - 2 - MENU_H}px`;
  root.style.left = `${Math.max(4, box.right - MENU_W)}px`;
  openPopover(chat.id, anchor, root);
}

/** The title in the list becomes a field. Enter or leaving it saves; Esc cancels. */
function beginRailRename(chat) {
  view.railRename = chat.id;
  view.renaming = { cancel: () => endRailRename(chat, false) };
  renderRail();
  view.railRenaming = true;
  const input = view.chats.querySelector(".wpw-rename-input");
  input?.focus();
  input?.select();
}

function endRailRename(chat, commit) {
  if (!view?.railRenaming) return;
  const value = view.chats.querySelector(".wpw-rename-input")?.value.trim() ?? "";
  view.railRenaming = false;
  view.railRename = null;
  view.renaming = null;
  if (commit && value && value !== chat.title) {
    renameChat(chat, value);
    save();
  }
  renderRail();
  if (chat.id === view.chatId) renderTitle();
}

function railRow(chat) {
  if (view.railRename === chat.id) return renameRow(chat);
  if (view.confirmDelete === chat.id) return confirmRow(chat);
  const more = iconButton("pi-ellipsis-v", () => openChatMenu(chat, more), "wpw-chat-more", "More");
  return el(
    "div",
    { class: `wpw-chat${chat.id === view.chatId ? " is-open" : ""}` },
    el(
      "button",
      { type: "button", class: "wpw-chat-open", onClick: () => selectChat(chat.id) },
      el(
        "div",
        { class: "wpw-chat-title" },
        el("span", { text: chat.title, title: chat.title }),
        unseen.has(chat.id) && unseenMark(chat)
      ),
      chatStatus(chat)
    ),
    more
  );
}

function renameRow(chat) {
  return el(
    "div",
    { class: "wpw-chat wpw-confirm" },
    el("input", {
      class: "wpw-rename-input",
      value: chat.title ?? "",
      maxLength: 120,
      onBlur: () => endRailRename(chat, true),
      onKeydown: (event) => {
        if (event.key === "Enter") endRailRename(chat, true);
      },
    })
  );
}

function confirmRow(chat) {
  return el(
    "div",
    { class: "wpw-chat wpw-confirm" },
    el("span", { text: `Delete "${chat.title}"?` }),
    button("Delete", () => removeChat(chat), "wpw-btn wpw-danger"),
    button("Keep", () => {
      view.confirmDelete = null;
      renderRail();
    })
  );
}

function unseenMark(chat) {
  return el(
    "span",
    { class: "wpw-check", title: chat.pending ? "The AI has a question" : "Finished" },
    icon(chat.pending ? "pi-question-circle" : "pi-check")
  );
}

/** The line under a chat's title: what it is doing or waits for, else its versions and age. */
function chatStatus(chat) {
  const line = (extra, ...content) => el("div", { class: `wpw-chat-sub${extra}` }, ...content);
  const job = jobs.get(chat.id);
  if (job) {
    return line(
      " is-writing",
      el("span", { class: "wpw-spin" }),
      "Writing ",
      secondsEl(job.startedAt)
    );
  }
  const failure = shownFailure(chat);
  if (failure) return line(" is-failed", failedText(failure));
  if (chat.pending) return line(" is-question", "Waiting for your answer");
  const when = timeAgo(chat.updated);
  return line(
    "",
    el("span", { text: versionsWord(chat.versions.length) }),
    when && el("span", { text: when })
  );
}

/** The undo arrow on a card's first line: its request goes back into the input. */
function rewindButton(onRewind) {
  return iconButton(
    "pi-undo",
    (event) => {
      event.stopPropagation();
      onRewind();
    },
    "wpw-rewind is-shown",
    REWIND_TITLE
  );
}

/** Opens or closes one of a card's parts, by its key in one of the view's sets; the card stays put. */
function flip(set, key) {
  return () =>
    keepInPlace(key, () => {
      if (set.has(key)) set.delete(key);
      else set.add(key);
      renderConvo(false);
    });
}

/** What the model is doing, from what has come so far. */
function phaseOf(job) {
  if (job.text) return "Writing";
  if (job.thinking) return "Thinking";
  return "Waiting for the model";
}

function tokensText(job) {
  return job.tokens ? `≈ ${Number(job.tokens).toLocaleString("en-US")} tokens` : "";
}

/**
 * The card of a write in progress, with handles to fill as the pieces come.
 * Its thinking stays folded until you open it, and stays open once you did.
 */
function liveCard(chat, job, label) {
  const phase = el("span", { text: phaseOf(job) });
  const tokens = el("span", { text: tokensText(job) });
  const status = el(
    "span",
    { class: "wpw-status" },
    el("span", { class: "wpw-spin" }),
    phase,
    secondsEl(job.startedAt),
    tokens
  );
  const key = `live:${chat.id}`;
  const open = view.thinking.has(key);
  const body = el("div", { class: "wpw-thinking-text", text: job.thinking });
  body.hidden = !open;
  const block = el(
    "div",
    { class: "wpw-meta" },
    metaToggle("Thinking", {
      open,
      onToggle: flip(view.thinking, key),
      title: "What the model thinks before it writes",
    })
  );
  block.hidden = !job.thinking;
  const text = el("div", { class: "wpw-text is-live", text: job.text });
  text.hidden = !job.text;
  view.live = { chatId: chat.id, phase, tokens, thinking: { block, body }, text };
  // A Retry writes in its version's place, under its title.
  const line = job.title ? { text: job.title } : requestText(job);
  return el(
    "div",
    { class: "wpw-card is-open is-writing" },
    cardHead({ label, ...line, status }),
    stepTurns(job),
    // Above the text, so opening it never moves the switch.
    block,
    body,
    text
  );
}

let livePaint = null;

/** Pieces come fast; the card catches up a few times a second. */
function paintLiveSoon() {
  livePaint ??= setTimeout(() => {
    livePaint = null;
    paintLive();
  }, LIVE_MS);
}

function paintLive() {
  const live = view?.live;
  const job = live ? jobs.get(live.chatId) : null;
  if (!job || view.chatId !== live.chatId) return;
  const convo = view.convo;
  const following = convo.scrollHeight - convo.scrollTop - convo.clientHeight < 60;
  live.phase.textContent = phaseOf(job);
  live.tokens.textContent = tokensText(job);
  if (job.thinking) {
    live.thinking.block.hidden = false;
    live.thinking.body.textContent = job.thinking;
    live.thinking.body.scrollTop = live.thinking.body.scrollHeight;
  }
  // Set even when empty: a retract takes back text already shown.
  live.text.hidden = !job.text;
  live.text.textContent = job.text;
  if (following) convo.scrollTop = convo.scrollHeight;
}

/**
 * The fold control in the graph's margin, beside a version's dot: − folds the
 * versions made from it that lead away from the kept ones, + shows them again.
 * Null when folding would hide nothing.
 */
function foldToggle(chat, version, keep) {
  if (!canFold(chat, version.id, keep)) return null;
  const folded = chat.folded.includes(version.id);
  const count = foldedCount(chat, version.id, keep);
  return iconButton(
    folded ? "pi-plus" : "pi-minus",
    () => {
      toggleFold(chat, version.id);
      save();
      renderConvo(false);
    },
    "wpw-fold",
    folded
      ? `Show the ${versionsWord(count)} folded under v${version.n}`
      : `Fold the other versions made from v${version.n}`
  );
}

/** How many versions a fold hides now. */
function foldedTag(chat, version, keep) {
  const count = foldedCount(chat, version.id, keep);
  if (!count) return null;
  return el("span", {
    class: "wpw-fold-count",
    text: `+${count}`,
    title: `${versionsWord(count)} folded`,
  });
}

/** The chat's target, by its label: the graph may have changed since it was chosen. */
function refreshTargets() {
  view.targets = listTargets(app.rootGraph) ?? [];
  const label = currentChat()?.targetLabel;
  view.targetNode = resolveTarget(view.targets, label, view.promptNode)?.node ?? null;
  renderTargets();
}

function targetIndex() {
  return view.targets.findIndex((target) => target.node === view.targetNode);
}

function targetNow() {
  return view.targets[targetIndex()] ?? null;
}

function targetWidget(name) {
  return targetNow()?.node?.widgets?.find((w) => w.name === name);
}

/** The options are rebuilt only when they change, so a re-render cannot close an open list. */
function renderTargets() {
  const select = view.target;
  const labels = view.targets.length
    ? view.targets.map((target) => target.label)
    : ["No Prompt + LoRAs"];
  const key = labels.join("\n");
  if (select.dataset.labels !== key) {
    select.dataset.labels = key;
    select.replaceChildren(...labels.map((label) => el("option", { text: label })));
  }
  select.disabled = !view.targets.length;
  select.selectedIndex = Math.max(0, targetIndex());
}

function chooseTarget() {
  const chat = currentChat();
  const target = view.targets[view.target.selectedIndex];
  if (!chat || !target) return;
  chat.targetLabel = target.label;
  save();
  renderConvo(false);
  renderChips();
}

function labelOfNode(node) {
  return (listTargets(app.rootGraph) ?? []).find((target) => target.node === node)?.label ?? null;
}

/** Send to ComfyUI, naming the group (or node) it writes into: the one chosen under For. */
function sendButton(version) {
  const where = targetNow()?.label;
  const use = el(
    "button",
    {
      type: "button",
      class: "wpw-btn wpw-primary wpw-send-to",
      title: where
        ? `Write v${version.n} into the prompt box of “${where}” (chosen under For, at the top)`
        : "There is no Prompt + LoRAs in this workflow to write into",
      onClick: () => useVersion(version),
    },
    icon("pi-send"),
    el("span", {
      class: "wpw-send-label",
      text: where ? `Send to ComfyUI (${where})` : "Send to ComfyUI",
    })
  );
  use.disabled = !view.targets.length;
  return use;
}

/** The LoRA boxes of the target that count: the list, and list 2 while it is on. */
function targetLoraWidgets() {
  const second = targetWidget("loras_2_on")?.value === true && targetWidget("loras_2");
  return [targetWidget(LIST_WIDGET), second].filter(Boolean);
}

/** One LoRA under a version. `compact` is for one that was on when the version was written. */
function loraChip(chat, version, item, compact) {
  const { tag, triggers, thumbnail, strength, reason } = item;
  const listed = targetLoraWidgets().some((w) => isLoraListed(w.value, tag));
  // A tag written in the prompt itself is on, but sits in a line of prose.
  const inText = !listed && isLoraListed(targetWidget(TEXT_WIDGET)?.value, tag);
  const on = listed || inText;
  const title = item.title || item.name || tag;
  const words = triggers.join(", ");
  return el(
    "div",
    {
      class: `wpw-lora${on ? " is-added" : ""}${compact ? " is-compact" : ""}`,
      title: words ? `${title}\n${words}` : title,
    },
    thumbnail
      ? el("img", { class: "wpw-lora-thumb", src: thumbnail, alt: "", loading: "lazy" })
      : el("span", { class: "wpw-lora-thumb" }),
    el(
      "span",
      { class: "wpw-lora-body" },
      el(
        "span",
        { class: "wpw-lora-top" },
        el("span", { class: "wpw-lora-title", text: title }),
        el("span", { class: "wpw-lora-strength", text: strength.toFixed(2) })
      ),
      !compact && el("span", { class: "wpw-lora-reason", text: reason })
    ),
    loraSwitch({ on, inText, compact }, () =>
      toggleSuggestion(chat, version, item, { keepText: compact })
    )
  );
}

/** Puts a LoRA in the target's list or takes it out; one in the prompt text is yours to take out. */
function loraSwitch({ on, inText, compact }, onClick) {
  const [add, remove] = compact ? ["Switch on in", "Switch off in"] : ["Add to", "Remove from"];
  const where = targetNow()?.label ?? "the chosen node";
  const toggle = iconButton(
    on ? "pi-check" : "pi-plus",
    onClick,
    "wpw-lora-add",
    inText ? "Written in the prompt text" : `${on ? remove : add} the LoRA list of ${where}`
  );
  toggle.disabled = inText;
  return toggle;
}

function loraRow(label, chips) {
  if (!chips.length) return null;
  return el(
    "div",
    { class: "wpw-suggest" },
    el("div", { class: "wpw-suggest-label", text: label }),
    el("div", { class: "wpw-suggest-row" }, ...chips)
  );
}

/** The LoRAs switch: how many were on, and how many the AI suggests. Null when there are none. */
function loraToggle(version) {
  const active = version.activeLoras?.length ?? 0;
  const suggested = version.suggestions?.length ?? 0;
  if (!active && !suggested) return null;
  const count = (text, extra = "") => el("span", { class: `wpw-toggle-count${extra}`, text });
  return metaToggle(
    "LoRAs",
    {
      open: view.loras.has(version.id),
      onToggle: flip(view.loras, version.id),
      title: "The LoRAs that were on when it was written, and the ones the AI suggests",
    },
    active ? count(`${active} on`) : null,
    suggested ? count(`${suggested} suggested`, " is-new") : null
  );
}

/** What was on when this version was written, then what the LLM would add. */
function loraPanel(chat, version) {
  const chips = (items, compact) =>
    (items ?? []).map((item) => loraChip(chat, version, item, compact));
  return el(
    "div",
    { class: "wpw-panel" },
    loraRow("On when it was written", chips(version.activeLoras, true)),
    loraRow("Suggested", chips(version.suggestions, false))
  );
}

function closeInfo() {
  if (!view?.info) return;
  view.info.remove();
  view.info = null;
}

function openInfo(chat, version) {
  closePopover();
  closeInfo();
  view.info = infoDialog(chat, version, closeInfo);
  view.modal.append(view.info);
  view.info.firstElementChild.focus();
}

/**
 * What changed from the version it was made from, in words added and removed.
 * Open, the prompt above shows its changes instead of the plain text.
 */
function changesToggle(chat, version) {
  const base = versionBase(chat, version);
  if (!base) return null;
  const { stats } = compare(version, base.text);
  if (!stats.added && !stats.removed) {
    return el("span", { class: "wpw-meta-note", text: `Same as ${base.name}` });
  }
  const words = stats.added + stats.removed === 1 ? "word" : "words";
  return metaToggle(
    stats.rewrite ? "Rewritten" : "Changes",
    {
      open: view.changes.has(version.id),
      onToggle: flip(view.changes, version.id),
      title: stats.rewrite
        ? `Mostly rewritten from ${base.name}: show the two side by side`
        : `Show what changed from ${base.name}, in ${words}`,
    },
    el("span", { class: "wpw-diff-added", text: `+${stats.added}` }),
    el("span", { class: "wpw-diff-removed", text: `−${stats.removed}` })
  );
}

/**
 * The row above the prompt: the changes and the LoRAs, and the LoRAs under it
 * when open. Above the prompt, so a switch never moves when the prompt below it
 * turns into its changes. Everything else is in the generation info.
 */
function metaParts(chat, version) {
  const request = requestToggle(version);
  const loras = loraToggle(version);
  const row = [request, changesToggle(chat, version), loras].filter(Boolean);
  if (!row.length) return [];
  return [
    el("div", { class: "wpw-meta" }, ...row),
    request && !view.requestClosed.has(version.id) && requestPanel(chat, version),
    loras && view.loras.has(version.id) && loraPanel(chat, version),
  ];
}

/** The Request switch of a version the AI wrote: open until you close it. */
function requestToggle(version) {
  if (version.kind !== KIND_WRITTEN) return null;
  return metaToggle("Request", {
    open: !view.requestClosed.has(version.id),
    onToggle: flip(view.requestClosed, version.id),
    title: "What you asked for, its images, and the questions the AI asked on the way",
  });
}

/** What you asked for, the questions and answers on the way, and the images it sent. */
function requestPanel(chat, version) {
  if (view.recreating?.id === version.id) return recreatePanel(chat, version);
  const { text, empty } = requestText(version);
  return el(
    "div",
    { class: "wpw-panel wpw-request" },
    el(
      "div",
      { class: "wpw-said-grid" },
      ...said("You", text, empty ? " is-empty" : ""),
      ...turnLines(version.questions)
    ),
    stepTurns({ images: version.images })
  );
}

/** Ctrl+Enter in a field sends what it holds. */
function onCtrlEnter(send) {
  return (event) => {
    if (event.key !== "Enter" || !(event.ctrlKey || event.metaKey)) return;
    event.preventDefault();
    send();
  };
}

/**
 * Recreate: the request in a field where it was shown, as it was, to change
 * or not. Recreate sends it as a new version from the same version, with the
 * same images and the settings chosen now.
 */
function recreatePanel(chat, version) {
  const editing = view.recreating;
  const waiting = waitingFor(chat);
  const send = () => writeAgainNow(chat, version, { replace: false, request: editing.text });
  const input = el("textarea", {
    class: "wpw-recreate-input",
    rows: 1,
    value: editing.text,
    placeholder: "Optimise the prompt",
    "aria-label": `Request for a new version beside v${version.n}`,
    onInput: () => {
      editing.text = input.value;
      fitRecreate(input);
    },
    onKeydown: onCtrlEnter(send),
  });
  const go = button(
    "Recreate",
    send,
    "wpw-btn wpw-primary",
    waiting ?? "Write a new version (Ctrl+Enter)"
  );
  go.disabled = !!waiting;
  view.recreateInput = input;
  return el(
    "div",
    { class: "wpw-panel wpw-request is-editing" },
    input,
    stepTurns({ images: version.images }),
    el("div", { class: "wpw-recreate-row" }, button("Cancel", endRecreate), go)
  );
}

// Ten lines; a longer request scrolls in its field.
const RECREATE_MAX_HEIGHT = 10 * 19 + 14;

function fitRecreate(input) {
  input.style.height = "auto";
  input.style.height = `${Math.min(input.scrollHeight + 2, RECREATE_MAX_HEIGHT)}px`;
}

/** Recreate from the ⋮: the version opens with its request ready to change. */
function beginRecreate(chat, version) {
  if (waitingFor(chat)) return;
  flushEdits();
  view.requestClosed.delete(version.id);
  keepInPlace(version.id, () => {
    view.open = version.id;
    view.recreating = { id: version.id, text: version.request ?? "" };
    renderConvo(false);
  });
  if (view.recreateInput?.isConnected) focusAtEnd(view.recreateInput);
}

/** Cancel, Esc, or another version opened: the request is shown again as it was. */
function endRecreate() {
  const id = view.recreating?.id;
  if (!id) return;
  keepInPlace(id, () => {
    view.recreating = null;
    renderConvo(false);
  });
}

/** Why this version cannot be deleted now: something under way starts from it or its follow-ups. */
function deleteBlock(chat, version) {
  const ids = new Set(branchOf(chat, version.id).map((v) => v.id));
  const touches = (step) => !!step && (ids.has(step.baseId) || ids.has(step.replaceId));
  if (touches(jobs.get(chat.id))) return "A write in progress starts from it. Stop it first.";
  if (touches(chat.pending))
    return "The question below starts from it. Answer it or take it back first.";
  if (failuresOf(chat).some(touches))
    return "A failed request starts from it. Retry it or take it back first.";
  return null;
}

/** One line of a version's menu: an icon, what it does, and a quiet line saying more. */
function menuItem(name, label, { sub = null, onClick, disabled = false, danger = false }) {
  return el(
    "button",
    {
      type: "button",
      class: `wpw-vmenu-item${danger ? " is-danger" : ""}`,
      role: "menuitem",
      disabled,
      onClick,
    },
    icon(name),
    el(
      "span",
      { class: "wpw-vmenu-words" },
      el("span", { class: "wpw-vmenu-label", text: label }),
      sub && el("span", { class: "wpw-vmenu-sub", text: sub })
    )
  );
}

/**
 * The ⋮ menu of a version: its generation info and using it as the input;
 * Retry and Recreate side by side, each saying what it does; and deleting it,
 * which asks first in the menu itself.
 */
function openVersionMenu(chat, version, anchor) {
  if (closesPopover(version.id)) return;
  const root = el("div", { class: "wpw-pop wpw-vmenu", role: "menu" });
  const draw = (children) => {
    root.replaceChildren(...children);
    placeMenu(root, anchor);
  };
  // Every version made from it goes with it.
  const more = branchOf(chat, version.id).length - 1;
  const items = versionItems(chat, version, more, () => draw(confirm));
  const confirm = confirmItems(chat, version, more, () => draw(items));
  openPopover(version.id, anchor, root);
  anchor.classList.add("is-active");
  draw(items);
}

/** Under the ⋮, or above it when there is no room below. */
function placeMenu(root, anchor) {
  const at = anchor.getBoundingClientRect();
  const box = root.getBoundingClientRect();
  const below = at.bottom + 4 + box.height <= window.innerHeight - 8;
  root.style.top = `${below ? at.bottom + 4 : Math.max(8, at.top - 4 - box.height)}px`;
  root.style.left = `${Math.max(8, Math.min(at.right - box.width, window.innerWidth - box.width - 8))}px`;
}

function versionItems(chat, version, more, onDelete) {
  const n = version.n;
  const chosen = chosenStart(chat) === version.id;
  const blocked = deleteBlock(chat, version);
  const rule = () => el("div", { class: "wpw-vmenu-rule" });
  return [
    menuItem("pi-info-circle", "Generation info", {
      sub: "Request, prompts, model, cost and thinking",
      onClick: thenClose(() => openInfo(chat, version)),
    }),
    menuItem(chosen ? "pi-check" : "pi-pencil", chosen ? "Used as input" : "Use as input", {
      sub: `Your next request edits v${n}${chosen ? "" : ". Sends nothing"}`,
      disabled: chosen,
      onClick: thenClose(() => continueFrom(chat, version)),
    }),
    ...(version.kind === KIND_WRITTEN ? [rule(), ...writeAgainItems(chat, version)] : []),
    rule(),
    menuItem("pi-trash", `Delete v${n}`, {
      sub: blocked ?? (more ? `With the ${versionsWord(more)} made from it` : "Asks first"),
      disabled: !!blocked,
      danger: true,
      onClick: onDelete,
    }),
  ];
}

function writeAgainItems(chat, version) {
  const n = version.n;
  const waiting = waitingFor(chat);
  const followed = hasFollowUps(chat, version.id);
  const retrySub = followed
    ? `Versions were made from v${n}: use Recreate`
    : `Write it again and replace v${n}`;
  return [
    menuItem("pi-refresh", "Retry", {
      sub: waiting ?? retrySub,
      disabled: !!waiting || followed,
      onClick: thenClose(() => writeAgainNow(chat, version, { replace: true })),
    }),
    menuItem("pi-clone", "Recreate", {
      sub: waiting ?? `Change the request if you like, then a new version. v${n} stays`,
      disabled: !!waiting,
      onClick: thenClose(() => beginRecreate(chat, version)),
    }),
  ];
}

function confirmItems(chat, version, more, onKeep) {
  const what = more ? `v${version.n} and the ${versionsWord(more)} made from it` : `v${version.n}`;
  return [
    el("div", {
      class: "wpw-vmenu-confirm",
      text: `Delete ${what}? This cannot be undone.`,
    }),
    el(
      "div",
      { class: "wpw-vmenu-buttons" },
      button("Keep", onKeep),
      button(
        "Delete",
        thenClose(() => removeVersion(chat, version)),
        "wpw-btn wpw-danger"
      )
    ),
  ];
}

/** The open version: the one you opened, else the newest; none once you closed it. */
const NONE_OPEN = "none";

function openVersionId(chat) {
  if (view.open === NONE_OPEN) return null;
  return versionOf(chat, view.open)?.id ?? chat.versions.at(-1)?.id ?? null;
}

function cardOf(id) {
  return view?.convo.querySelector(`.wpw-card[data-id="${CSS.escape(id)}"]`);
}

/**
 * Whatever opens or closes, the card you pressed stays where it is on the
 * screen: the conversation scrolls by what moved above it.
 */
function keepInPlace(id, change) {
  const top = () => cardOf(id)?.getBoundingClientRect().top;
  const before = top();
  change();
  const after = top();
  if (before != null && after != null) view.convo.scrollTop += after - before;
}

/** One version open at a time: opening one closes the one that was open. */
function toggleOpen(chat, version) {
  const next = openVersionId(chat) === version.id ? NONE_OPEN : version.id;
  keepInPlace(version.id, () => {
    view.open = next;
    // Closing the card you were recreating from lets the change go.
    view.recreating = null;
    renderConvo(false);
  });
}

/**
 * A version: closed, one line with its number and title; open, a card with
 * the changes and LoRAs above the prompt, and Send to ComfyUI under it. Its ⋮
 * holds everything else. Only one is open at a time; the newest open is
 * editable.
 */
function versionCard(chat, version, newest, keep) {
  const written = version.kind === KIND_WRITTEN;
  const menu = iconButton(
    "pi-ellipsis-v",
    (event) => {
      event.stopPropagation();
      openVersionMenu(chat, version, menu);
    },
    "wpw-icon wpw-card-menu",
    `More for v${version.n}: generation info, retry, recreate, delete`
  );
  const head = cardHead({
    label: `v${version.n}`,
    text: rowLine(chat, version),
    empty: written && !version.title && !version.request,
    folded: foldedTag(chat, version, keep),
    menu,
  });
  head.classList.add("is-toggle");
  head.addEventListener("click", () => toggleOpen(chat, version));
  if (openVersionId(chat) !== version.id) {
    return el("div", { class: "wpw-card", "data-id": version.id }, head);
  }
  return el(
    "div",
    { class: "wpw-card is-open", "data-id": version.id },
    head,
    ...metaParts(chat, version),
    cardText(chat, version, newest),
    el("div", { class: "wpw-actions is-block" }, sendButton(version))
  );
}

/** The prompt of an open card: its changes, a field to type in for the newest, or the text. */
function cardText(chat, version, newest) {
  if (view.changes.has(version.id) && versionBase(chat, version)) return changesView(chat, version);
  if (!newest) return el("div", { class: "wpw-text", text: version.text });
  const editor = el("textarea", {
    class: "wpw-editor",
    value: version.text,
    spellcheck: false,
    onInput: () => fitEditor(editor),
    onBlur: () => saveEdit(entry),
  });
  const entry = { chat, version, editor };
  view.editors.push(entry);
  return editor;
}

function renderConvo(stick) {
  flushEdits();
  const chat = currentChat();
  const caret = recreateCaret();
  view.recreateInput = null;
  view.editors = [];
  view.live = null;
  view.graph = null;
  view.graphWatch.disconnect();
  if (!chat) {
    view.convo.replaceChildren();
    return;
  }
  refreshTargets();
  const entries = historyEntries(chat);
  const top = view.convo.scrollTop;
  if (entries.length) showHistory(chat, entries);
  else showEmptyHint();
  for (const { editor } of view.editors) fitEditor(editor);
  restoreRecreate(caret);
  updateGraph();
  view.convo.scrollTop = stick ? view.convo.scrollHeight : top;
}

/** Drawn again while you type in Recreate's field, the field keeps the caret. */
function recreateCaret() {
  const field = view.recreateInput;
  return document.activeElement === field ? [field.selectionStart, field.selectionEnd] : null;
}

function restoreRecreate(caret) {
  const field = view.recreateInput;
  if (!field?.isConnected) return;
  fitRecreate(field);
  if (!caret) return;
  field.focus({ preventScroll: true });
  field.setSelectionRange(...caret);
}

function showHistory(chat, entries) {
  const svg = svgEl("svg", { class: "wpw-graph", "aria-hidden": "true" });
  const history = el(
    "div",
    { class: "wpw-history" },
    svg,
    ...entries.map((e) => e.toggle),
    ...entries.map((e) => e.card)
  );
  view.graph = { chat, entries, history, svg };
  view.convo.replaceChildren(history);
  view.graphWatch.observe(history);
}

function showEmptyHint() {
  view.convo.replaceChildren(
    el("div", {
      class: "wpw-hint",
      text: "Describe the prompt you want. To change the prompt that is in the node, choose Edit current prompt below.",
    })
  );
  alignComposer();
}

/**
 * The cards from top to bottom, as {id, baseId, kind, card, toggle}: the
 * versions no fold hides, then what is not a version yet.
 */
function historyEntries(chat) {
  const job = jobs.get(chat.id);
  const newest = chat.versions.at(-1);
  const keep = neverFolded(chat, job);
  const entries = visibleVersions(chat, keep).map((version) => {
    // A Retry writes in the place of the version it writes over.
    const writing = version.id === job?.replaceId;
    return {
      id: version.id,
      baseId: version.baseId,
      kind: writing ? NEXT : version.kind,
      card: writing
        ? liveCard(chat, job, `v${version.n}`)
        : versionCard(chat, version, version === newest, keep),
      toggle: foldToggle(chat, version, keep),
    };
  });
  const coming = entries.some((entry) => entry.kind === NEXT) ? null : comingStep(chat, job);
  if (coming) entries.push({ id: NEXT, kind: NEXT, ...coming });
  return entries;
}

/**
 * Folding never hides where you are working: the newest version, the one the next
 * request edits, what a write, question or failure starts from, and their paths.
 */
function neverFolded(chat, job) {
  const steps = [job, chat.pending, shownFailure(chat)];
  return keptPaths(chat, [
    chat.versions.at(-1)?.id,
    chosenStart(chat),
    ...steps.flatMap((step) => [step?.baseId, step?.replaceId]),
  ]);
}

/** The write in progress, failure or question under the versions: where it starts and its card. */
function comingStep(chat, job) {
  const label = `v${nextVersionNumber(chat)}`;
  if (job) return { baseId: job.baseId, card: liveCard(chat, job, label) };
  const failure = shownFailure(chat);
  if (failure) return { baseId: failure.baseId, card: failureCard(chat, failure, label) };
  if (chat.pending) return { baseId: chat.pending.baseId, card: questionCard(chat, label) };
  return null;
}

function failureCard(chat, failure, label) {
  // What a failed Retry would have written over: its number, not a new one.
  const over = versionOf(chat, failure.replaceId);
  const status = over && failure.message !== STOPPED ? "Retry failed" : failedText(failure);
  return el(
    "div",
    { class: "wpw-card is-open is-error" },
    cardHead({
      label: over ? `v${over.n}` : label,
      ...(over?.title ? { text: over.title } : requestText(failure)),
      status: el("span", { class: "wpw-status", text: status }),
      rewind: rewindButton(() => rewindFailure(chat)),
    }),
    stepTurns(failure),
    el("div", { class: "wpw-error-text", text: failure.message }),
    el(
      "div",
      { class: "wpw-actions is-block" },
      labelledButton(
        "pi-refresh",
        "Retry",
        () => launch(chat, retrySpec(chat, failure), { retry: true }),
        "wpw-btn wpw-primary"
      )
    )
  );
}

function questionCard(chat, label) {
  return el(
    "div",
    { class: "wpw-card is-open is-question" },
    cardHead({
      label,
      ...requestText(chat.pending),
      status: el("span", { class: "wpw-status", text: "Waiting for your answer" }),
      rewind: rewindButton(() => rewindQuestion(chat)),
    }),
    stepTurns(chat.pending, chat.pending.question),
    el("div", {
      class: "wpw-hint-line",
      text: "Answer in the input below, or take your request back with the undo arrow.",
    })
  );
}

let graphFrame = null;

/** Cards change height as they open, stream and are typed in; the graph follows once a frame. */
function scheduleGraph() {
  graphFrame ??= requestAnimationFrame(() => {
    graphFrame = null;
    updateGraph();
  });
}

function updateGraph() {
  const graph = view?.graph;
  if (!graph?.history.isConnected) return;
  const { chat } = graph;
  const gutter = drawGraph(graph, chosenStart(chat), (version) => continueFrom(chat, version));
  alignComposer(gutter);
}

/**
 * The input lines up with the cards above it: the same left edge past the
 * graph, and the same right edge however wide the scroll bar is.
 */
function alignComposer(gutter = 0) {
  const scrollbar = view.convo.offsetWidth - view.convo.clientWidth;
  view.composer.style.paddingLeft = `${COMPOSER_PAD + gutter}px`;
  view.composer.style.paddingRight = `${COMPOSER_PAD + scrollbar}px`;
}

function chip(className, children, onClear, clearTitle) {
  return el(
    "span",
    { class: `wpw-chip ${className}` },
    ...children,
    onClear &&
      el("button", {
        type: "button",
        class: "wpw-chip-x",
        text: "×",
        title: clearTitle,
        "aria-label": clearTitle,
        onClick: onClear,
      })
  );
}

/** The options are rebuilt only when they change, so a re-render cannot close an open list. */
function renderStart(chat) {
  // One version on offer: the chosen one. Another is chosen by its dot in the graph.
  const options = startOptions(chat, targetNow()?.label, draftOf(chat.id).base);
  const key = options.map((option) => `${option.value}\t${option.label}`).join("\n");
  if (view.start.dataset.options !== key) {
    view.start.dataset.options = key;
    view.start.replaceChildren(
      ...options.map((option) => el("option", { value: option.value, text: option.label }))
    );
  }
  view.start.value = chosenStart(chat);
  view.startIcon.className = `pi ${view.start.value === NEW_PROMPT ? "pi-sparkles" : "pi-pencil"}`;
  // The graph lights up the chosen version and its path.
  scheduleGraph();
}

function chooseStart() {
  const chat = currentChat();
  if (!chat) return;
  const value = view.start.value;
  draftOf(chat.id).base = value;
  // A version picked from under a fold stays shown after the next pick too.
  if (versionOf(chat, value) && !visibleVersions(chat).some((v) => v.id === value)) {
    unfoldTo(chat, value);
    save();
  }
  // What folding keeps shown follows the choice.
  renderConvo(false);
  renderStart(chat);
}

function renderChips() {
  const chat = currentChat();
  if (!chat) {
    view.attached.replaceChildren();
    view.toolsLeft.replaceChildren();
    return;
  }
  const draft = draftOf(chat.id);
  // An answer goes with the request's own images and starting point.
  const answering = !!chat.pending;
  const images = answering ? [] : draft.images.map((name) => imageChip(draft, name));
  if (draft.uploading > 0) images.push(chip("", ["Uploading…"]));
  renderStart(chat);
  view.attached.replaceChildren(...images);
  const tools = answering
    ? [chip("is-base", [icon("pi-question-circle"), "Answering the question"])]
    : [view.attach, view.startChip];
  view.toolsLeft.replaceChildren(...tools, view.loraScope);
  renderLoraScope();
}

function imageChip(draft, name) {
  return chip(
    "",
    [el("img", { src: thumbUrl(name), alt: "", title: name })],
    () => {
      draft.images = draft.images.filter((other) => other !== name);
      renderChips();
    },
    "Remove this image"
  );
}

const LORA_SCOPE_TITLES = {
  off: "The LLM is told nothing about LoRAs.",
  list: "The LLM may suggest LoRAs switched off in this node's LoRA list.",
  all: "The LLM may suggest any of your LoRAs for this model.",
};

function drawLoraScope(counts) {
  const shown = loraScopeCounts(counts);
  const scope = loraScope();
  for (const [key, control] of view.loraScopeButtons) {
    const count = key === "off" ? [] : [el("span", { class: "wpw-seg-count", text: shown[key] })];
    control.replaceChildren(LORA_SCOPE_NAMES[key], ...count);
    control.title = LORA_SCOPE_TITLES[key];
    control.classList.toggle("is-on", key === scope);
  }
}

/** The counts follow the target, its model and what is in its boxes; the same ones are not counted twice. */
let loraCounts = { key: null, counts: undefined };

function loraCountsKey(node) {
  if (!node) return "";
  const values = (node.widgets ?? [])
    .filter((w) => BOX_WIDGETS.includes(w.name) || w.name === "loras_2_on")
    .map((w) => String(w.value ?? ""));
  return JSON.stringify([node.id, connectedModelName(node), ...values]);
}

async function renderLoraScope() {
  const node = view.targetNode;
  const key = loraCountsKey(node);
  if (loraCounts.key === key && loraCounts.counts) {
    drawLoraScope(loraCounts.counts);
    return;
  }
  const run = ++loraRun;
  const [list, all] = await Promise.all([loraListsFor(node, "list"), loraListsFor(node, "all")]);
  if (!view || run !== loraRun) return;
  const counts = { list: list?.available.length ?? 0, all: all?.available.length ?? 0 };
  // A failed read is asked again next time.
  loraCounts = list && all ? { key, counts } : { key: null, counts: undefined };
  drawLoraScope(counts);
}

function chooseLoraScope(scope) {
  setSetting(SETTING_LORA_SCOPE, scope);
  drawLoraScope(undefined);
  renderLoraScope();
}

function renderSend() {
  const job = jobs.get(view.chatId);
  const answering = !!currentChat()?.pending;
  view.send.classList.toggle("is-stop", !!job);
  view.sendIcon.className = `pi ${job ? "pi-stop" : "pi-arrow-up"}`;
  const label = job ? "Stop" : `${answering ? "Answer" : "Write"} (Ctrl+Enter)`;
  view.send.title = label;
  view.send.setAttribute("aria-label", label);
  view.input.placeholder = answering ? PLACEHOLDER_ANSWER : PLACEHOLDER_WRITE;
}

function renderNote() {
  const note = view.chatId ? draftOf(view.chatId).note : null;
  view.note.textContent = note?.text ?? "";
  view.note.classList.toggle("is-error", !!note?.isError);
}

function growInput() {
  const input = view.input;
  const least = INPUT_MIN_LINES * INPUT_LINE + INPUT_CHROME;
  const most = INPUT_MAX_LINES * INPUT_LINE + INPUT_CHROME;
  input.style.height = "auto";
  const wanted = input.scrollHeight + 2;
  input.style.height = `${Math.min(most, Math.max(least, wanted))}px`;
  input.style.overflowY = wanted > most ? "auto" : "hidden";
}

function fitEditor(editor) {
  editor.style.height = "auto";
  editor.style.height = `${Math.min(editor.scrollHeight + 2, window.innerHeight * 0.45)}px`;
}

/**
 * Typed text goes to its version, or into a hand edit under it (editVersion
 * decides). A new hand edit takes the composer's choice with it, and the
 * conversation is drawn again only once the press that ended the typing is
 * over, so the button it pressed still gets its click.
 */
function saveEdit(entry) {
  const { chat, version, editor } = entry;
  if (editor.value === version.text) return;
  const out = editVersion(chat, version, editor.value, {
    id: uid(),
    now: Date.now(),
    writingBaseId: jobs.get(chat.id)?.baseId ?? null,
  });
  if (!out) {
    editor.value = version.text;
    fitEditor(editor);
    return;
  }
  if (out.made) {
    const draft = draftOf(chat.id);
    if (draft.base === version.id) draft.base = out.version.id;
    view.successor.set(version.id, out.version.id);
    entry.version = out.version;
    renderAfterPress();
  }
  save();
}

function flushEdits() {
  for (const entry of view?.editors ?? []) saveEdit(entry);
}

/** The version that holds a version's text now: the hand edit typing made of it, if any. */
function current(chat, version) {
  let id = version.id;
  while (view?.successor.has(id)) id = view.successor.get(id);
  return versionOf(chat, id) ?? version;
}

// Whether a mouse button or a finger is down, anywhere.
let pressing = false;
window.addEventListener("pointerdown", () => (pressing = true), true);
window.addEventListener("pointerup", () => (pressing = false), true);
window.addEventListener("pointercancel", () => (pressing = false), true);

function renderAfterPress() {
  const later = () =>
    setTimeout(() => {
      if (!view) return;
      renderConvo(false);
      renderChips();
    }, 0);
  if (pressing) window.addEventListener("pointerup", later, { once: true, capture: true });
  else later();
}

// --- What the controls do ------------------------------------------------------

/** Nothing was written in this chat, asked or answered. */
function isEmptyChat(chat) {
  return !chat.versions.length && !chat.pending && !chat.failure && !jobs.has(chat.id);
}

/**
 * A chat that has written nothing and holds nothing typed is for the node the
 * Prompt Writer was opened from, as New chat would make it. One that has a
 * version, or a draft, keeps the node it was for.
 */
function followOpenedNode(chat) {
  const draft = drafts.get(chat.id);
  const holdsDraft = chat.seedPrompt || draft?.text?.trim() || draft?.images?.length;
  if (!isEmptyChat(chat) || holdsDraft) return;
  const label = labelOfNode(view.promptNode);
  if (!label || chat.targetLabel === label) return;
  chat.targetLabel = label;
  save();
}

function selectChat(id) {
  flushEdits();
  view.chatId = id;
  view.confirmDelete = null;
  // A chat opens on its newest version.
  view.open = null;
  view.recreating = null;
  closeInfo();
  const chosen = currentChat();
  if (chosen) followOpenedNode(chosen);
  markSeen(id);
  takeEarlyText(id);
  view.input.value = draftOf(id).text;
  growInput();
  renderTitle();
  renderRail();
  renderChat(true);
}

/**
 * A chat with nothing in it is reused, so "New chat" cannot pile them up. One
 * that holds a draft or a seed is only reused for its own target: those were
 * written for that node.
 */
function reusableChat(label) {
  const empty = sortedChats(store).filter(isEmptyChat);
  const untouched = (chat) => {
    const draft = drafts.get(chat.id);
    return !chat.seedPrompt && !draft?.text && !draft?.images.length && !draft?.uploading;
  };
  return empty.find((chat) => chat.targetLabel === label) ?? empty.find(untouched) ?? null;
}

function newChat() {
  const label = labelOfNode(view.promptNode);
  const chat =
    reusableChat(label) ??
    createChat(store, { id: uid(), now: Date.now(), seedPrompt: null, targetLabel: label });
  chat.targetLabel = label;
  save();
  selectChat(chat.id);
  view.input.focus();
}

function removeChat(chat) {
  const job = jobs.get(chat.id);
  if (job) {
    job.dropped = true;
    job.controller.abort();
  }
  markSeen(chat.id);
  drafts.delete(chat.id);
  deleteChat(store, chat.id, Date.now());
  save();
  view.confirmDelete = null;
  if (view.chatId === chat.id) openNextChat();
  else renderRail();
}

/**
 * Use as input: the version is chosen under "Edit …" in the input, and that
 * choice lights up. Nothing is sent.
 */
function continueFrom(chat, version) {
  flushEdits();
  // The hand edit typing just made, if it made one.
  draftOf(chat.id).base = current(chat, version).id;
  renderConvo(false);
  renderChips();
  const chip = view.startChip;
  chip.classList.remove("is-flash");
  // Read once, so the animation starts again on a second press.
  void chip.offsetWidth;
  chip.classList.add("is-flash");
  view.input.focus();
}

/** A version goes, with every version made from it; deleteBlock said nothing depends on them. */
function removeVersion(chat, version) {
  flushEdits();
  if (deleteBlock(chat, version)) {
    renderConvo(false);
    return;
  }
  const gone = deleteVersion(chat, version.id, Date.now());
  const draft = draftOf(chat.id);
  if (gone.includes(draft.base)) draft.base = null;
  if (gone.includes(view.open)) view.open = null;
  if (gone.includes(view.recreating?.id)) view.recreating = null;
  for (const id of gone) {
    for (const set of [view.changes, view.thinking, view.loras, view.requestClosed]) set.delete(id);
    view.successor.delete(id);
    comparisons.delete(id);
  }
  save();
  renderRail();
  renderConvo(false);
  renderChips();
}

function useVersion(pressed) {
  flushEdits();
  const chat = currentChat();
  const version = chat ? current(chat, pressed) : pressed;
  const target = targetNow();
  const widget = targetWidget(TEXT_WIDGET);
  if (!widget) {
    setNote(view.chatId, "That node has no text box to write into.", true);
    return;
  }
  if (!version.text.trim()) {
    setNote(view.chatId, "This version is empty.", true);
    return;
  }
  widget.value = version.text;
  widget.callback?.(version.text);
  markSent(version, Date.now());
  save();
  // Before the flash, whose colour would be saved with the graph.
  checkpoint();
  flash(target.node);
  toast("success", `v${version.n} sent to ComfyUI`, target.label);
  closeView();
}

/** The node colours its tags on `input`, which setting a widget's value does not fire. */
function writeLoraList(node, widget, value) {
  widget.value = value;
  widget.callback?.(value);
  const area = textareaOf(app, node, widget);
  if (!area) return;
  // A framework's listener reads the box back, so the box has to hold the new text first.
  area.value = value;
  area.dispatchEvent(new Event("input", { bubbles: true }));
}

/** The open editor is written too, or re-rendering would save its old text back. */
function setVersionText(version, text) {
  version.text = text;
  const open = view.editors.find((item) => item.version === version);
  if (open) open.editor.value = text;
}

/**
 * The only way a suggestion reaches a list: pressing its + adds it, pressing again
 * removes it. `keepText` leaves the version alone: a LoRA that was on when it was
 * written has its trigger words in there already, where the LLM put them.
 */
function toggleSuggestion(chat, version, suggestion, { keepText = false } = {}) {
  flushEdits();
  refreshTargets();
  const widgets = targetLoraWidgets();
  if (!widgets.length) {
    setNote(chat.id, "That node has no LoRA list to add to.", true);
    return;
  }
  const { node } = targetNow();
  const holder = widgets.find((w) => isLoraListed(w.value, suggestion.tag));
  if (holder) switchLoraOff(node, holder, suggestion);
  else switchLoraOn(node, widgets, suggestion);
  if (!keepText) {
    // Into the hand edit typing made of this version, if it made one.
    const into = current(chat, version);
    const text = (holder ? removeTriggerLine : addTriggerLine)(into.text, suggestion.triggers);
    if (text !== into.text) setVersionText(into, text);
  }
  save();
  redraw();
  checkpoint();
  renderConvo(false);
  renderChips();
}

/** Text this added goes away again; a line that was already there is only switched off. */
function switchLoraOff(node, widget, suggestion) {
  const takeOut = suggestion.addedHow === "appended" ? removeLoraTag : disableLoraTag;
  writeLoraList(node, widget, takeOut(String(widget.value ?? ""), suggestion.tag));
  delete suggestion.addedHow;
}

/** A line that is there but switched off is switched on, in whichever list; else a new line. */
function switchLoraOn(node, widgets, suggestion) {
  const { tag, strength } = suggestion;
  for (const widget of widgets) {
    const enabled = enableLoraTag(widget.value, tag);
    if (enabled === null) continue;
    writeLoraList(node, widget, enabled);
    suggestion.addedHow = "enabled";
    return;
  }
  writeLoraList(node, widgets[0], appendLoraTag(widgets[0].value, tag, strength));
  suggestion.addedHow = "appended";
}

function beginRename() {
  const chat = currentChat();
  if (!chat || view.renaming) return;
  let done = false;
  const finish = (commit) => {
    if (done || !view) return;
    done = true;
    view.renaming = null;
    input.replaceWith(view.title);
    const title = input.value.trim();
    if (commit && title && title !== chat.title) {
      renameChat(chat, title);
      save();
      renderRail();
    }
    renderTitle();
  };
  const input = el("input", {
    class: "wpw-title-input",
    value: chat.title ?? "",
    maxLength: 120,
    onBlur: () => finish(true),
    onKeydown: (event) => {
      if (event.key === "Enter") finish(true);
    },
  });
  view.renaming = { cancel: () => finish(false) };
  view.title.replaceWith(input);
  input.focus();
  input.select();
}

function closePopover() {
  if (!view?.popover) return;
  view.popover.anchor.classList.remove("is-active");
  view.popover.root.remove();
  view.popover = null;
}

/** `key` says whose it is: the control that opened it may be drawn anew meanwhile. */
function openPopover(key, anchor, root) {
  closePopover();
  view.popover = { key, anchor, root };
  view.modal.append(root);
}

/** A press on the control of the open pop-over closes it. True when it did. */
function closesPopover(key) {
  if (view.popover?.key !== key) return false;
  closePopover();
  return true;
}

/** What a menu's item does: the menu closes, then its work. */
function thenClose(work) {
  return () => {
    closePopover();
    work();
  };
}

function toggleGear() {
  if (closesPopover("gear")) return;
  openPopover("gear", view.gear, settingsPanel(reloadLists));
}

/** What went wrong with the lists is told in the note of the chat on screen. */
async function reloadLists(refreshModels) {
  const error = await loadLists(refreshModels);
  if (error && view?.chatId) setNote(view.chatId, error, true);
}

// --- The pop-up ---------------------------------------------------------------

function closeView() {
  if (!view) return;
  flushEdits();
  view.renaming?.cancel();
  for (const [type, listener] of windowListeners) window.removeEventListener(type, listener, true);
  view.graphWatch.disconnect();
  view.backdrop.remove();
  view = null;
  comparisons.clear();
}

function dismiss() {
  if (view.popover) closePopover();
  else if (view.info) closeInfo();
  else if (view.renaming) view.renaming.cancel();
  else if (view.recreating) endRecreate();
  else closeView();
}

function buildView(promptNode) {
  const rail = buildRail();
  const head = buildHead();
  const convo = el("div", { class: "wpw-convo" });
  const composer = buildComposer();
  const modal = el(
    "div",
    {
      class: "wpw-modal",
      role: "dialog",
      "aria-modal": "true",
      "aria-label": "Prompt Writer",
      tabIndex: -1,
    },
    rail.rail,
    el("div", { class: "wpw-main" }, head.head, convo, composer.composer)
  );
  const backdrop = el("div", { class: "wpw-backdrop" }, modal);
  // Bubbling out of the pop-up would reach ComfyUI's hotkeys and the canvas.
  for (const type of ["keydown", "keyup", "wheel", "copy", "cut"]) {
    backdrop.addEventListener(type, (event) => event.stopPropagation());
  }
  modal.addEventListener("pointerdown", (event) => {
    const pop = view?.popover;
    if (pop && !pop.root.contains(event.target) && !pop.anchor.contains(event.target)) {
      closePopover();
    }
  });
  closeOnShade(backdrop);
  takeDrops(backdrop, composer.composer);
  for (const [type, listener] of windowListeners) window.addEventListener(type, listener, true);

  view = {
    backdrop,
    modal,
    convo,
    ...rail,
    ...head,
    ...composer,
    promptNode,
    origin: originOf(promptNode),
    targetNode: promptNode,
    targets: [],
    chatId: null,
    editors: [],
    // The one open version: its id, null for the newest, NONE_OPEN once you closed it.
    open: null,
    changes: new Set(),
    // The thinking of a write in progress, "live:<chat id>", once you opened it.
    thinking: new Set(),
    // Versions whose LoRAs you opened.
    loras: new Set(),
    // Versions whose request you closed: it is open on every version until then.
    requestClosed: new Set(),
    // Recreate's field while it is open: { id of the version, the request as typed }.
    recreating: null,
    recreateInput: null,
    // The generation info, while it is open.
    info: null,
    // version id → the hand edit typing made of it, so a press on its card acts on that.
    successor: new Map(),
    graph: null,
    graphWatch: new ResizeObserver(scheduleGraph),
    popover: null,
    renaming: null,
    confirmDelete: null,
  };
  document.body.appendChild(backdrop);
  drawLoraScope(undefined);
  growInput();
  view.input.focus();
}

function buildRail() {
  const chats = el("div", { class: "wpw-chats" });
  const gear = iconButton(
    "pi-cog",
    toggleGear,
    "wpw-icon",
    "Settings: model, system prompt, server"
  );
  const rail = el(
    "div",
    { class: "wpw-rail" },
    el(
      "div",
      { class: "wpw-rail-head" },
      el("span", { class: "wpw-brand" }, icon("pi-sparkles"), "Prompt Writer"),
      gear
    ),
    labelledButton("pi-plus", "New chat", newChat, "wpw-btn wpw-new"),
    chats
  );
  return { rail, gear, chats };
}

function buildHead() {
  const title = button("New chat", beginRename, "wpw-title", "Click to rename");
  const target = el("select", {
    class: "wpw-target",
    title: "The Prompt + LoRAs this chat writes for",
    onChange: chooseTarget,
  });
  const head = el(
    "div",
    { class: "wpw-chat-head" },
    title,
    el("span", { class: "wpw-spacer" }),
    el("label", { class: "wpw-for" }, "For", target),
    iconButton("pi-times", closeView, "wpw-icon", "Close (Esc)")
  );
  return { head, title, target };
}

/** The settings of the next request on top, then its images and text, and send in the corner. */
function buildComposer() {
  const attached = el("div", { class: "wpw-attached" });
  const toolsLeft = el("div", { class: "wpw-tools-left" });
  const note = el("div", { class: "wpw-note" });
  const input = el("textarea", {
    class: "wpw-input",
    rows: INPUT_MIN_LINES,
    placeholder: PLACEHOLDER_WRITE,
    // Typed while the chats could not be read.
    value: drafts.get(null)?.text ?? "",
    onInput: () => {
      draftOf(view.chatId).text = input.value;
      growInput();
    },
    onKeydown: onCtrlEnter(() => {
      const chat = currentChat();
      if (chat) startWrite(chat);
    }),
  });
  const sendIcon = icon("pi-arrow-up");
  const send = el(
    "button",
    {
      type: "button",
      class: "wpw-btn wpw-primary wpw-send",
      title: "Write (Ctrl+Enter)",
      "aria-label": "Write (Ctrl+Enter)",
      onClick: sendOrStop,
    },
    sendIcon
  );
  const composer = el(
    "div",
    { class: "wpw-composer" },
    el(
      "div",
      { class: "wpw-box" },
      el("div", { class: "wpw-tools" }, toolsLeft),
      attached,
      input,
      send
    ),
    note
  );
  const tools = buildTools();
  return { composer, attached, toolsLeft, note, input, send, sendIcon, ...tools };
}

/** What renderChips puts above the input. */
function buildTools() {
  const attach = iconButton("pi-image", pickImages, "wpw-tool", ATTACH_TITLE);
  const start = el("select", {
    class: "wpw-start",
    title: "What the next Write does: edit a version or the current prompt, or write a new prompt",
    onChange: chooseStart,
  });
  const startIcon = icon("pi-pencil");
  const startChip = el("label", { class: "wpw-chip is-base wpw-start-chip" }, startIcon, start);
  const loraScopeButtons = new Map(
    LORA_SCOPES.map((scope) => [scope, button("", () => chooseLoraScope(scope), "wpw-seg-btn")])
  );
  const scopes = el(
    "span",
    { class: "wpw-seg" },
    el("span", { class: "wpw-seg-label", text: "LoRAs" }),
    ...loraScopeButtons.values()
  );
  return { attach, start, startIcon, startChip, loraScopeButtons, loraScope: scopes };
}

function sendOrStop() {
  const chat = currentChat();
  if (!chat) return;
  const job = jobs.get(chat.id);
  if (job) job.controller.abort();
  else startWrite(chat);
}

/**
 * A click on the shade closes the pop-up. Only a press that starts and ends
 * there counts: one that starts inside, selecting text say, may end out here.
 */
function closeOnShade(backdrop) {
  let pressedShade = false;
  backdrop.addEventListener("pointerdown", (event) => {
    pressedShade = event.target === backdrop;
  });
  backdrop.addEventListener("pointerup", (event) => {
    pressedShade &&= event.target === backdrop;
  });
  backdrop.addEventListener("click", (event) => {
    if (pressedShade && event.target === backdrop) closeView();
  });
}

/** ComfyUI loads a dropped file as a workflow. Text dragged between fields is left alone. */
function takeDrops(backdrop, composer) {
  const dragOver = (event) => {
    event.stopPropagation();
    if (!hasFiles(event)) return;
    event.preventDefault();
    composer.classList.add("is-drag");
  };
  backdrop.addEventListener("dragenter", dragOver);
  backdrop.addEventListener("dragover", dragOver);
  backdrop.addEventListener("dragleave", (event) => {
    event.stopPropagation();
    if (!backdrop.contains(event.relatedTarget)) composer.classList.remove("is-drag");
  });
  backdrop.addEventListener("drop", (event) => {
    event.stopPropagation();
    composer.classList.remove("is-drag");
    if (!hasFiles(event)) return;
    event.preventDefault();
    if (view?.chatId) addImages(view.chatId, event.dataTransfer.files);
  });
}

function onWindowKey(event) {
  if (event.key === "Escape") {
    event.preventDefault();
    event.stopPropagation();
    if (event.type === "keydown") dismiss();
    return;
  }
  if (!view.backdrop.contains(event.target)) event.stopPropagation();
}

function onWindowPaste(event) {
  // Stopped, not prevented: pasted text still lands in the focused field.
  event.stopPropagation();
  const files = imagesIn(event.clipboardData?.files);
  if (!files.length || !view.chatId) return;
  event.preventDefault();
  addImages(view.chatId, files);
}

// While the pop-up is open. On the window, so these work with the focus anywhere: outside
// the pop-up nothing in it would see them, and ComfyUI would act on them instead.
const windowListeners = [
  ["keydown", onWindowKey],
  ["keyup", onWindowKey],
  ["paste", onWindowPaste],
];

/** The chat to show: one this node is waiting on, else its most recent, else null for a new one. */
function initialChat(promptNode) {
  const finished = [...unseen].find(([, origin]) => origin === view.origin)?.[0];
  const writing = [...jobs.values()].find((job) => job.origin === view.origin)?.chatId;
  return finished ?? writing ?? latestChatFor(store, labelOfNode(promptNode))?.id ?? null;
}

function showChatOf(promptNode) {
  const id = initialChat(promptNode);
  if (id) selectChat(id);
  else newChat();
}

function showLoadFailure(promptNode, error) {
  view.convo.replaceChildren(
    el("div", {
      class: "wpw-hint is-error",
      text: `Could not read the saved chats (${CHATS_FILE} in the ComfyUI user folder): ${error?.message ?? error}`,
    }),
    el(
      "div",
      { class: "wpw-actions" },
      button("Try again", () => {
        closeView();
        openPromptWriter(promptNode);
      })
    )
  );
}

export async function openPromptWriter(promptNode) {
  ensureStyle();
  if (view) {
    view.promptNode = promptNode;
    view.origin = originOf(promptNode);
    if (store) showChatOf(promptNode);
    return;
  }
  buildView(promptNode);
  // Read once per page; on every later opening, what other tabs saved since is taken in.
  const loaded = Boolean(store);
  try {
    await ensureStore();
  } catch (error) {
    console.error("[WarpPipe] reading chats", error);
    if (view) showLoadFailure(promptNode, error);
    return;
  }
  if (!view) return;
  showChatOf(view.promptNode);
  if (loaded) pullStore();
  growInput();
  reloadLists(false);
  // The versions from before titles get theirs, once.
  nameUntitled();
}

app.registerExtension({
  name: "warpstudio.promptWriter",
  setup() {
    onTabShown(syncButtons);
  },
  settings: [
    {
      id: SETTING_DIR,
      name: "System prompt folder",
      type: pathField,
      defaultValue: "",
      category: ["Warp Studio", "Prompt Writer", "System prompt folder"],
      tooltip:
        "Folder of system prompts for 🌀 Prompt Writer. Only .txt files directly in this folder are listed. Choose it on the PC running ComfyUI.",
      // Read only once it was chosen on the PC running ComfyUI: any device can change the setting.
      onChange: (value, previous) => {
        const folder = folderChoice(value, previous);
        if (folder === null) return;
        postJson("/warp-studio/llm/prompt_folder", { folder }).catch(() => {});
      },
    },
    ...HIDDEN_SETTINGS,
  ],
});
