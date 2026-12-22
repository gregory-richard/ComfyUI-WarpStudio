// The prompt box, made legible.
//
// The text is the only state. A highlight layer sits behind a transparent
// textarea so tags, notes and trigger words are coloured while you still type
// into a real textarea (selection, undo, IME all intact). That is the plain box,
// and what a box falls back to; normally a code editor is laid over the textarea
// instead, so that sections can fold while typing - see prompt_editor.js.
//
// The prose has a box and the LoRAs have one of their own, a tag to a line,
// where every verb - weight, off, reorder, remove - is an ordinary text edit on
// that line. A second list, switched on, gives model_2 a stack of its own: a
// two-pass sampler runs each pass on its own files at its own weights, and one
// prompt above both says what the picture is. Tags typed into the prose still
// work, because that is how an A1111 prompt arrives.
//
// One strip under the prompt shows whichever tag the caret is in, in whichever
// box - or, with the caret in a trigger word, the LoRA that word belongs to;
// nothing else is stored beside the text.
//
// This file puts the pieces together on each node. How a box is coloured is in
// prompt_layer.js, its keys in prompt_edit.js and prompt_completion.js, the
// strip in prompt_strip.js, and how tall everything is in prompt_box_size.js.

import { app } from "../../scripts/app.js";
import { diffText } from "./editor_core.js";
import { everything, forget } from "./library.js";
import { describeBase, fitsBase, followBase, forgetBases } from "./model_base.js";
import {
  asOneChange,
  attachGrip,
  boxProp,
  growForList,
  setBoxProp,
  sizeBoxes,
  sizeLoadedBoxes,
} from "./prompt_box_size.js";
import { triggerAt } from "./prompt_colours.js";
import { inlineCompletion } from "./prompt_completion.js";
import { el } from "./prompt_dom.js";
import { edit, editVerbs, tagAt, wordsInsertion } from "./prompt_edit.js";
import { CODE_EDITOR_SETTING, loadCodeEditor } from "./prompt_editor.js";
import { light } from "./prompt_layer.js";
import { addEmbedding, cycleLora, inComment, parseLoraTags, takeTags } from "./prompt_marks.js";
import { makeStrip, openDetails } from "./prompt_strip.js";
import {
  BOX_WIDGETS,
  LIST_WIDGET,
  PROMPT_CHANGED,
  TEXT_WIDGET,
  floatFrame,
  noteUsed,
  textareaOf,
} from "./prompt_target.js";
import { STYLE } from "./prompt_ui_styles.js";
import { writeBarFor } from "./prompt_writer.js";
import { findLora, loraIndex } from "./prompt_writer_core.js";
import { keepWidgetValuesByName, labelWidgets } from "./widget_values.js";

// Settled before ComfyUI goes on to make any node, so a box knows at once which
// of the two it is going to be.
await loadCodeEditor();

const NODE_ID = "Warp Lora Prompt";
const LIST_2_WIDGET = "loras_2";
const LIST_2_SWITCH = "loras_2_on";

const FRIENDLY_LABELS = {
  text: "Prompt",
  loras: "LoRAs",
  loras_2_on: "Model 2",
  loras_2: "LoRAs · model 2",
  apply_to_clip: "Apply to",
};

// The prompt, then the LoRAs it uses, then the second pass, then how to add
// more and what to apply it to.
const ORDER = [
  TEXT_WIDGET,
  LIST_WIDGET,
  LIST_2_SWITCH,
  LIST_2_WIDGET,
  "Browse LoRAs",
  "apply_to_clip",
];

// The sections folded in each box, by widget name, as keys from parseSections.
const FOLDED_PROP = "warppipeFolded";

// The strip is placed by hand rather than added as a widget. A widget of its
// own takes a slot in widgets_values, and those are restored by position: a
// workflow saved before it existed then loads every later value one place out,
// which put the LoRA list into apply_to_clip and lost it. Nothing about the
// saved node changes this way.
const STRIP_H = 24;

const NOTICE_MS = 3000;

// The nodes currently on the canvas. ComfyUI's refresh hook has no node to work
// from, and walking the root graph would miss anything inside a subgraph, so
// each node adds itself here while it lives.
const live = new Set();

// --- library ---------------------------------------------------------------

// Shared with the browser, so the index is fetched once rather than per view.
// A failure here leaves tags uncoloured, which is what should happen: the
// prompt is still perfectly editable without knowing what is on disk.
const library = () => everything().catch(() => []);

// The names of a library, indexed once for all nodes: with thousands of files
// that takes milliseconds, and every node asks again at each refresh.
const indexes = new WeakMap();
const indexOf = (entries) => {
  if (!indexes.has(entries)) indexes.set(entries, loraIndex(entries));
  return indexes.get(entries);
};

const titleOf = (entry) => entry.title || entry.name;

// --- what this keeps about a node --------------------------------------------

const widgetNamed = (node, name) => (node.widgets || []).find((w) => w.name === name) ?? null;

/** Everything about one node, handed to each function below.
 *
 * A list is the same thing as the prompt as far as everything here is
 * concerned - a textarea with a layer behind it and the same verbs on it -
 * so each box is wired the same way and told apart only by what it holds. A box
 * is { name, widget, el, lit, grip }, with `el` and `lit` null until its
 * textarea is found: `el` is what it is typed in, `lit` the controls of
 * whatever colours it.
 */
function makeUi(node) {
  const makeBox = (name) => ({
    name,
    widget: widgetNamed(node, name),
    el: null,
    lit: null,
    grip: null,
  });
  // loras_2 is absent when the frontend is newer than the server.
  const boxes = BOX_WIDGETS.map(makeBox).filter((box) => box.widget);
  const named = (name) => boxes.find((box) => box.name === name) ?? null;
  const switchWidget = widgetNamed(node, LIST_2_SWITCH);
  const list2 = named(LIST_2_WIDGET);
  const ui = {
    node,
    boxes,
    prompt: named(TEXT_WIDGET),
    list: named(LIST_WIDGET),
    list2,
    lists: boxes.filter((box) => box.name !== TEXT_WIDGET),
    switchWidget,
    /** Is the second list in use? */
    get twoLists() {
      return !!switchWidget?.value;
    },
    /** Is this box switched off whole? */
    isOff: (box) => box === list2 && !ui.twoLists,

    strip: makeStrip(),
    model: null, // the connected one's base, as followBase() keeps it
    known: new Map(), // the library, by name
    triggers: [], // the trigger words in use; see describeWord
    linked: "", // the files picked out now
    noticeUntil: 0, // when the strip may go back to describing the caret

    // The list a Gallery click lands in. A click from the sidebar has no
    // focused box, so this never asks about focus: only about which list the
    // reader last had the caret in, and whether the second one is switched on.
    lastList: LIST_WIDGET,
    // Where the reader last had the caret in the prompt, null until they put one there.
    promptCaret: null,

    // Everything started for the node has to be stoppable; see teardown.
    stops: [],
  };
  return ui;
}

const lookup = (ui, name) => findLora(ui.known, name);

/** The textarea a box is laid on, whatever it is typed in. */
const textareaUnder = (box) => box.el?.textarea ?? box.el;

const holdsFocus = (el) => (el.hasFocus ? el.hasFocus() : document.activeElement === el);

/** The box the reader is typing in, if it is one of ours. */
const focusedBox = (ui) => ui.boxes.find((box) => box.el && holdsFocus(box.el)) ?? null;

/** What a box holds, shown or not. A hidden box may have no textarea of
 *  its own to ask, and the widget is what serialises either way. */
const textOf = (box) => (box.el?.isConnected ? box.el.value : box.widget.value) || "";

// --- what the tags and words are -----------------------------------------------

/** Why a tag in this box loads nothing, or null when it loads. */
function whyOff(ui, box, text, tag) {
  if (ui.isOff(box)) return "the model 2 list is switched off";
  if (inComment(text, tag.start)) return "switched off with //";
  if (tag.weight === 0) return "its weight is 0";
  return null;
}

/** What is wrong with a tag, if anything, and which file it is.
 *
 * Two complaints, and they are not the same. A name nothing matches will
 * not load at all, and is red. A name that matches a file made for another
 * base model loads perfectly well and usually does nothing useful, so it is
 * a warning in orange rather than an error - the reader may know something
 * the sidecar does not.
 */
function tagStatus(entry, base) {
  if (!entry) return { cls: "wpe-tag-unknown", title: "No file matches this name" };
  if (fitsBase(entry, base) !== false) return { link: entry.id };
  const made = entry.base_label || entry.base_model;
  return {
    cls: "wpe-tag-other",
    title: `Made for ${made}, but ${describeBase(base)} is connected`,
    link: entry.id,
  };
}

/** One LoRA of a trigger word, by name, from the tags that name it: where it
 *  loads, when there are two places it could; why it does not, when it loads
 *  nowhere. */
function describeUses(uses, twoLists) {
  const loaded = uses.filter((use) => !use.off);
  const said = (loaded.length ? loaded : uses)
    .map((use) => [twoLists && `model ${use.pass}`, use.off].filter(Boolean).join(": "))
    .filter(Boolean);
  const name = titleOf(uses[0].entry);
  return said.length ? `${name} (${[...new Set(said)].join("; ")})` : name;
}

/** A trigger word as the boxes colour it and the strip describes it. */
function describeWord({ word, uses }, twoLists) {
  // Loaded first, so the strip and the title lead with the LoRA that is
  // actually answering the word.
  uses.sort((a, b) => !!a.off - !!b.off);
  // One name per file, though a file can be in both lists - the same
  // LoRA at 1.00 on the base pass and 0.40 on the turbo one.
  const byFile = new Map();
  for (const use of uses) byFile.set(use.entry.id, [...(byFile.get(use.entry.id) ?? []), use]);
  const whose = [...byFile.values()].map((mine) => describeUses(mine, twoLists)).join(", ");
  return {
    word,
    uses,
    cls: uses[0].off ? "wpe-trigger-off" : "wpe-trigger",
    title: `Trigger word of ${whose}`,
    link: [...byFile.keys()],
  };
}

/** Every tag in a box, with the file it names, the pass it is for and why it loads nothing. */
function usesIn(ui, box) {
  const text = textOf(box);
  return parseLoraTags(text).map((tag) => ({
    tag,
    entry: lookup(ui, tag.name),
    pass: box === ui.list2 ? 2 : 1,
    off: whyOff(ui, box, text, tag),
  }));
}

/** The trigger words in use, each knowing whose it is.
 *
 * A word is a trigger word because a LoRA declares it, and the LoRA is in
 * a list while the word is in the prose - so the words are collected from
 * every box and then given to every box. Each keeps the tags that declare
 * it, so the reader can be told whose it is, and whether any of them is
 * actually loaded: a word is coloured as live while one of its LoRAs is.
 */
function collectTriggers(ui) {
  const found = new Map();
  for (const use of ui.boxes.flatMap((box) => usesIn(ui, box))) {
    for (const word of use.entry?.triggers ?? []) {
      const key = word.toLowerCase();
      if (!found.has(key)) found.set(key, { word, uses: [] });
      found.get(key).uses.push(use);
    }
  }
  return [...found.values()].map((item) => describeWord(item, ui.twoLists));
}

/** Colour every box by what is known now, and say it in the strip.
 *
 * A new function each time: the code editor judges its tags again only when
 * it is handed something new, and the base behind tagStatus may have changed.
 */
function colourTags(ui) {
  const status = (name) => tagStatus(lookup(ui, name), ui.model.base);
  for (const box of ui.boxes) box.lit?.setVocabulary(status, ui.triggers);
  updateStrip(ui);
}

async function refreshVocabulary(ui) {
  ui.known = indexOf(await library());
  ui.triggers = collectTriggers(ui);
  colourTags(ui);
  await ui.model.follow();
}

// --- the strip -------------------------------------------------------------------

/** Put the strip along the bottom of the field the prompt already sits in.
 *
 * The room it needs is a constant. Sizing a panel from the height of the
 * box it lives in - which is what the old list did - feeds back, because
 * the box is sized by its contents: the two then chase each other a pixel
 * at a time, which showed as the prompt jumping and the caret blinking.
 */
function attachStrip({ node, prompt, strip }) {
  const holder = prompt.el?.parentElement;
  if (!holder) return;
  if (strip.el.parentElement !== holder) holder.appendChild(strip.el);
  // The AI Prompt Writer button floats just above the field, in the empty
  // middle of the last row of slots, so it never sits over the text and
  // takes no room from it.
  const bar = writeBarFor(node);
  if (!bar.isConnected || !bar.parentElement.contains(holder)) {
    const frame = floatFrame(holder);
    bar.classList.toggle("is-around", frame !== holder);
    frame.appendChild(bar);
  }
  const want = `${STRIP_H}px`;
  if (prompt.el.style.paddingBottom !== want) {
    prompt.el.style.paddingBottom = want;
    // The layer copies the textarea's padding, so the text stays aligned.
    prompt.lit?.measure();
    prompt.lit?.paint();
  }
}

/** Say something in the strip. A message worth reading outlives the keyup that
 *  follows the key that caused it - without this the strip would go back to
 *  describing the caret before the answer could be read. Without a text, what
 *  was said is over. */
function say(ui, text) {
  ui.noticeUntil = text ? Date.now() + NOTICE_MS : 0;
  if (text) ui.strip.idle(text);
  else updateStrip(ui);
}

/** Pick out some LoRAs' tags and words in every box, or none for []. */
function linkTo(ui, ids) {
  const key = [...ids].sort().join("\n");
  if (key === ui.linked) return;
  ui.linked = key;
  const linked = new Set(ids);
  for (const box of ui.boxes) box.lit?.setLinked(linked);
}

/** Describe what the caret is on.
 *
 * With the caret gone there is nothing to describe: leaving the last tag up
 * made it look like the state of the node rather than the state of the cursor.
 *
 * Asked of the document rather than tracked from focus and blur. A flag
 * is only ever as right as the last event that reached it, and this is
 * repainted from a timer and from every edit as well.
 */
function updateStrip(ui) {
  if (!ui.prompt.el) return;
  const box = focusedBox(ui);
  const text = box?.el.value || "";
  const caret = box?.el.selectionStart ?? 0;
  const tag = tagAt(text, caret);
  // In a trigger word rather than a tag, the question is whose it is.
  const word = tag ? null : triggerAt(text, caret, ui.triggers);

  // The tag and its words light up together wherever they are, so either
  // one shows where the other went - a word in the prose, its LoRA two
  // boxes down. Done before the notice below, which only holds the strip.
  const entry = tag && lookup(ui, tag.name);
  linkTo(ui, entry ? [entry.id] : (word?.link ?? []));

  if (Date.now() < ui.noticeUntil) return;
  if (word) showWord(ui, word);
  else if (tag) showUse(ui, { tag, entry, off: whyOff(ui, box, text, tag) });
  else showIdle(ui);
}

/** Show one LoRA in the strip, `about` being what the strip is told of it. */
function showUse(ui, { entry, ...about }) {
  const insert = (word) => insertWords(ui, word);
  ui.strip.show({
    ...about,
    entry,
    fits: fitsBase(entry, ui.model.base),
    insertWords: insert,
    // What counts as already written is what the model will be sent, which
    // is the prose - a name inside a tag is not the word.
    openFull: () => openDetails(entry, ui.prompt.el?.value || "", insert),
  });
}

/** The LoRA behind a trigger word. */
function showWord(ui, { word, uses }) {
  const [{ tag, entry, off, pass }] = uses;
  const others = uses.filter((use) => use.entry.id !== entry.id).map((use) => titleOf(use.entry));
  showUse(ui, {
    tag,
    entry,
    off,
    word,
    pass: ui.twoLists ? pass : null,
    others: [...new Set(others)],
  });
}

/** Nothing at the caret: what the node holds, or what can be done with it. */
function showIdle(ui) {
  const { prompt, list, strip } = ui;
  // Tags in the prose of a prompt written before the list existed, with
  // the list still empty: the one moment there is something to offer.
  const stray = parseLoraTags(prompt.el.value || "").length;
  if (stray && list?.el && !parseLoraTags(list.el.value || "").length) {
    strip.offerMove(stray, () => moveIntoList(ui));
    return;
  }
  const total = countTags(ui);
  // Naming the base model here is the only place the reader can find out
  // that "/" is not offering them the whole library.
  const base = ui.model.base ? ` · ${ui.model.base.name}` : "";
  strip.idle(
    total
      ? `${total} LoRA${total === 1 ? "" : "s"} · / to add${base} · caret in a tag to see it`
      : `Press / to add a LoRA or embedding${base}`
  );
}

/** The LoRAs that will load: every tag in every box on screen, notes aside. */
function countTags(ui) {
  const loaded = ui.boxes
    .filter((box) => box.el && !box.widget._wpeHidden)
    .flatMap((box) => {
      const text = box.el.value || "";
      return parseLoraTags(text).filter((tag) => !inComment(text, tag.start));
    });
  return loaded.length;
}

// --- edits -------------------------------------------------------------------------

/** A box was changed: repaint, resize and look again at what the text means. */
function commit(ui) {
  for (const box of ui.boxes) box.lit?.paint();
  // A list is as tall as what it holds, so a line added or taken away
  // changes its height - which is a thing to settle before the repaint.
  sizeBoxes(ui);
  const done = refreshVocabulary(ui);
  ui.node.setDirtyCanvas?.(true, true);
  window.dispatchEvent(new CustomEvent(PROMPT_CHANGED, { detail: { node: ui.node } }));
  return done;
}

/** Where trigger words go: they are prose, so into the prompt however the offer
 *  was made, and wherever in it the reader last had the caret - the end of the
 *  text until they have put one there at all. */
function wordsTarget({ prompt, promptCaret }) {
  const { el, lit } = prompt;
  if (!el) return null;
  const { length } = el.value || "";
  const at = holdsFocus(el) ? el.selectionStart : Math.min(promptCaret ?? length, length);
  return { textarea: el, lit, at };
}

function insertWords(ui, words) {
  const to = wordsTarget(ui);
  if (!to) return;
  const plan = wordsInsertion(to.textarea.value || "", to.at, words);
  edit(to.textarea, plan.from, plan.to, plan.text);
  // So a second word from the strip follows the first rather than landing
  // back where the caret was two clicks ago.
  ui.promptCaret = to.textarea.selectionStart;
  commit(ui);
}

/** Take the tags out of the prose and put them in the list.
 *
 * Offered rather than done: a tag in the prose loads perfectly well, and
 * rewriting someone's prompt because a newer version prefers a box would
 * be a poor way to repay them for updating. What is left behind is tidied
 * the way the backend tidies it - a line that held only a tag goes, rather
 * than becoming a blank line that was never there.
 */
function moveIntoList(ui) {
  const el = ui.prompt.el;
  const into = ui.list.el;
  if (!el || !into) return;
  const value = el.value || "";
  const { text, tags } = takeTags(value);
  if (!tags.length) return;

  const here = into.value || "";
  const moved = tags.join("\n");
  edit(into, here.length, here.length, here && !here.endsWith("\n") ? `\n${moved}` : moved);
  edit(el, 0, value.length, text);
  // The list is short and the prompt is long, so on a large node the whole
  // change can happen off the part of it you are looking at. It says so.
  // Not "Ctrl+Z puts it back": that is two edits in two boxes, and the
  // browser's undo knows each of them only in the box it happened in.
  say(ui, `${tags.length} tags moved into the list`);
  commit(ui);
}

// --- wiring a box ------------------------------------------------------------------

/** What the code editor asks and tells about a box's folded sections. */
const foldingOf = (node, box) => ({
  keys: () => {
    const keys = boxProp(node, FOLDED_PROP, box);
    return Array.isArray(keys) ? keys : [];
  },
  /** A fold is a change of its own, one step of undo; `undoable` is false
   *  when it only follows an edit of the text. */
  save: (keys, undoable) => {
    const store = () => setBoxProp(node, FOLDED_PROP, box, keys.length ? keys : null);
    if (undoable) asOneChange(store);
    else store();
  },
});

/** Turn the textarea of a box into a prompt box. */
function wire(ui, box, textarea) {
  box.lit = light(textarea, foldingOf(ui.node, box));
  // With the code editor on, everything from here on talks to it, through
  // the textarea-shaped front it presents.
  const el = (box.el = box.lit?.input ?? textarea);
  const signal = box.lit?.signal;
  const changed = () => commit(ui);
  el.addEventListener("input", changed, { signal });
  followCaret(ui, box, signal);
  editVerbs(el, changed, signal);
  inlineCompletion({
    textarea: el,
    lit: box.lit,
    signal,
    library,
    baseOf: ui.model.follow,
    lookup: (name) => lookup(ui, name),
    wordsTarget: () => wordsTarget(ui),
    say: (text) => say(ui, text),
    commit: changed,
  });
  if (box === ui.prompt) attachStrip(ui);
  attachGrip(ui, box);
  // A new layer knows nothing of what is picked out, so the next pass is
  // made to hand it over rather than finding nothing has changed.
  ui.linked = null;
  commit(ui);
}

/** The strip follows the caret, which moves for reasons other than typing. */
function followCaret(ui, box, signal) {
  const { el } = box;
  const moved = () => {
    if (box === ui.prompt) ui.promptCaret = el.selectionStart;
    updateStrip(ui);
  };
  for (const event of ["keyup", "click", "select", "focus"]) {
    el.addEventListener(event, moved, { signal });
  }
  const onFocus = () => {
    noteUsed(ui.node);
    if (box !== ui.prompt) ui.lastList = box.name;
  };
  el.addEventListener("focus", onFocus, { signal });
  const onBlur = (e) => {
    // Focus moving into the strip is still work on this tag - its trigger
    // words and its preview are buttons in there, and clearing on the way
    // to one would take it away as it was being clicked. The repaint is
    // deferred so the document has settled on where focus went.
    if (!ui.strip.el.contains(e.relatedTarget)) setTimeout(() => updateStrip(ui), 0);
  };
  el.addEventListener("blur", onBlur, { signal });
}

function unwire(box) {
  box.lit?.detach();
  box.lit = null;
  box.el = null;
}

function reorderWidgets(node) {
  const widgets = node.widgets || [];
  const rank = (w) => (ORDER.includes(w.name) ? ORDER.indexOf(w.name) : ORDER.length);
  const sorted = [...widgets].sort((a, b) => rank(a) - rank(b));
  if (sorted.some((w, i) => w !== widgets[i])) node.widgets = sorted;
}

/** Find the textarea of a box and wire it, if it is not the one wired already. */
function ensureBox(ui, box) {
  const textarea = textareaOf(app, ui.node, widgetNamed(ui.node, box.name));
  if (!textarea) {
    // An editor's textarea can go without another taking its place,
    // and the editor is not to be left running over nothing.
    if (box.lit?.input && !box.lit.input.isConnected) unwire(box);
  } else if (textarea !== textareaUnder(box) || box.lit?.detached) {
    // Nodes 2.0 can replace a textarea at any time; the layer belongs
    // to the one it was made for.
    box.lit?.detach();
    wire(ui, box, textarea);
  } else {
    box.lit?.measure();
  }
}

/** Look around: every box wired, everything in its place. Says whether the prompt is there. */
function ensure(ui) {
  reorderWidgets(ui.node);
  for (const box of ui.boxes) ensureBox(ui, box);
  attachStrip(ui);
  for (const box of ui.boxes) attachGrip(ui, box);
  sizeBoxes(ui);
  return !!ui.prompt.el;
}

/** The setting changed: every box is built again as whichever it now is. */
function rewire(ui) {
  for (const box of ui.boxes) {
    if (!box.el) continue;
    const textarea = textareaUnder(box);
    box.lit?.detach();
    wire(ui, box, textarea);
  }
}

// --- the life of a node ---------------------------------------------------------------

/** Was this batch of mutations entirely our own doing? */
function isOurs(ui, records) {
  const owns = (target) =>
    ui.strip.el.contains(target) ||
    ui.boxes.some(
      (box) =>
        target === textareaUnder(box) || target === box.grip || box.lit?.layer.contains(target)
    );
  return records.every((record) => owns(record.target));
}

function every(ui, ms, work) {
  const id = setInterval(work, ms);
  ui.stops.push(() => clearInterval(id));
  return id;
}

/** Keep the boxes wired for as long as the node lives. */
function watch(ui) {
  const { node } = ui;
  const observer = new MutationObserver((records) => {
    if (!isOurs(ui, records)) look();
  });
  const look = () => {
    try {
      return ensure(ui);
    } finally {
      // ensure() writes into the very subtree the observer watches: heard of,
      // each pass would start the next.
      observer.takeRecords();
    }
  };

  let tries = 0;
  const timer = every(ui, 100, () => {
    if (look() || ++tries > 150) clearInterval(timer);
  });

  // Another model in the loader upstream changes what fits, and this node is
  // not told. Looking is a short walk up the graph; the server is asked only
  // when the file is another one.
  every(ui, 1000, () => ui.model.follow());

  const root = document.querySelector(`[data-node-id="${node.id}"]`);
  if (root) {
    observer.observe(root, { childList: true, subtree: true });
    ui.stops.push(() => observer.disconnect());
  } else {
    // No subtree to watch under the canvas renderer: one cheap look every
    // half second is enough to notice the overlay being replaced.
    every(ui, 500, () => {
      if (node.graph) look();
      else teardown(ui);
    });
  }
}

/** Stop everything started for a node.
 *
 * light() runs a 100ms timer for as long as it is attached, and without this
 * the timer outlived the node: deleting it, or loading another workflow, left
 * one reflowing a layer that was no longer on the page - ten times a second,
 * for the rest of the session, holding the textarea and all of `ui` alive.
 */
function teardown(ui) {
  live.delete(ui.node);
  for (const stop of ui.stops.splice(0)) stop();
  for (const box of ui.boxes) {
    unwire(box);
    box.grip?.remove();
    box.grip = null;
  }
  ui.strip.el.remove();
}

/** Run work around a node's own callback of this name, which answers as it did. */
function wrap(target, name, { before, after }) {
  const prior = target[name];
  target[name] = function (...args) {
    before?.();
    const result = prior?.apply(this, args);
    after?.();
    return result;
  };
}

/** Size the boxes of a new node, made from scratch or on its way in from a workflow. */
function sizeNew(ui) {
  const { node } = ui;
  let loaded = false;
  wrap(node, "onConfigure", {
    after: () => {
      loaded = true;
      sizeLoadedBoxes(ui);
      // What is folded came with the properties just restored.
      for (const box of ui.boxes) box.lit?.paint();
    },
  });

  // Before the first look around, so neither list is drawn at the full size
  // a multiline widget starts at and then snapped down to a few lines.
  sizeBoxes(ui);

  // A node loaded from a workflow is left at the height it was saved with,
  // which is settled by the time this runs.
  setTimeout(() => {
    if (!loaded && node.graph) growForList(ui);
  }, 0);
}

/** What the Gallery reads and does.
 *
 * Each click reads the text as it is now, so a list edited by hand stays in
 * step, and lands as one undoable edit of only the range that changed. A box
 * whose element is not built yet (the node is off screen, or still opening)
 * holds its text in its widget; that is read and written instead.
 */
function hookGallery(ui) {
  const { node, prompt } = ui;
  const targetList = () =>
    ui.list2 && ui.twoLists && ui.lastList === LIST_2_WIDGET ? ui.list2 : ui.list;
  const read = (box) => (box?.el ?? box?.widget)?.value ?? "";
  const write = (box, next) => {
    if (!box.el) {
      box.widget.value = next;
      return;
    }
    const change = diffText(box.el.value || "", next);
    if (!change) return;
    edit(box.el, change.from, change.to, change.insert);
    commit(ui);
  };

  node._warppipeListText = () => read(targetList());
  node._warppipePromptText = () => read(prompt);
  node._warppipeCycleLora = (stem) => {
    const box = targetList();
    if (!box) return null;
    const { text, state } = cycleLora(read(box), stem);
    write(box, text);
    return state;
  };
  node._warppipeAddEmbedding = (stem) => {
    const before = read(prompt);
    const next = addEmbedding(before, stem);
    if (next === before) return false;
    write(prompt, next);
    return true;
  };
}

function nodeCreated(node) {
  if (node.comfyClass !== NODE_ID) return;
  labelWidgets(node, FRIENDLY_LABELS);
  if (!widgetNamed(node, TEXT_WIDGET)) return;
  live.add(node);

  const ui = makeUi(node);
  // The model is asked for again whenever the wired-in one changes, and not
  // otherwise: the answer is a file read on the server and the checkpoint
  // rarely moves. The tags were painted before the answer, so they are painted
  // again with it.
  ui.model = followBase(node, () => colourTags(ui));

  // Widget values are stored by position, and this node reorders its widgets
  // so Browse sits under the prompt - which put every value after the prompt
  // one place out on each save and reload.
  keepWidgetValuesByName(node);

  // The switch answers at once rather than on the next look around - the
  // box, and the colour of every word whose LoRA it just switched on or off.
  if (ui.switchWidget) wrap(ui.switchWidget, "callback", { after: () => commit(ui) });

  sizeNew(ui);
  watch(ui);

  // Removal is the one moment a node is told it is going away. Both renderers
  // call this, and it fires for a graph being cleared as well as for a delete.
  wrap(node, "onRemoved", { before: () => teardown(ui) });
  // Picking the node counts as using it, for the gallery's target.
  wrap(node, "onSelected", { before: () => noteUsed(node) });

  hookGallery(ui);
  node._warppipeRewire = () => rewire(ui);
  // Re-read everything this node has memoised, then repaint. Called by the
  // refresh hook below, where the library on the server has just changed.
  node._warppipeRefresh = () => {
    ui.model.forget();
    return commit(ui);
  };
}

app.registerExtension({
  name: "warpstudio.promptUI",
  settings: [
    {
      id: CODE_EDITOR_SETTING,
      name: "Code editor in the prompt boxes",
      type: "boolean",
      defaultValue: true,
      category: ["Warp Studio", "Prompt boxes", "Code editor"],
      tooltip:
        "Sections starting //// fold while you type. Off, the boxes are plain text boxes without folding.",
      // Also called once with the stored value, when there is nothing to change.
      onChange: (_value, previous) => {
        if (previous === undefined) return;
        for (const node of live) node._warppipeRewire();
      },
    },
  ],
  setup() {
    document.head.appendChild(el("style", { text: STYLE }));
  },
  // ComfyUI calls this when node definitions are reloaded - the r key, or the
  // menu. Every other node's model lists update at that moment; ours did not,
  // because the library is cached in the browser and went on describing the
  // folder as it was when the tab was opened. A LoRA added since then read as
  // red, and completion never offered it.
  //
  // The Gallery in the panel lists the same cache, so it is told as well. It
  // asks again at once, and the nodes below share that one fetch.
  async refreshComboInNodes() {
    forget();
    forgetBases();
    window.dispatchEvent(new CustomEvent("warpstudio:library-changed"));
    await Promise.all([...live].map((node) => node._warppipeRefresh()));
  },
  nodeCreated,
});
