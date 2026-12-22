// The "/" of the prompt boxes: LoRAs and embeddings suggested as you type.

import { slashOpensSearch, takesSuggestion } from "./editor_core.js";
import { fitsBase } from "./model_base.js";
import { claimKey, edit, lineBounds, tagAt, tagInsertion, wordsInsertion } from "./prompt_edit.js";
import { stemOf } from "./text.js";

const MATCHES_MAX = 40;
// Any of these after the slash means it was not the start of a name.
const NOT_IN_A_NAME = /[\n,<>/]/;

/** The entries that hold every word of `query`, the best first.
 *
 * A LoRA for another base model does not work on the model that is wired
 * in, so suggesting it is a waste of the list. Only what is *known* not to
 * fit is dropped: a file with no sidecar declares no base model, and guessing
 * it does not fit would hide a working LoRA - in one real collection 163 of
 * 761 files say nothing about their base. Those sort last, so the first
 * suggestion is always a fit when a fit exists.
 */
function matchEntries(entries, query, base) {
  const q = query.toLowerCase();
  const terms = q.split(/\s+/).filter(Boolean);
  if (!terms.length) return []; // a bare "/" is a slash, not a request

  const holdsQuery = (e) => {
    const hay = `${e.creator || ""} ${e.name} ${e.folder} ${stemOf(e.id)}`.toLowerCase();
    return terms.every((term) => hay.includes(term));
  };
  const unknownFit = (e) => (fitsBase(e, base) ? 0 : 1);
  const lead = (e) => {
    if (stemOf(e.id).toLowerCase().startsWith(q)) return 0;
    return e.name.toLowerCase().startsWith(q) ? 1 : 2;
  };
  return entries
    .filter((e) => fitsBase(e, base) !== false && holdsQuery(e))
    .sort(
      (a, b) =>
        unknownFit(a) - unknownFit(b) ||
        lead(a) - lead(b) ||
        stemOf(a.id).length - stemOf(b.id).length
    )
    .slice(0, MATCHES_MAX);
}

/** What is drawn after a query for this entry: the rest of its name, or all of it. */
function restOfName(entry, query) {
  const stem = stemOf(entry.id);
  return stem.toLowerCase().startsWith(query.toLowerCase()) ? stem.slice(query.length) : ` ${stem}`;
}

/** Inline completion for "/", and the trigger words that follow it.
 *
 * Typing / at the start of a word starts a suggestion. The best match is drawn
 * in grey at the end of the caret's line; Tab takes it, the arrows walk the
 * alternatives, Escape or moving away drops it. Enter takes only one that was
 * walked to: until then it is the line break it always is. Nothing is written
 * before that: the textarea holds only what was typed, so a suggestion cannot
 * be typed over, cannot land in the undo history, and cannot mark the workflow
 * changed.
 *
 * Taking a LoRA that declares trigger words offers them straight away as a
 * second suggestion, so the common pair - add it, then say its word - is Tab
 * twice and no dialog.
 *
 * A popover anchored near the caret was the obvious design and kept covering
 * the text: the caret's position has to be estimated from a mirror of the text,
 * and any disagreement puts the menu on what is being typed. Grey text needs no
 * estimating; the same layer draws it, from the same string.
 *
 * Trigger words are prose, so they are written into the prompt even when the
 * tag offering them is in a list box. `wordsTarget` says where that is; the
 * grey text is drawn there too, so the offer is shown where it will land.
 */
export function inlineCompletion({
  textarea,
  lit,
  signal,
  library, // () => the entries, as a promise
  baseOf, // () => the connected base model, as a promise
  lookup, // name -> its entry
  wordsTarget, // () => { textarea, lit, at }, or null
  say, // text -> the strip shows it for a moment; without one, the strip is itself again
  commit,
}) {
  // The suggestion on screen, or null:
  //   kind     "search" for entries after a slash, "words" for trigger words
  //   to       the box it is drawn on, { textarea, lit }
  //   at       the slash, or the end of the line the words go on
  //   choices  entries or words; `index` is the one shown, and `moved` whether
  //            the arrows chose it
  let session = null;
  let run = 0; // so a slow lookup cannot overwrite a newer one
  let slashAt = null; // where a slash that was just pressed lands
  let missed = false; // whether the strip says that nothing matches

  const suggest = (fields) => {
    session = { choices: [], index: 0, moved: false, ...fields };
  };

  /** Nothing in grey after a slash looks like a key that does not work, so it is said. */
  const tellMiss = (query) => {
    if (query) say(`No match for "${query}"`);
    else if (missed) say();
    missed = !!query;
  };

  const drop = () => {
    const to = session?.to;
    session = null;
    to?.lit?.setGhost(null);
    tellMiss(null);
  };

  /** Where the grey text goes, and what it says, for one choice. */
  const ghostOf = ({ kind, to, at, query }, choice) => {
    const value = to.textarea.value || "";
    if (kind === "words") {
      // Drawn from the same plan Tab will write, joiner and all.
      const plan = wordsInsertion(value, at, choice);
      return { at: plan.from, text: plan.text };
    }
    // At the end of the caret's line, so text after the caret is never pushed
    // out of step with the real textarea underneath.
    const { end } = lineBounds(value, at + 1 + query.length);
    return { at: end, text: restOfName(choice, query) };
  };

  const draw = () => {
    const { to, choices, index } = session;
    if (!choices.length) {
      to.lit?.setGhost(null);
      return;
    }
    const nth = choices.length > 1 ? ` ${index + 1}/${choices.length} ↑↓` : "";
    to.lit?.setGhost({ ...ghostOf(session, choices[index]), hint: `${nth} ⇥` });
  };

  const look = async () => {
    const mine = ++run;
    const [entries, base] = await Promise.all([library(), baseOf()]);
    if (session?.kind !== "search" || mine !== run) return;
    session.choices = matchEntries(entries, session.query, base);
    session.index = 0;
    session.moved = false;
    draw();
    tellMiss(session.choices.length ? null : session.query.trim());
  };

  /** Offer a LoRA's trigger words, all of them first, then one at a time. */
  const offerTriggers = (triggers) => {
    const words = (triggers ?? []).filter(Boolean);
    if (!words.length) return;
    const to = wordsTarget() ?? { textarea, lit, at: textarea.selectionStart };
    suggest({
      kind: "words",
      to,
      at: lineBounds(to.textarea.value || "", to.at).end,
      choices: words.length > 1 ? [words.join(", "), ...words] : words,
    });
    draw();
  };

  const takeWords = ({ to, at }, words) => {
    // Where the grey text was: after a tag on its own line, or at the end of
    // the prompt line the reader last left off on.
    const plan = wordsInsertion(to.textarea.value || "", at, words);
    const { selectionStart, selectionEnd } = textarea;
    drop();
    edit(to.textarea, plan.from, plan.to, plan.text);
    // Writing into another box takes the focus with it. Typing carries on
    // where it was: the words went to the prompt, the reader did not.
    if (to.textarea !== textarea) {
      textarea.focus();
      textarea.setSelectionRange(selectionStart, selectionEnd);
    }
    commit();
  };

  const takeEntry = ({ at, query }, entry) => {
    const stem = stemOf(entry.id);
    const end = at + 1 + query.length;
    drop();
    if (entry.kind === "embeddings") {
      // An embedding is prompt text: it goes exactly where it was typed.
      edit(textarea, at, end, `embedding:${stem}`);
      commit();
      return;
    }
    const plan = tagInsertion(textarea.value || "", at, end, `<lora:${stem}:1.00>`);
    edit(textarea, plan.from, plan.to, plan.text, plan.caret);
    commit();
    offerTriggers(entry.triggers);
  };

  const accept = () => {
    const take = session.kind === "words" ? takeWords : takeEntry;
    take(session, session.choices[session.index]);
  };

  /** Tab on a tag offers its trigger words, however long ago it was added.
   *
   * It is the same key that offered them the moment it went in, so there is
   * nothing extra to know - put the caret in a tag and ask again.
   *
   * Every outcome answers. Doing nothing when there are no words to offer is
   * indistinguishable from the key not working at all, and a quarter of a
   * real collection - 470 of 1884 files - declares none.
   */
  const askTag = (e) => {
    const tag = tagAt(textarea.value || "", textarea.selectionStart);
    if (!tag) return; // not on a tag: Tab keeps its usual meaning
    claimKey(e);
    const entry = lookup(tag.name);
    if (!entry) say(`${tag.name} — no such file in the library`);
    else if (entry.triggers?.length) offerTriggers(entry.triggers);
    else say(`${entry.title || entry.name} declares no trigger words`);
  };

  /** A key while a suggestion is on screen. */
  const steer = (e) => {
    const { kind, choices, index, moved } = session;
    if (!choices.length) {
      if (e.key === "Escape") drop();
      return;
    }
    if (takesSuggestion(e.key, moved)) {
      claimKey(e);
      accept();
      return;
    }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      claimKey(e);
      const step = e.key === "ArrowDown" ? 1 : -1;
      session.index = (index + step + choices.length) % choices.length;
      session.moved = true;
      draw();
      return;
    }
    if (e.key === "Escape") e.stopPropagation();
    // Typing on past trigger words is a decision to write your own instead.
    if (e.key === "Escape" || e.key === "Enter" || kind === "words") drop();
  };

  const onKey = (e) => {
    slashAt = null;
    // Ctrl+/ switches a line off; only a bare slash starts a suggestion.
    if (e.key === "/" && !e.ctrlKey && !e.metaKey && !e.altKey) {
      // A second slash is a // note or a path, not a longer search.
      drop();
      // Its input event starts the search. A timer could come after the next letters.
      slashAt = textarea.selectionStart;
    } else if (session) {
      steer(e);
    } else if (e.key === "Tab") {
      askTag(e);
    }
  };

  const onInput = () => {
    const value = textarea.value || "";
    if (slashAt !== null && slashOpensSearch(value, slashAt)) {
      suggest({ kind: "search", to: { textarea, lit }, at: slashAt, query: "" });
      slashAt = null;
    }
    if (session?.kind !== "search") return;
    // The session lasts as long as the caret is still after its own slash.
    const { at } = session;
    const caret = textarea.selectionStart;
    const query = value.slice(at + 1, caret);
    if (value[at] !== "/" || caret <= at || NOT_IN_A_NAME.test(query)) {
      drop();
      return;
    }
    session.query = query;
    look();
  };

  textarea.addEventListener("keydown", onKey, { signal });
  textarea.addEventListener("input", onInput, { signal });
  // Clicking elsewhere in the text is a decision not to complete.
  textarea.addEventListener("blur", drop, { signal });
  textarea.addEventListener("pointerdown", drop, { signal });
}
