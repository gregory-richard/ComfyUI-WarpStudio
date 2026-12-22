// Edits to a prompt box, a textarea or the front an editor puts up for one:
// how text is written into it, and the keys that change a tag or a line.

import { nudgeEmphasis } from "./editor_core.js";
import { emphasisStep } from "./prompt_editor.js";
import { parseLoraTags } from "./prompt_marks.js";
import { toggleCommentLines } from "./text.js";

const WEIGHT_STEP = 0.1;
const WEIGHT_LIMIT = 4;

/** The tag the caret is in or against. Touching either edge counts, so the
 *  weight keys work with the caret just after the closing bracket. */
export function tagAt(text, index) {
  return parseLoraTags(text).find((t) => index >= t.start && index <= t.end) || null;
}

export function lineBounds(text, index) {
  const start = text.lastIndexOf("\n", index - 1) + 1;
  const nl = text.indexOf("\n", index);
  return { start, end: nl === -1 ? text.length : nl };
}

/** Insert over the selection as typing would; false where the browser refuses. */
function typeOver(text) {
  try {
    return document.execCommand("insertText", false, text);
  } catch {
    return false;
  }
}

/** Replace a range, keeping the browser's own undo history.
 *
 * execCommand is the only way to edit a textarea that Ctrl+Z still understands;
 * assigning to value clears the undo stack, which would make every one of these
 * verbs a point of no return. The assignment is kept as a fallback for anywhere
 * the command is refused.
 */
export function edit(textarea, from, to, text, caret = from + text.length) {
  textarea.focus();
  if (textarea.replaceRange) {
    textarea.replaceRange(from, to, text, caret);
    return;
  }
  textarea.setSelectionRange(from, to);
  if (!typeOver(text)) {
    const value = textarea.value || "";
    textarea.value = value.slice(0, from) + text + value.slice(to);
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
  }
  textarea.setSelectionRange(caret, caret);
}

/** Put a tag on a line of its own, where the caret is.
 *
 * Tags are not gathered at the top or the bottom: one belongs where you were
 * writing when you reached for it. The line to itself is what lets the
 * line-based verbs - comment out, move, delete - act on the tag and nothing
 * else, so no new syntax is needed for any of them.
 */
export function tagInsertion(value, from, to, tag) {
  const before = value.slice(0, from).replace(/[ \t]+$/, "");
  const after = value.slice(to).replace(/^[ \t]+/, "");
  const lead = before === "" || before.endsWith("\n") ? "" : "\n";
  const tail = after === "" || after.startsWith("\n") ? "" : "\n";
  return {
    from: before.length,
    to: value.length - after.length,
    text: lead + tag + tail,
    // The caret lands at the end of the tag, so the weight keys and the strip
    // are both already pointing at what was just added.
    caret: before.length + lead.length + tag.length,
  };
}

/** Add words to the end of a line - trigger words, where the reader is.
 *
 * In the prompt that is the end of the line the caret was last on, so the words
 * arrive in the prose rather than in a place of their own. After a tag written
 * inline it is that tag's line, which keeps the two together. A space follows a
 * tag or a comma; anything else is a word already there, and gets a comma first.
 */
export function wordsInsertion(value, index, words) {
  const { start, end } = lineBounds(value, index);
  const kept = value.slice(start, end).trimEnd();
  let joiner = "";
  if (kept) joiner = /[>,]$/.test(kept) ? " " : ", ";
  return { from: start + kept.length, to: end, text: joiner + words };
}

// --- the keys ----------------------------------------------------------------

const roundWeight = (value) =>
  Math.max(-WEIGHT_LIMIT, Math.min(WEIGHT_LIMIT, Math.round(value / WEIGHT_STEP) * WEIGHT_STEP));

/** Keep a key from the browser and from everything else listening. */
export const claimKey = (e) => {
  e.preventDefault();
  e.stopPropagation();
};

/** Ctrl+Up and Ctrl+Down: the weight of the tag at the caret.
 *
 * ComfyUI binds these keys for (word:1.1) emphasis, so outside a tag its
 * handler is left alone and the key keeps its usual meaning. That handler only
 * answers a focused textarea, which the code editor is not, so there the same
 * edit is made here.
 */
function nudgeWeight(box, up, e) {
  const tag = tagAt(box.value || "", box.selectionStart);
  if (!tag) return box.replaceRange ? nudgeOutsideTag(box, up, e) : false;
  claimKey(e);
  const next = roundWeight(tag.weight + (up ? WEIGHT_STEP : -WEIGHT_STEP));
  edit(box, tag.start, tag.end, `<lora:${tag.name}:${next.toFixed(2)}>`);
  return true;
}

/** ComfyUI's emphasis in the code editor, by the step ComfyUI is set to. */
function nudgeOutsideTag(editor, up, e) {
  claimKey(e);
  const step = emphasisStep();
  const { value, selectionStart, selectionEnd } = editor;
  const plan = nudgeEmphasis(value || "", selectionStart, selectionEnd, up ? step : -step);
  if (!plan) return false;
  edit(editor, plan.from, plan.to, plan.text);
  editor.setSelectionRange(plan.from, plan.from + plan.text.length);
  return true;
}

/** Ctrl+/: lines off and on. The backend already drops anything behind a //, so
 *  this needs no syntax of its own - and it reads as switched off, not deleted. */
function toggleLines(box, e) {
  claimKey(e);
  const value = box.value || "";
  const { selectionStart: caret, selectionEnd } = box;
  const { start, end, text } = toggleCommentLines(value, caret, selectionEnd);
  if (text === value.slice(start, end)) return false;
  if (caret === selectionEnd) {
    edit(box, start, end, text, Math.max(start, caret + (text.length - (end - start))));
  } else {
    edit(box, start, end, text);
    box.setSelectionRange(start, start + text.length);
  }
  return true;
}

/** Alt+Up and Alt+Down: the caret's line, moved. Order matters: LoRAs are
 *  applied down the prompt. */
function moveLine(box, up, e) {
  const value = box.value || "";
  const caret = box.selectionStart;
  const here = lineBounds(value, caret);
  if (up ? here.start === 0 : here.end === value.length) return false;
  claimKey(e);

  const other = lineBounds(value, up ? here.start - 1 : here.end + 1);
  const line = value.slice(here.start, here.end);
  const swap = value.slice(other.start, other.end);
  const from = Math.min(here.start, other.start);
  const to = Math.max(here.end, other.end);
  // Keep the caret at the same column of the same line, now moved.
  const column = Math.min(caret - here.start, line.length);
  const landing = up ? from : from + swap.length + 1;
  edit(box, from, to, up ? `${line}\n${swap}` : `${swap}\n${line}`, landing + column);
  return true;
}

/** Carry out the verb this key stands for; true when it changed the text. */
function verbOf(box, e) {
  const ctrl = e.ctrlKey || e.metaKey;
  if (ctrl && e.key === "/") return toggleLines(box, e);
  if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return false;
  const up = e.key === "ArrowUp";
  if (ctrl && !e.altKey) return nudgeWeight(box, up, e);
  if (e.altKey && !ctrl) return moveLine(box, up, e);
  return false;
}

/** The four things the rows used to do, as keys on the text.
 *
 * Each is an ordinary edit to one line, which is why a tag gets a line of its
 * own: commenting, moving and deleting a line then mean exactly one LoRA. The
 * same keys work in the prompt, on a tag written inline there.
 */
export function editVerbs(box, commit, signal) {
  box.addEventListener(
    "keydown",
    (e) => {
      if (verbOf(box, e)) commit();
    },
    { signal }
  );
}
