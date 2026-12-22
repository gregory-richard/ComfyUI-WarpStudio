// How tall the boxes of a 🌀 Prompt + LoRAs are, and the bands that drag them.
//
// A list is a few short lines, not a page: it takes the room it needs between
// two limits and the prompt keeps the rest, rather than the two splitting the
// node down the middle. A height set by hand is bounded more loosely - that
// one was asked for.
//
// `ui` is what prompt_ui.js keeps about a node, and a box is one of its boxes.
// On a list this keeps:
//   rows       { value, count }: the rows counted for that text, wrapped lines too
//   shownRows  the rows it is given now
//   asked      the height in pixels that came to
//   settled    whether it is laid out at that height, so its wrapped lines count
//   loading    whether it still has to settle into the room its workflow saved
//   took       the room last charged to the node

import { app } from "../../scripts/app.js";
import { pickStyles, textLook } from "./prompt_colours.js";
import { el } from "./prompt_dom.js";

const LIST_ROWS_MIN = 2;
const LIST_ROWS_MAX = 6;
const LIST_ROWS_HELD_MAX = 30;
const LIST_ROW_H = 16;
const LIST_CHROME = 10;
// The most a double-click on the prompt's band fits it to. A prompt is prose
// and can run to a page; a node a page tall is not what anyone was asking for.
const PROMPT_FIT_ROWS_MAX = 40;

// Heights set by dragging, in rows, by widget name. It lives in the node's
// properties because that is where a view this node keeps belongs: serialised
// with the node, restored with it, and no slot in widgets_values.
const ROWS_PROP = "warppipeListRows";
// What a widget given no room to draw in returns, which is how both renderers
// are told to leave it out: neither sizes by widget.hidden.
const NO_ROOM = -4;

/** What the node keeps of one box under a property of its own. */
export const boxProp = (node, prop, box) => node.properties?.[prop]?.[box.name];

/** Keep `value` there, or nothing at all for null. */
export function setBoxProp(node, prop, box, value) {
  const kept = { ...(node.properties?.[prop] ?? {}) };
  if (value === null) delete kept[box.name];
  else kept[box.name] = value;
  node.properties = { ...(node.properties ?? {}), [prop]: kept };
}

/** Make a change to the graph that is one step of undo.
 *
 * ComfyUI notices a change to the graph on a mouse-up on the canvas or a key,
 * and a drag in a box is neither - the canvas is kept out of it. Unsaid, a
 * height set by hand was not autosaved, did not mark the workflow as changed
 * and was no step of undo, so a reload quietly lost it.
 */
export function asOneChange(work) {
  app.canvas?.emitBeforeChange?.();
  work();
  app.canvas?.emitAfterChange?.();
}

const clamp = (value, low, high) => Math.min(high, Math.max(low, value));

// --- measuring -----------------------------------------------------------------

// A textarea styled the way ComfyUI styles every multiline widget, so a list
// can be measured before its own textarea exists. The constants above were the
// guess this replaced: a row two pixels too tall, which put a loading list at
// the wrong height and had ComfyUI size the node from it.
let standIn = null;
function standInBox() {
  if (!standIn?.isConnected) {
    standIn = document.createElement("textarea");
    standIn.className = "comfy-multiline-input";
    standIn.tabIndex = -1;
    standIn.setAttribute("aria-hidden", "true");
    standIn.style.cssText = "position: absolute; left: -9999px; top: 0; visibility: hidden;";
    document.body.appendChild(standIn);
  }
  return standIn;
}

/** The height of one text row in a box, as laid out, and the padding around them all. */
function metricsOf(box) {
  const cs = getComputedStyle(box.el?.textarea ?? box.el ?? standInBox());
  // ComfyUI leaves line-height at "normal", which computes to a word.
  const line = parseFloat(cs.lineHeight) || Math.round(parseFloat(cs.fontSize) * 1.35);
  const pad = parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom);
  return { line: line || LIST_ROW_H, pad: Number.isFinite(pad) ? pad : LIST_CHROME };
}

/** The rows a list's text takes, its wrapped lines counted once it is laid out.
 *
 * The box is asked how much of itself it is hiding rather than the text
 * being measured a second time here - that is what catches a line long
 * enough to wrap, and a foldered LoRA name wraps often in a node no wider
 * than it has to be. Only what overflows adds a row, so an empty list does
 * not grow to fill whatever height it happens to have been given.
 */
function countRows(box, { line, pad }) {
  const { el: input, asked } = box;
  const value = box.widget.value || "";
  // The answer is remembered against the text it was measured for. Letting
  // it fall back once the extra room has made the overflow go away is how
  // a box ends up flickering between two heights, a line at a time.
  if (box.rows?.value !== value) box.rows = { value, count: value.split("\n").length };
  // Only a box that has settled near the height it was last given can say
  // anything useful about what it is hiding. Laid out larger, a box still
  // at the size a multiline widget starts at reports a wall of rows; laid
  // out smaller - a node off screen, or a first pass - it reports the
  // whole text as overflow. Either would be remembered as rows the text
  // does not have.
  box.settled =
    !!asked && input?.clientHeight >= asked - 2 && input.clientHeight <= asked + 2 * line;
  if (box.settled && input.scrollHeight > input.clientHeight) {
    const seen = Math.round((input.scrollHeight - pad) / line);
    box.rows.count = Math.min(LIST_ROWS_MAX, Math.max(box.rows.count, seen));
  }
  return clamp(box.rows.count, LIST_ROWS_MIN, LIST_ROWS_MAX);
}

/** How tall a list wants to be: the lines it holds, within its two limits.
 *
 * A height dragged by hand replaces all of that. It was asked for, so it
 * is kept whatever the text does, and the box scrolls like any other.
 */
function listHeight(node, box) {
  const metrics = metricsOf(box);
  const held = boxProp(node, ROWS_PROP, box);
  box.shownRows = held || countRows(box, metrics);
  // Nothing left to learn once a held box is there: the rows were asked for.
  if (held) box.settled = !!box.el;
  box.asked = Math.round(box.shownRows * metrics.line + metrics.pad) + 2;
  return box.asked;
}

/** What a list costs the node: its own height and the margins ComfyUI takes off
 *  each end of a widget's room before it places the element. */
const listSlot = (node, box) => listHeight(node, box) + 2 * (box.widget.margin ?? 0);

/** How tall a textarea would be with nothing of its text hidden.
 *
 * Asked of a copy rather than of the box: a textarea reports how much it
 * hides but not how much room it has spare, and shrinking the real one to
 * find out would show. The copy wraps where the box does - same font, same
 * padding, same width and the same reserved scrollbar.
 */
function heightOfCopy(textarea) {
  const cs = getComputedStyle(textarea);
  const copy = document.createElement("textarea");
  Object.assign(
    copy.style,
    textLook(cs),
    pickStyles(cs, ["boxSizing", "scrollbarGutter", "whiteSpace", "overflowWrap", "wordBreak"]),
    {
      position: "absolute",
      left: "-9999px",
      top: "0",
      visibility: "hidden",
      overflow: "hidden",
      width: `${textarea.offsetWidth}px`,
      height: "0px",
    }
  );
  copy.value = textarea.value;
  document.body.append(copy);
  const height = copy.scrollHeight;
  copy.remove();
  return height;
}

// --- the lists -------------------------------------------------------------------

/** Give a widget its room, or none at all to hide it.
 *
 * Both are asked for twice over: the canvas renderer sizes a widget from
 * computeSize and Nodes 2.0 from computeLayoutSize, and a widget with no
 * height still leaves its element on the page, so that is hidden by hand.
 */
function giveRoom(widget, slot) {
  const hidden = slot === NO_ROOM;
  const height = Math.max(0, slot);
  widget._wpeHidden = hidden;
  // The layer of DOM widgets does read widget.hidden. Without it a box with
  // no room keeps its container on the page, which then falls back to the
  // full height of the canvas and takes every click over the nodes below.
  widget.hidden = hidden;
  widget.computeSize = () => [0, slot];
  widget.computeLayoutSize = () => ({ minHeight: height, maxHeight: height, minWidth: 0 });
  const input = widget.inputEl ?? widget.element;
  if (input) input.style.display = hidden ? "none" : "";
}

/** Let the node grow or shrink by what a list now takes.
 *
 * A node loaded from a workflow was saved at the height its lists had
 * settled to. Until a list has settled again - its own textarea there
 * and laid out, its wrapped lines counted - what it takes is noted
 * rather than charged to the node. Charging it grew the node by every
 * wrapped line, or shrank it by a guessed row, on every reload.
 */
function charge(node, box, want) {
  const had = box.took;
  box.took = want;
  if (box.loading || had === undefined || had === want || !node.size) return;
  node.setSize?.([node.size[0], Math.max(0, node.size[1] + want - had)]);
}

/** Size both lists, and let the node carry whatever they now take.
 *
 * A box that gains a line takes the room from the node rather than from
 * the prompt above it, and gives it back when the line goes - which is
 * also how the second box makes room for itself when it is switched on.
 */
export function sizeBoxes(ui) {
  for (const box of ui.lists) {
    const shown = !ui.isOff(box);
    // Measured before it is hidden: a box with no room reports none.
    const want = shown ? listSlot(ui.node, box) : 0;
    giveRoom(box.widget, shown ? want : NO_ROOM);
    // The grip is a sibling of the textarea, not part of it, so hiding the
    // box does not hide the band along its bottom.
    if (box.grip) box.grip.style.display = shown ? "" : "none";
    charge(ui.node, box, want);
    if (!shown || box.settled) box.loading = false;
  }
}

/** Set the rows a list is held at, or clear it back to sizing itself for null. */
function holdRows(ui, box, rows) {
  setBoxProp(ui.node, ROWS_PROP, box, rows === null ? null : clamp(rows, 1, LIST_ROWS_HELD_MAX));
  sizeBoxes(ui);
  ui.node.setDirtyCanvas?.(true, true);
}

/** A workflow saved the height that holds its lists as well, so finding
 * them on load is not somebody adding lines or opening the second box: the
 * lists settle into the room the node already has.
 *
 * They are sized here, from the text and heights just restored, rather
 * than on the first look around. ComfyUI works out how small a loading node
 * may be straight after this, and draws it before that look - both from
 * two-line lists, which then jumped to the height they were saved at.
 */
export function sizeLoadedBoxes(ui) {
  for (const box of ui.lists) box.loading = true;
  sizeBoxes(ui);
}

/** A node made from scratch is as tall as ComfyUI worked out its widgets
 * needed, which it did before the lists had a height of their own. It
 * grows by what its first list takes, so the prompt is the size it has always
 * been and the boxes are extra.
 */
export function growForList({ node, list }) {
  if (list) node.setSize?.([node.size[0], node.size[1] + listSlot(node, list)]);
}

// --- the prompt --------------------------------------------------------------------

/** How tall the node is and the prompt in it, as the canvas laid it out: where
 *  a drag or a fit begins. */
const promptStart = ({ node, prompt }) => ({
  node: node.size[1],
  prompt: prompt.widget.computedHeight ?? prompt.el?.offsetHeight ?? 0,
});

/** Make the prompt `height` tall, from where a drag or a fit began.
 *
 * The prompt is the one box with no height of its own: it takes whatever
 * the node has left once the lists have theirs. So it is resized by moving
 * the node's bottom edge, and the lists below it move down with the edge
 * rather than giving up any of theirs - each box is sized by its own band.
 *
 * That is also why nothing is stored for it. Its height is the node's,
 * less the lists, and the node's size is saved with the workflow already;
 * a second copy in the properties could only disagree with it, and the
 * one way to settle that on load would be to resize the node.
 */
function sizePrompt({ node, prompt }, start, height) {
  // No smaller than ComfyUI will lay it out, or the node ends short of its
  // widgets and the last of them hangs off the bottom.
  const floor = prompt.widget.computeLayoutSize?.(node)?.minHeight ?? 50;
  const target = Math.max(floor, Math.round(height));
  node.setSize?.([node.size[0], Math.max(0, start.node + target - start.prompt)]);
  node.setDirtyCanvas?.(true, true);
}

/** Make the prompt just tall enough for its text. */
function fitPrompt(ui) {
  const { el: input } = ui.prompt;
  if (!input) return;
  const { line, pad } = metricsOf(ui.prompt);
  // The editor knows, and knows what is folded away.
  const wanted = input.contentHeight ?? heightOfCopy(input);
  const spare = Math.min(wanted, PROMPT_FIT_ROWS_MAX * line + pad) - input.clientHeight;
  const start = promptStart(ui);
  sizePrompt(ui, start, start.prompt + spare);
}

// --- the bands ---------------------------------------------------------------------

/** What a pointer move does during a drag that began with this press. */
function dragFrom(ui, box, { clientY: from }) {
  // Counted in canvas pixels rather than screen ones, so a drag moves the
  // edge by as much as the pointer wherever the canvas is zoomed to.
  const scale = app.canvas?.ds?.scale || 1;
  // The prompt follows the pointer a pixel at a time; a list moves in
  // whole rows, because a list is counted in rows.
  if (box === ui.prompt) {
    const start = promptStart(ui);
    return (e) => sizePrompt(ui, start, start.prompt + (e.clientY - from) / scale);
  }
  const line = metricsOf(box).line * scale;
  const rows = box.shownRows;
  return (e) => holdRows(ui, box, rows + Math.round((e.clientY - from) / line));
}

function makeGrip(ui, box) {
  const isPrompt = box === ui.prompt;
  const grip = el("div", {
    class: "wps-grip",
    title: `Drag to set the height · double-click to fit the ${isPrompt ? "text" : "list"}`,
  });
  grip.addEventListener("pointerdown", (e) => {
    // The canvas pans and selects on the same button underneath.
    e.preventDefault();
    e.stopPropagation();
    grip.setPointerCapture(e.pointerId);
    grip.classList.add("is-held");
    // The whole drag is one step of undo; see asOneChange.
    app.canvas?.emitBeforeChange?.();
    const drag = dragFrom(ui, box, e);
    const done = () => {
      grip.classList.remove("is-held");
      grip.removeEventListener("pointermove", drag);
      grip.removeEventListener("pointerup", done);
      grip.removeEventListener("pointercancel", done);
      app.canvas?.emitAfterChange?.();
    };
    grip.addEventListener("pointermove", drag);
    grip.addEventListener("pointerup", done);
    grip.addEventListener("pointercancel", done);
  });
  grip.addEventListener("dblclick", (e) => {
    e.preventDefault();
    e.stopPropagation();
    asOneChange(() => (isPrompt ? fitPrompt(ui) : holdRows(ui, box, null)));
  });
  return grip;
}

/** A band along the bottom of a box, dragged to set its height. A double-click
 *  hands a list's height back to the list, and makes the prompt as tall as its text. */
export function attachGrip(ui, box) {
  const holder = box.el?.parentElement;
  if (!holder) return;
  box.grip ??= makeGrip(ui, box);
  if (box.grip.parentElement !== holder) holder.appendChild(box.grip);
}
