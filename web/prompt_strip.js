// The line under the prompt that describes the LoRA at the caret, and the
// dialog with everything about it.

import { button, el } from "./prompt_dom.js";
import { wordPattern } from "./prompt_colours.js";

const OPEN_TITLE = "See the preview, the trigger words and the link";
// How many trigger words the line has room for; the details list them all.
const WORDS_MAX = 6;

const joined = (...parts) => parts.filter(Boolean).join(" · ");
const span = (className, text, title) => el("span", { class: className, text, title });
const civitaiLink = (className, url, text, title) =>
  el("a", {
    class: className,
    href: url,
    target: "_blank",
    rel: "noopener noreferrer",
    text,
    title,
  });

// --- the details -----------------------------------------------------------

/** The preview: the thumbnail first, then the file itself once it arrives. The
 *  cached 320px copy is already there, so something is on screen immediately. */
function previewOf(thumbnail) {
  const img = el("img", { alt: "", src: thumbnail });
  const full = new Image();
  full.onload = () => {
    img.src = full.src;
  };
  full.src = `${thumbnail}&full=1`;
  return el("div", { class: "wpd-shot" }, img);
}

function detailWord(word, promptText, insertWords) {
  // Dimmed when already written: the point is to see what is missing. As a
  // whole word, the way it is coloured - "red" is not in "cluttered".
  const written = wordPattern(word).test(promptText);
  const onClick = (e) => {
    insertWords(word);
    e.currentTarget.classList.add("is-in");
  };
  return button(word, onClick, "wpd-word" + (written ? " is-in" : ""));
}

/** Everything about one LoRA, at a size worth looking at.
 *
 * The strip is a line, so it can only ever show a thumbnail and the first few
 * trigger words. This is the rest: the preview at its own size, every trigger
 * word, and the link. It opens from the strip, on whichever tag the caret is
 * in, so it needs no list of its own to find things in.
 */
export function openDetails(entry, promptText, insertWords) {
  document.querySelector(".wpd-backdrop")?.remove();

  const shut = () => {
    backdrop.remove();
    document.removeEventListener("keydown", onKey, true);
  };
  const onKey = (e) => {
    if (e.key !== "Escape") return;
    e.stopPropagation();
    shut();
  };

  const div = (className, text) => el("div", { class: className, text });
  const meta = joined(entry.creator, entry.structured && entry.version, entry.base_model);
  const words = (entry.triggers ?? []).map((word) => detailWord(word, promptText, insertWords));
  const side = el(
    "div",
    { class: "wpd-side" },
    div("wpd-title", entry.title || entry.name),
    meta ? div("wpd-meta", meta) : null,
    div("wpd-file", entry.id),
    words.length > 0 && div("wpd-label", `Trigger words (${words.length})`),
    words.length > 0 && el("div", { class: "wpd-words" }, ...words),
    el(
      "div",
      { class: "wpd-foot" },
      entry.url ? civitaiLink("wpd-btn", entry.url, "Civitai ↗") : null,
      button("Close", shut, "wpd-btn")
    )
  );
  const preview = entry.thumbnail ? previewOf(entry.thumbnail) : null;
  const modal = el("div", { class: "wpd-modal" + (preview ? "" : " is-bare") }, preview, side);
  const backdrop = el("div", { class: "wpd-backdrop" }, modal);
  backdrop.addEventListener("mousedown", (e) => {
    if (e.target === backdrop) shut();
  });
  document.addEventListener("keydown", onKey, true);
  document.body.appendChild(backdrop);
}

// --- the strip -------------------------------------------------------------

/** What a strip says of the caret's LoRA, left to right.
 *
 * `off` is why it is not loaded, `pass` which list it is in when there are two,
 * and `word` and `others` are for a caret in a trigger word rather than a tag:
 * the word itself, and whoever else declares it. */
function describeTag({ tag, entry, fits, off, pass, word, others, insertWords, openFull }) {
  const words = (entry?.triggers ?? []).slice(0, WORDS_MAX);
  return [
    // The word first: it is what the caret is in, and the rest of the line
    // answers whose it is.
    word && span("wps-via" + (off ? " is-off" : ""), word),
    word && span("wps-from", "from"),
    ...(entry ? describeEntry(entry, fits, openFull) : [missingName(tag.name)]),
    span(
      "wps-chip wps-weight",
      tag.weight.toFixed(2),
      // From a trigger word the keys would change the word's emphasis instead.
      word ? "The weight its tag loads it at" : "Ctrl+↑ / Ctrl+↓ to change, in steps of 0.1"
    ),
    // Plain words after the weight, so the state reads with the number it is
    // about: "0.00 off", "1.00 model 2".
    off && stateNote("off", `Not loaded: ${off}`),
    pass && stateNote(`model ${pass}`, `In the list for model ${pass}`),
    others?.length > 0 &&
      stateNote(`+${others.length}`, `Also a trigger word of ${others.join(", ")}`),
    words.length > 0 && wordChips(words, insertWords),
    entry?.url && stripLink(entry.url, words.length > 0),
  ];
}

const missingName = (name) => span("wps-name is-missing", `${name} — no such file`, name);

const stateNote = (text, title) => span("wps-by wps-state", text, title);

function describeEntry(entry, fits, openFull) {
  const by = joined(entry.creator, entry.structured && entry.version);
  const other = fits === false;
  return [
    entry.thumbnail &&
      el("img", {
        class: "wps-thumb wps-open",
        loading: "lazy",
        alt: "",
        src: entry.thumbnail,
        title: OPEN_TITLE,
        onClick: openFull,
      }),
    el("span", {
      class: "wps-name wps-open",
      text: entry.title || entry.name,
      title: OPEN_TITLE,
      onClick: openFull,
    }),
    by && span("wps-by", by),
    // The same thing the orange in the prompt says, in words.
    entry.base_model &&
      span(
        "wps-by" + (other ? " is-other" : ""),
        entry.base_model,
        other ? "Made for another base model than the one connected" : null
      ),
  ];
}

/** The buttons are the mouse's route to these; the key in front says the
 *  keyboard has one too, which is otherwise nowhere on screen. */
function wordChips(words, insertWords) {
  return el(
    "span",
    { class: "wps-words" },
    span("wps-key", "⇥", "Tab inserts a trigger word"),
    ...words.map((word) =>
      button(word, () => insertWords(word), "wps-chip wps-word", `Insert "${word}"`)
    )
  );
}

function stripLink(url, afterWords) {
  const link = civitaiLink("wps-link", url, "↗", "Open its page on Civitai");
  // Without trigger words nothing has pushed to the right yet.
  if (!afterWords) link.style.marginLeft = "auto";
  return link;
}

/** One line under the prompt, describing the tag the caret is in.
 *
 * This is what the cards became. A card per LoRA repeated what the text already
 * said, and needed a scrolling panel and a draggable split to hold them all -
 * which is where the flickering and the caret-hiding came from. Only one LoRA
 * can be under the caret, so only one line is ever needed.
 */
export function makeStrip() {
  const strip = el("div", { class: "wps" });
  // Pressing on the strip must not take the caret out of the box it describes.
  // The strip clears when that box loses focus, so a press on the name or the
  // thumbnail cleared it while the button was still down, and the click that
  // would have opened the details landed on nothing. Two things take the focus:
  // the browser, moving it to whatever was pressed, and ComfyUI, which blurs
  // every text widget on any mousedown outside it, from a listener on the
  // document - so the press is kept from reaching that as well. The click still
  // happens; only the focus stays where it was.
  strip.addEventListener("mousedown", (e) => {
    e.preventDefault();
    e.stopPropagation();
  });

  /** An ordinary strip of these parts: whatever it showed before, this is no offer. */
  const fill = (...parts) => {
    strip.replaceChildren(...parts.filter(Boolean));
    strip.classList.remove("wps-offer");
    strip.onclick = null;
    strip.removeAttribute("title");
  };

  return {
    el: strip,
    idle: (text) => fill(span("wps-idle", text)),
    /** Describe a tag; see describeTag for what it is told. */
    show: (about) => fill(...describeTag(about)),

    /** A tag written into the prose still loads - that is how an A1111 prompt
     *  arrives, and how every workflow saved before the list existed reads. The
     *  list is where it can be seen at a glance, and moving it is a single edit
     *  the reader should get to approve rather than have done to their prompt. */
    offerMove(count, move) {
      fill(
        span("wps-idle", `${count} LoRA${count === 1 ? "" : "s"} in the prompt`),
        button("Move into the list", null, "wps-chip wps-do")
      );
      strip.classList.add("wps-offer");
      strip.title = "Take the tags out of the prose and put them in the LoRAs box";
      // On the line rather than on the button, so the words are a target too.
      strip.onclick = move;
    },
  };
}
