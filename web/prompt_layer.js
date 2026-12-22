// The plain prompt box: ComfyUI's own textarea, coloured by a layer behind it.
//
// It is what a box is with the code editor switched off, and what it falls back
// to when the editor cannot be made.

import { boxLook, boxMarks, spanClass, textLook, tokenise } from "./prompt_colours.js";
import { codeEditorEnabled, mountCodeEditor } from "./prompt_editor.js";
import { escapeAttr, escapeHTML } from "./text.js";

/** Render the text, with the suggestion spliced in as greyed-out extra text.
 *
 * The suggestion is drawn here rather than written into the textarea. Putting it
 * in the real value meant undoing it on every keystroke - which raced with fast
 * typing and duplicated characters, filled the browser's undo stack with edits
 * nobody made, and marked the workflow dirty while merely browsing. The layer
 * is only a picture of the text, so drawing on it costs nothing and cannot be
 * typed over.
 */
function highlight(text, { status, triggers, ghost, linked }) {
  const cut = ghost ? Math.max(0, Math.min(text.length, ghost.at)) : -1;
  const ghostHTML = ghost
    ? `<span class="wpe-ghost">${escapeHTML(ghost.text)}` +
      `<span class="wpe-ghost-key">${escapeHTML(ghost.hint || "")}</span></span>`
    : "";

  let placed = !ghost;
  const run = (from, to) => {
    if (placed || cut < from || cut > to) return escapeHTML(text.slice(from, to));
    placed = true;
    return escapeHTML(text.slice(from, cut)) + ghostHTML + escapeHTML(text.slice(cut, to));
  };

  let html = "";
  let at = 0;
  for (const span of tokenise(text, status, triggers)) {
    html += run(at, span.start);
    const title = span.title ? ` title="${escapeAttr(span.title)}"` : "";
    // Nested, so a suggestion inside a coloured run still reads as a suggestion.
    html += `<span class="${spanClass(span, linked)}"${title}>${run(span.start, span.end)}</span>`;
    at = span.end;
  }
  html += run(at, text.length);
  // A trailing newline needs something after it or the layer scrolls short.
  return html + "\n";
}

/** What the layer has to look like for its text to lie under the textarea's. */
function layerLook(textarea) {
  const cs = getComputedStyle(textarea);
  // ComfyUI's textarea reserves room for a scrollbar (scrollbar-gutter:
  // stable), so its text is laid out in a narrower box than the layer's.
  // Without matching that, every line wraps in a different place and the
  // colouring slides off the words. Whatever the gutter costs is added to
  // the layer's right padding.
  const borders = parseFloat(cs.borderLeftWidth || "0") + parseFloat(cs.borderRightWidth || "0");
  const gutter = Math.max(0, textarea.offsetWidth - textarea.clientWidth - borders);
  return {
    ...textLook(cs),
    ...boxLook(textarea, cs),
    paddingRight: `${parseFloat(cs.paddingRight || "0") + gutter}px`,
  };
}

/** The title of the layer's span under the pointer, if it has one. */
function titleUnder(layer, { clientX: x, clientY: y }) {
  let tip = null;
  for (const span of layer.querySelectorAll("[title]")) {
    for (const r of span.getClientRects()) {
      const inside = x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
      if (inside) tip = span.getAttribute("title");
    }
  }
  return tip;
}

/** Let the textarea show the titles of the layer's spans; returns the way back.
 *
 * The layer takes no pointer events - the textarea over it has to have them -
 * so a title on one of its spans was never shown, whatever it said. The
 * pointer is checked against the spans instead, and the textarea borrows the
 * title of whichever one it is over, handing back its own when it leaves.
 *
 * Nodes 2.0 puts the widget's own tooltip over the whole box, so the two
 * would stack. Over a word with something particular to say, the box's
 * general one stands aside until the pointer moves off it.
 */
function borrowTitles(textarea, layer, signal) {
  const ownTitle = textarea.getAttribute("title");
  const show = (tip) => {
    document.body.classList.toggle("wpe-own-tip", tip !== null && tip !== ownTitle);
    if (tip === null) textarea.removeAttribute("title");
    else if (textarea.getAttribute("title") !== tip) textarea.setAttribute("title", tip);
  };
  const giveBack = () => show(ownTitle);
  textarea.addEventListener("mousemove", (e) => show(titleUnder(layer, e) ?? ownTitle), { signal });
  textarea.addEventListener("mouseleave", giveBack, { signal });
  return giveBack;
}

/** Put the colouring layer behind a textarea and return the controls of the box. */
function layUnder(textarea, holder) {
  // Everything hung on the textarea goes with detach(), so the setting can
  // switch the editor on and off without doubling any of it up.
  const wiring = new AbortController();
  const { signal } = wiring;

  const layer = document.createElement("div");
  layer.className = "wpe-hl";
  layer.setAttribute("aria-hidden", "true");
  holder.insertBefore(layer, textarea);
  // Read the ink colour before hiding it, or the caret inherits the
  // transparency and there is nothing left to show where you are typing.
  const ink = getComputedStyle(textarea).color;
  textarea.classList.add("wpe-live", "is-lit");
  textarea.style.caretColor = ink;

  const syncScroll = () => {
    if (layer.scrollTop !== textarea.scrollTop) layer.scrollTop = textarea.scrollTop;
    if (layer.scrollLeft !== textarea.scrollLeft) layer.scrollLeft = textarea.scrollLeft;
  };

  // Everything is read before anything is written. Reading a size after
  // writing a style lays out the half-written layer, and it used to be laid
  // out with its right padding still missing the scrollbar gutter: a line that
  // only wraps because of the scrollbar then fitted, the layer came out a line
  // short, and the browser clamped its scroll to suit. The timers run this
  // every half second, so a prompt scrolled to the bottom jumped a line and
  // back in time with the caret.
  let seenClientWidth = -1;
  const measure = () => {
    const look = layerLook(textarea);
    seenClientWidth = textarea.clientWidth;
    for (const [prop, value] of Object.entries(look)) {
      if (layer.style[prop] !== value) layer.style[prop] = value;
    }
    // A change of width rewraps the layer, which can clamp its scroll.
    syncScroll();
  };

  // Rewriting innerHTML with identical markup still costs a reflow and can be
  // seen as a flicker, and the timer calls this every second regardless.
  let painted = null;
  const paint = () => {
    const html = highlight(textarea.value || "", marks);
    if (html !== painted) {
      painted = html;
      layer.innerHTML = html;
    }
    syncScroll();
  };
  const { marks, setters } = boxMarks(paint);

  // A textarea scrolls itself to follow the caret, at moments no event
  // reliably reports: focus, typing, selection and IME all do it. Rather than
  // guess, the two are compared on a timer as well as on scroll. Two integer
  // reads ten times a second cost nothing and cannot drift for longer than
  // that, whatever the browser does.
  for (const event of ["scroll", "input", "keyup", "click", "select", "focus", "blur"]) {
    textarea.addEventListener(event, syncScroll, { signal });
  }
  // One timer does both jobs. ResizeObserver would be the obvious way to catch
  // a resize, but it only delivers while the page is rendering, so a node
  // resized in a background tab comes back with the layer still at its old
  // size. Comparing two integers ten times a second always works.
  let tick = 0;
  const ticker = setInterval(() => {
    syncScroll();
    // A scrollbar coming or going changes the width the text wraps in without
    // changing the box, so that is compared as well.
    const resized =
      layer.offsetWidth !== textarea.offsetWidth ||
      layer.offsetHeight !== textarea.offsetHeight ||
      textarea.clientWidth !== seenClientWidth;
    // Once a second regardless, so a theme change is picked up too - those
    // alter the font without altering the size.
    if (resized || ++tick % 10 === 0) {
      measure();
      paint();
    }
  }, 100);

  const giveTitleBack = borrowTitles(textarea, layer, signal);
  measure();

  return {
    layer,
    signal,
    paint,
    measure,
    ...setters,
    detach: () => {
      wiring.abort();
      clearInterval(ticker);
      layer.remove();
      giveTitleBack();
      textarea.classList.remove("wpe-live", "is-lit");
      delete textarea._wpeControls;
    },
  };
}

function layEditor(textarea, holder, folding) {
  if (!codeEditorEnabled()) return null;
  try {
    return mountCodeEditor(textarea, holder, folding);
  } catch (error) {
    console.warn("[WarpPipe] This prompt box falls back to a plain text box.", error);
    return null;
  }
}

/** Dress ComfyUI's own textarea as a prompt box, and return the box's controls.
 *
 * The widget is rendered by a Vue component, so the textarea can be replaced
 * at any time; the caller re-runs this when that happens. Nothing here changes
 * the value, which keeps serialising through ComfyUI as before.
 *
 * `folding` is { keys(), save(keys, undoable) }, which only the code editor uses.
 */
export function light(textarea, folding) {
  const holder = textarea.parentElement;
  if (!holder) return null;
  textarea._wpeControls ??= layEditor(textarea, holder, folding) ?? layUnder(textarea, holder);
  return textarea._wpeControls;
}
