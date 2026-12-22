// What a prompt box colours, and how its colours sit on ComfyUI's textarea: the
// parts the code editor (prompt_editor.js) and the plain box (prompt_layer.js) share.

import { WORD_CHAR } from "./editor_core.js";
import { LORA_TAG_SOURCE, parseLoraTags } from "./prompt_marks.js";

const TAG_RE = new RegExp(LORA_TAG_SOURCE, "gi");
const COMMENT_RE = /\/\/[^\n]*/g;
const EMBED_RE = /\bembedding:([^\s,]+)/gi;
// Shorter trigger words are left uncoloured.
const TRIGGER_MIN = 3;

/** A trigger word as a pattern that finds it only as a whole word.
 *
 * Matched as a bare substring, "red" was a trigger word inside "cluttered" and
 * "art" inside "party". The edge is only drawn where the word has a letter or
 * digit to draw it against, so one that starts or ends in punctuation -
 * "(masterpiece)" - still matches wherever it is written. Letters are any
 * script's: plenty of trigger words are not English.
 */
export function wordPattern(word) {
  const body = word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const before = WORD_CHAR.test(word[0]) ? "(?<![\\p{L}\\p{N}_])" : "";
  const after = WORD_CHAR.test(word.at(-1)) ? "(?![\\p{L}\\p{N}_])" : "";
  return new RegExp(before + body + after, "giu");
}

/** Non-overlapping spans, earliest first: a note swallows anything after it.
 *
 * `status` answers for one LoRA name: null when there is nothing to say, or any
 * of a class, a reason and the file it links to when there is. `triggers` are
 * the words to find, each already knowing its class, its reason and the files
 * it belongs to. Deciding any of that here would mean knowing the library, the
 * connected model and every other box; this only needs to be told.
 *
 * `link` is the files a span belongs to, so one LoRA's tag and its words can
 * be picked out together.
 */
export function tokenise(text, status, triggers) {
  const spans = [];
  const claim = (match, look) => {
    const start = match.index;
    const end = start + match[0].length;
    if (!spans.some((s) => start < s.end && s.start < end)) spans.push({ start, end, ...look });
  };

  for (const note of text.matchAll(COMMENT_RE)) {
    // A tag switched off is still that LoRA's, so the note it is in links to
    // it: with the caret on one of its words, the line that parks it shows.
    const link = parseLoraTags(note[0])
      .map((tag) => status?.(tag.name)?.link)
      .filter(Boolean);
    claim(note, { cls: "wpe-note", link });
  }
  for (const tag of text.matchAll(TAG_RE)) {
    const { cls = "wpe-tag", title, link } = status?.(tag[1].trim()) ?? {};
    claim(tag, { cls, title, link: link ? [link] : [] });
  }
  for (const embedding of text.matchAll(EMBED_RE)) claim(embedding, { cls: "wpe-embed" });
  // Longest first, so a phrase is claimed whole rather than by a shorter word
  // inside it that belongs to some other LoRA.
  const words = triggers
    .filter((trigger) => trigger.word.length >= TRIGGER_MIN)
    .sort((a, b) => b.word.length - a.word.length);
  for (const trigger of words) {
    const { cls, title, link } = trigger;
    for (const found of text.matchAll(wordPattern(trigger.word))) {
      claim(found, { cls, title, link, trigger });
    }
  }

  return spans.sort((a, b) => a.start - b.start);
}

/** The trigger word the caret is in or against, as `triggers` described it. */
export function triggerAt(text, index, triggers) {
  const spans = tokenise(text, null, triggers);
  return spans.find((s) => s.trigger && index >= s.start && index <= s.end)?.trigger ?? null;
}

/** A span's classes: its own, and one more while its LoRA is picked out. */
export function spanClass(span, linked) {
  return span.link?.some((id) => linked.has(id)) ? `${span.cls} wpe-linked` : span.cls;
}

/** What a box is coloured by, and the calls that change it. Each ends in a repaint. */
export function boxMarks(repaint) {
  const marks = { status: null, triggers: [], linked: new Set(), ghost: null };
  const set = (changes) => {
    Object.assign(marks, changes);
    repaint();
  };
  const setters = {
    // status(name) -> null, or { cls, title, link } saying what is wrong with
    // it and which file it is; triggers -> [{ word, cls, title, link }].
    setVocabulary: (status, triggers) => set({ status, triggers }),
    // The files whose tags and words are picked out, as a Set of ids.
    setLinked: (linked) => set({ linked }),
    // { at, text, hint } - extra text drawn at an offset, or null for none.
    setGhost: (ghost) => set({ ghost }),
  };
  return { marks, setters };
}

// Everything that decides where a glyph lands, or how the box's edge is drawn.
const GLYPH_STYLES = [
  "fontFamily",
  "fontSize",
  "fontWeight",
  "fontStyle",
  "lineHeight",
  "letterSpacing",
  "textIndent",
  "textTransform",
  "tabSize",
  "textAlign",
  "borderTopWidth",
  "borderRightWidth",
  "borderBottomWidth",
  "borderLeftWidth",
];
const PADDINGS = ["paddingTop", "paddingRight", "paddingBottom", "paddingLeft"];

/** Some of a computed style, as a plain object. */
export const pickStyles = (cs, names) => Object.fromEntries(names.map((name) => [name, cs[name]]));

/** The text of a box as it is set: every glyph, and the padding around them. */
export const textLook = (cs) => pickStyles(cs, [...GLYPH_STYLES, ...PADDINGS]);

/** The look of a box laid exactly over a textarea, without the textarea's padding. */
export function boxLook(textarea, cs) {
  return {
    ...pickStyles(cs, GLYPH_STYLES),
    borderStyle: "solid",
    borderColor: "transparent",
    // The sizes below are the textarea's border box, so this box must measure
    // the same way regardless of what the host stylesheet sets.
    boxSizing: "border-box",
    left: `${textarea.offsetLeft}px`,
    top: `${textarea.offsetTop}px`,
    width: `${textarea.offsetWidth}px`,
    height: `${textarea.offsetHeight}px`,
    // ComfyUI hides the textarea at low zoom; what lies on it follows.
    display: cs.display === "none" ? "none" : "",
  };
}
