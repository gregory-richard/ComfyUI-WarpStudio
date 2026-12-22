// A prompt box as a code editor, so //// sections fold while you type.
//
// CodeMirror is laid over ComfyUI's textarea and the textarea stays where it
// was, hidden but still laid out. It remains the truth: every edit is written
// back to it the moment it happens, with the same `input` a keystroke fires, so
// ComfyUI, Vue and everything else go on saving and queueing from it and none
// of them know the difference. A write from any of them comes back the other
// way, through the setter hooked below.
//
// Hidden rather than removed is also what keeps the box's size honest: its
// offsets, its scrollHeight and its padding are still there to be asked.

import { app } from "../../scripts/app.js";
import {
  BoxFacade,
  TextSync,
  diffText,
  foldPlan,
  foldedKeysOf,
  keyBelongsToEditor,
  sameKeys,
  sectionAtLine,
  sectionFoldRange,
} from "./editor_core.js";
import { foldLabelParts, parseSections } from "./fold.js";
import { boxLook, boxMarks, pickStyles, spanClass, tokenise } from "./prompt_colours.js";

export const CODE_EDITOR_SETTING = "WarpStudio.CodeEditor";

let cm = null;

const warnFallback = (why, error) =>
  console.warn(`[WarpPipe] Prompt boxes fall back to plain text boxes: ${why}.`, error);

/**
 * Load the bundle, once, before any node exists. It is imported here rather
 * than at the top of a module so that a bundle which will not load costs the
 * boxes their folding and not the whole of the prompt UI.
 */
export async function loadCodeEditor() {
  try {
    cm = await import("./vendor/codemirror.js");
  } catch (error) {
    warnFallback("the CodeMirror bundle did not load", error);
  }
}

function setting(id, otherwise) {
  return (
    app.extensionManager?.setting?.get?.(id) ?? app.ui?.settings?.getSettingValue?.(id) ?? otherwise
  );
}

/** May a box be an editor at all: the setting is on and the bundle loaded. */
export function codeEditorEnabled() {
  return cm !== null && setting(CODE_EDITOR_SETTING, true) !== false;
}

/** How far Ctrl+Up and Ctrl+Down move a weight, as set in ComfyUI. */
export function emphasisStep() {
  return parseFloat(setting("Comfy.EditAttention.Delta", 0.05)) || 0.05;
}

const SCROLLBAR_STYLES = ["scrollbarGutter", "scrollbarWidth", "scrollbarColor"];

// The box's own look, as ComfyUI sets it: measure() puts the numbers on the
// host, and the editor only has to stop adding opinions of its own.
const THEME = {
  "&": { height: "100%", color: "inherit", backgroundColor: "transparent", fontSize: "inherit" },
  "&.cm-focused": { outline: "none" },
  ".cm-scroller": {
    fontFamily: "inherit",
    lineHeight: "inherit",
    overflow: "auto",
    cursor: "text",
  },
  ".cm-content": {
    padding: "var(--wpc-pad-top) var(--wpc-pad-right) var(--wpc-pad-bottom) var(--wpc-pad-left)",
    caretColor: "var(--input-text, #dcdcdc)",
    fontFamily: "inherit",
  },
  ".cm-line": { padding: "0" },
  ".cm-placeholder": { color: "#8a8f98" },
  "& ::selection": { backgroundColor: "rgba(78,200,232,0.28)" },
  // No room at all in a box without sections, so its text sits where it did.
  ".cm-gutters": {
    display: "none",
    backgroundColor: "transparent",
    border: "none",
    color: "#9aa3b0",
  },
  "&.wpc-sections .cm-gutters": { display: "flex" },
  ".cm-foldGutter": { width: "13px" },
  ".cm-foldGutter .cm-gutterElement": { padding: "0", textAlign: "center" },
  ".cm-foldGutter span": { padding: "0", cursor: "pointer" },
  ".cm-foldGutter span:hover": { color: "#4ec8e8" },
  ".cm-foldPlaceholder": {
    background: "none",
    border: "none",
    margin: "0 0 0 0.6em",
    padding: "0",
    color: "#767e8b",
    cursor: "pointer",
  },
  ".cm-foldPlaceholder:hover": { color: "#4ec8e8" },
  ".wpc-fold-cell": { display: "inline-block", fontVariantNumeric: "tabular-nums" },
};

// The pieces every editor shares, made once the bundle is there.
let parts = null;
function sharedParts() {
  if (parts) return parts;

  /** On a transaction that is not the reader's doing, so nothing answers it. */
  const External = cm.Annotation.define();
  /** Colours, ghost text or links changed, and only those. */
  const repaint = cm.StateEffect.define();

  /** The grey suggestion: drawn, never typed, and not part of the text. */
  class Ghost extends cm.WidgetType {
    constructor(text, hint) {
      super();
      this.text = text;
      this.hint = hint;
    }
    eq(other) {
      return other.text === this.text && other.hint === this.hint;
    }
    toDOM() {
      const ghost = document.createElement("span");
      ghost.className = "wpe-ghost";
      ghost.textContent = this.text;
      const key = document.createElement("span");
      key.className = "wpe-ghost-key";
      key.textContent = this.hint;
      ghost.appendChild(key);
      return ghost;
    }
  }

  // The keys of a textarea and no more. CodeMirror's default set also takes
  // Ctrl+Enter, which queues the prompt here, and a dozen others ComfyUI has
  // uses for. Enter does not indent: this is prose.
  const keys = cm.keymap.of([
    ...cm.standardKeymap.filter((binding) => binding.key !== "Enter"),
    { key: "Enter", run: cm.insertNewline, shift: cm.insertNewline },
    { key: "Mod-z", run: cm.undo, preventDefault: true },
    { key: "Mod-y", run: cm.redo, preventDefault: true },
    { key: "Mod-Shift-z", run: cm.redo, preventDefault: true, stopPropagation: true },
  ]);

  parts = {
    External,
    repaint,
    Ghost,
    theme: cm.EditorView.theme(THEME),
    keys,
    headLine: cm.Decoration.line({ class: "wpc-head" }),
    // What an edit made by one of the keys or buttons here carries: a step of undo of its own.
    verb: {
      annotations: [cm.isolateHistory.of("full"), cm.Transaction.userEvent.of("input.verb")],
    },
  };
  return parts;
}

/** Change an editor without it counting as the reader's doing. */
const dispatchExternal = (view, spec) =>
  view.dispatch({ ...spec, annotations: parts.External.of(true) });

const hasEffect = (update, type) =>
  update.transactions.some((tr) => tr.effects.some((e) => e.is(type)));

// ComfyUI blurs a textarea on any press outside it, which never reaches an
// editor. One listener answers for all of them.
const open = new Set();
let listeningOutside = false;
function blurOnOutsidePress() {
  if (listeningOutside) return;
  listeningOutside = true;
  document.addEventListener("mousedown", (e) => {
    for (const editor of open) {
      // The path, not the target: pressing a tag can re-render the very span pressed.
      if (editor.facade.hasFocus() && !e.composedPath().includes(editor.host)) {
        editor.facade.blur();
      }
    }
  });
}

// --- sections and folds ------------------------------------------------------

// Asked for on every line the gutter draws, and the document object only
// changes when the text does.
const parsed = new WeakMap();
function sectionsOf(doc) {
  if (!parsed.has(doc)) parsed.set(doc, parseSections(doc.toString()).sections);
  return parsed.get(doc);
}

const PLACEHOLDER_GAP = 10;
const UNIT_WIDTH = 5; // "LoRAs" and "lines"

/** Numbers right-aligned and units left-aligned, in columns that fit any font. */
function fillPlaceholder(element, label) {
  const signature = label ? JSON.stringify(label) : "";
  if (element.dataset.parts === signature) return;
  element.dataset.parts = signature;
  if (!label) {
    element.textContent = "···";
    return;
  }
  const cell = (text, width, align) => {
    const span = document.createElement("span");
    span.className = "wpc-fold-cell";
    span.style.width = `${width}ch`;
    span.style.textAlign = align;
    span.textContent = String(text);
    return span;
  };
  const children = [
    "··· ",
    cell(label.count, label.countWidth, "right"),
    " ",
    cell(label.unit, UNIT_WIDTH, "left"),
  ];
  if (label.active !== null) {
    children.push(" · ", cell(label.active, label.activeWidth, "right"), " active");
  }
  element.replaceChildren(...children);
}

function foldedRanges(state) {
  const ranges = [];
  cm.foldedRanges(state).between(0, state.doc.length, (from, to) => {
    ranges.push({ from, to });
  });
  return ranges;
}

/**
 * Keeps what is folded in an editor and what is saved with the node the same.
 * `folding` is { keys(), save(keys, undoable) }.
 */
class SavedFolds {
  #seen = "";

  constructor(folding) {
    this.folding = folding;
  }

  /** Make what is folded on screen match what is saved. */
  apply(view) {
    const saved = this.folding.keys();
    this.#seen = saved.join("\n");
    const { doc } = view.state;
    const { fold, unfold } = foldPlan(sectionsOf(doc), saved, foldedRanges(view.state));
    if (!fold.length && !unfold.length) return;
    dispatchExternal(view, {
      effects: [
        ...unfold.map((range) => cm.unfoldEffect.of(range)),
        ...fold.map((range) => cm.foldEffect.of(range)),
      ],
    });
  }

  /** The same, unless it is what was last put on screen or written from there. */
  applyChanged(view) {
    if (this.folding.keys().join("\n") !== this.#seen) this.apply(view);
  }

  /** Write what is folded on screen back to the node. */
  save(state, undoable) {
    const now = foldedKeysOf(sectionsOf(state.doc), foldedRanges(state));
    if (sameKeys(now, this.folding.keys())) return;
    this.#seen = now.join("\n");
    this.folding.save(now, undoable);
  }
}

// Names the measure request below: a view keeps one of each.
const PLACEHOLDERS = {};

/** A folded section keeps saying what it holds as the text changes, and the
 *  folded sections of a box line up in one column after the longest header. */
function refreshPlaceholders(view) {
  view.requestMeasure({
    key: PLACEHOLDERS,
    read: () => {
      const sections = sectionsOf(view.state.doc);
      return [...view.contentDOM.querySelectorAll(".cm-foldPlaceholder")].map((element) => {
        const at = view.posAtDOM(element);
        const margin = parseFloat(getComputedStyle(element).marginLeft) || 0;
        return {
          element,
          label: labelAt(sections, at),
          left: element.offsetLeft - margin,
        };
      });
    },
    write: (items) => {
      const column = Math.max(...items.map((item) => item.left));
      for (const { element, label, left } of items) {
        if (label) fillPlaceholder(element, label);
        const margin = `${column - left + PLACEHOLDER_GAP}px`;
        if (element.style.marginLeft !== margin) element.style.marginLeft = margin;
      }
    },
  });
}

/** What the placeholder of the section whose header ends here says; null for no section. */
function labelAt(sections, at) {
  const section = sections.find((item) => item.headerEnd === at);
  return section ? foldLabelParts(section, sections) : null;
}

/** The folding of //// sections, with its arrows and placeholders. */
const foldExtensions = () => [
  cm.codeFolding({
    preparePlaceholder: (state, range) => labelAt(sectionsOf(state.doc), range.from),
    placeholderDOM: (_view, onclick, label) => {
      const dots = document.createElement("span");
      dots.className = "cm-foldPlaceholder";
      fillPlaceholder(dots, label);
      dots.title = "Unfold";
      dots.onclick = onclick;
      return dots;
    },
  }),
  cm.foldGutter({ openText: "▾", closedText: "▸" }),
  cm.foldService.of((state, lineStart) =>
    sectionFoldRange(sectionAtLine(sectionsOf(state.doc), lineStart))
  ),
  // A caret left inside a section as it folds would be typing into nothing.
  cm.EditorState.transactionFilter.of((tr) => {
    if (tr.annotation(parts.External)) return tr;
    const head = tr.newSelection.main.head;
    const over = tr.effects.find(
      (e) => e.is(cm.foldEffect) && head > e.value.from && head <= e.value.to
    );
    return over ? [tr, { selection: { anchor: over.value.from }, sequential: true }] : tr;
  }),
  cm.EditorView.editorAttributes.of((editor) =>
    sectionsOf(editor.state.doc).length ? { class: "wpc-sections" } : null
  ),
];

// --- colouring ---------------------------------------------------------------

/** The colours of one editor, as decorations; `marks` is what boxMarks() holds. */
class Colours {
  #spans = [];
  #made = {}; // what the spans were made from
  #shown = "";

  constructor(marks) {
    this.marks = marks;
  }

  /** The spans of this text, made again when it or its vocabulary is another. */
  #tokenise(doc) {
    const { status, triggers } = this.marks;
    const made = this.#made;
    if (made.doc === doc && made.status === status && made.triggers === triggers) return;
    this.#spans = tokenise(doc.toString(), status, triggers);
    this.#made = { doc, status, triggers };
  }

  /** Everything the decorations are made from, to tell when they would differ. */
  #signature() {
    const { ghost, linked } = this.marks;
    const spans = this.#spans.map(
      (span) => `${span.start}:${span.end}:${spanClass(span, linked)}:${span.title ?? ""}`
    );
    return [ghost ? `${ghost.at}:${ghost.text}:${ghost.hint}` : "", ...spans].join("|");
  }

  /** Would this text look other than it was last drawn? */
  isStale(doc) {
    this.#tokenise(doc);
    return this.#signature() !== this.#shown;
  }

  decorations(doc) {
    this.#tokenise(doc);
    this.#shown = this.#signature();
    const { ghost, linked } = this.marks;
    const items = this.#spans.map((span) =>
      cm.Decoration.mark({
        class: spanClass(span, linked),
        attributes: span.title ? { title: span.title } : undefined,
      }).range(span.start, span.end)
    );
    for (const section of sectionsOf(doc)) items.push(parts.headLine.range(section.headerStart));
    if (ghost) {
      const at = Math.max(0, Math.min(doc.length, ghost.at));
      const widget = new parts.Ghost(ghost.text, ghost.hint || "");
      items.push(cm.Decoration.widget({ widget, side: 1 }).range(at));
    }
    return cm.Decoration.set(items, true);
  }

  /** The extension that draws them. */
  plugin() {
    const colours = this;
    return cm.ViewPlugin.fromClass(
      class {
        constructor({ state }) {
          this.decorations = colours.decorations(state.doc);
        }
        update(update) {
          if (update.docChanged || hasEffect(update, parts.repaint)) {
            this.decorations = colours.decorations(update.state.doc);
          }
        }
      },
      { decorations: (plugin) => plugin.decorations }
    );
  }
}

// --- what the textarea used to catch -----------------------------------------

const onClassic = (host) => !!host.closest(".dom-widget");

/** The keys and the clipboard: a text field's own are kept from ComfyUI. */
function keepTyping(host) {
  for (const type of ["keydown", "keypress", "keyup"]) {
    host.addEventListener(type, (e) => {
      if (keyBelongsToEditor(e)) e.stopPropagation();
    });
  }
  // A paste the page also took for itself would add nodes to the canvas.
  for (const type of ["copy", "cut", "paste"]) {
    host.addEventListener(type, (e) => e.stopPropagation());
  }
}

const POINTER_HANDLERS = {
  pointerdown: "processMouseDown",
  pointermove: "processMouseMove",
  pointerup: "processMouseUp",
};

function keepPresses(host, facade) {
  // A click on an arrow is not a click into the text.
  host.addEventListener("mousedown", (e) => {
    if (e.target.closest?.(".cm-gutters")) e.preventDefault();
  });

  // The node would take a press for a drag and the canvas for a pan. The middle
  // button is the exception, handed on as ComfyUI's own textarea hands it on.
  for (const [type, handler] of Object.entries(POINTER_HANDLERS)) {
    host.addEventListener(type, (e) => {
      const middle = type === "pointermove" ? (e.buttons & 4) !== 0 : e.button === 1;
      if (middle && onClassic(host)) app.canvas?.[handler]?.(e);
      else e.stopPropagation();
    });
  }
  host.addEventListener("dblclick", (e) => e.stopPropagation());

  // Nodes 2.0 keeps a right-click on a box being typed in for the browser's
  // menu and gives the node's menu otherwise.
  host.addEventListener("contextmenu", (e) => {
    if (onClassic(host) || facade.hasFocus()) e.stopPropagation();
    else e.preventDefault();
  });
}

/** Is this turn of the wheel a zoom or a pan of the canvas rather than a scroll of the text? */
function wheelIsForCanvas(e, classic) {
  if (e.ctrlKey || e.metaKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) return true;
  return (
    classic &&
    setting("LiteGraph.Pointer.TrackpadGestures", false) &&
    (Math.abs(e.deltaX) > 0 || Math.abs(e.deltaY) < 50)
  );
}

/** The same choices ComfyUI's own textarea makes. Nodes 2.0 only needs telling
 *  when to keep it: anything let through bubbles to the node, which decides. */
function shareWheel(host, scroller) {
  const onWheel = (e) => {
    const classic = onClassic(host);
    if (!wheelIsForCanvas(e, classic) && scroller.scrollHeight > scroller.clientHeight) {
      e.stopPropagation();
    } else if (classic) {
      e.preventDefault();
      e.stopPropagation();
      app.canvas?.processMouseWheel?.(e);
    }
  };
  host.addEventListener("wheel", onWheel, { passive: false });
}

/** Nodes 2.0 puts the widget's own tooltip over the whole box. Over a word with
 *  something particular to say, that one stands aside. */
function yieldTooltip(host) {
  host.addEventListener("mousemove", (e) => {
    const titled = e.target.closest?.(".cm-content [title]");
    document.body.classList.toggle("wpe-own-tip", !!titled);
  });
  host.addEventListener("mouseleave", () => document.body.classList.remove("wpe-own-tip"));
}

// --- lying on the textarea ------------------------------------------------------

const isLocked = (textarea) => textarea.readOnly || textarea.disabled;

/** Keeps an editor looking and measuring like the textarea it hides. */
class Fit {
  #applied = new Map();
  #bottomMargin = 0;
  #readOnly = new cm.Compartment();
  #locked;

  constructor(textarea, host) {
    this.textarea = textarea;
    this.host = host;
    this.#locked = isLocked(textarea);
  }

  extensions() {
    return [
      this.#readOnly.of(cm.EditorState.readOnly.of(this.#locked)),
      cm.EditorView.scrollMargins.of(() => ({ bottom: this.#bottomMargin })),
    ];
  }

  /** Set the styles that differ from what this last set, and say whether any did. */
  #setStyles(element, styles) {
    const changes = Object.entries(styles).filter(([prop, v]) => this.#applied.get(prop) !== v);
    for (const [prop, value] of changes) {
      this.#applied.set(prop, value);
      if (prop.startsWith("--")) element.style.setProperty(prop, value);
      else element.style[prop] = value;
    }
    return changes.length > 0;
  }

  measure(view) {
    const cs = getComputedStyle(this.textarea);
    const hostChanged = this.#setStyles(this.host, {
      ...boxLook(this.textarea, cs),
      "--wpc-pad-top": cs.paddingTop,
      "--wpc-pad-right": cs.paddingRight,
      "--wpc-pad-bottom": cs.paddingBottom,
      "--wpc-pad-left": cs.paddingLeft,
    });
    const scrollerChanged = this.#setStyles(view.scrollDOM, pickStyles(cs, SCROLLBAR_STYLES));
    this.#bottomMargin = parseFloat(cs.paddingBottom) || 0;
    // Nodes 2.0 shows a box's scrollbar only while it is hovered or focused.
    this.host.classList.toggle("is-quiet", cs.overflowY === "hidden");

    const locked = isLocked(this.textarea);
    if (locked !== this.#locked) {
      this.#locked = locked;
      dispatchExternal(view, {
        effects: this.#readOnly.reconfigure(cm.EditorState.readOnly.of(locked)),
      });
    }
    if (hostChanged || scrollerChanged) view.requestMeasure();
  }
}

// --- the editor ----------------------------------------------------------------

const NATIVE_VALUE = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value");

/** The textarea's own caret, for the editor to start at. */
function selectionOf(textarea, text) {
  const start = Math.min(textarea.selectionStart ?? text.length, text.length);
  const end = Math.min(textarea.selectionEnd ?? text.length, text.length);
  return { anchor: start, head: Math.max(start, end) };
}

/** What every editor is, whatever its text and its colours. */
const textExtensions = (textarea) => [
  cm.EditorView.lineWrapping,
  cm.EditorState.tabSize.of(parseInt(getComputedStyle(textarea).tabSize, 10) || 8),
  cm.EditorView.contentAttributes.of({ spellcheck: textarea.spellcheck ? "true" : "false" }),
  cm.EditorState.phrases.of({ "Fold line": "Fold", "Unfold line": "Unfold" }),
  parts.keys,
  parts.theme,
  textarea.placeholder ? cm.placeholder(textarea.placeholder) : [],
  // A file dropped here is ComfyUI's to open. The editor would read it as text.
  cm.Prec.highest(
    cm.EditorView.domEventHandlers({ drop: (e) => (e.dataTransfer?.files?.length ?? 0) > 0 })
  ),
];

/**
 * Lay an editor over a textarea and return the controls light() returns.
 *
 * `folding` is { keys(), save(keys, undoable) }. Throws, having put everything
 * back, if the editor cannot be made: the caller then falls back to the plain box.
 */
export function mountCodeEditor(textarea, holder, folding) {
  const { External, repaint, verb } = sharedParts();

  const host = document.createElement("div");
  host.className = "wpc-host";
  const ownTitle = textarea.getAttribute("title");
  if (ownTitle) host.title = ownTitle;

  const { marks, setters } = boxMarks(() => paint());
  const colours = new Colours(marks);
  const folds = new SavedFolds(folding);
  const fit = new Fit(textarea, host);
  const history = new cm.Compartment();
  let view = null;
  let facade = null;
  let gone = false;

  const measure = () => {
    if (!gone) fit.measure(view);
  };

  const paint = () => {
    if (gone) return;
    folds.applyChanged(view);
    // Touching the marks mid-composition can knock an IME out of it. The next
    // change of text or the next paint catches up.
    if (colours.isStale(view.state.doc) && !view.composing) {
      dispatchExternal(view, { effects: repaint.of(null) });
    }
  };

  /** Show text that came from somewhere else. It is no step of undo. */
  const show = (text) => {
    const change = diffText(view.state.doc.toString(), text);
    if (!change) return;
    const spec = {
      changes: change,
      annotations: [External.of(true), cm.Transaction.addToHistory.of(false)],
    };
    // A value assigned to a textarea leaves its caret at the end, which is
    // where Browse puts a tag into a box nobody has clicked in. A box being
    // typed in keeps the caret where the reader left it.
    if (!facade.hasFocus()) spec.selection = { anchor: text.length };
    view.dispatch(spec);
    // Old steps can no longer be trusted once text they refer to has been
    // replaced - undoing one would drop stale words into the new text - and a
    // textarea forgets its undo in the same moment. Text only added leaves
    // every step meaning what it did.
    if (change.to > change.from) {
      // Removing history and adding it again is how it is emptied.
      dispatchExternal(view, { effects: history.reconfigure([]) });
      dispatchExternal(view, { effects: history.reconfigure(cm.history()) });
    }
    folds.apply(view);
  };

  const sync = new TextSync({
    read: () => NATIVE_VALUE.get.call(textarea),
    write: (text) => NATIVE_VALUE.set.call(textarea, text),
    announce: () => textarea.dispatchEvent(new Event("input", { bubbles: true })),
    show,
  });

  const onUpdate = (update) => {
    const { docChanged, viewportChanged, geometryChanged, state } = update;
    const refolded = cm.foldedRanges(update.startState) !== cm.foldedRanges(state);
    if (docChanged || viewportChanged || geometryChanged || refolded) refreshPlaceholders(view);
    if (update.transactions.some((tr) => tr.annotation(External))) return;
    if (docChanged) sync.fromEditor(state.doc.toString());
    if (refolded) {
      const clicked = hasEffect(update, cm.foldEffect) || hasEffect(update, cm.unfoldEffect);
      folds.save(state, clicked);
    }
    // What a textarea fires for a selection; a plain caret move has keyup and click.
    if (update.selectionSet && !docChanged && !state.selection.main.empty) {
      view.contentDOM.dispatchEvent(new Event("select"));
    }
  };

  holder.insertBefore(host, textarea);
  try {
    const doc = NATIVE_VALUE.get.call(textarea);
    const extensions = [
      history.of(cm.history()),
      fit.extensions(),
      // Before the placeholder, so a suggestion in an empty box is drawn ahead of it.
      colours.plugin(),
      foldExtensions(),
      textExtensions(textarea),
      cm.EditorView.updateListener.of(onUpdate),
    ];
    view = new cm.EditorView({
      state: cm.EditorState.create({ doc, selection: selectionOf(textarea, doc), extensions }),
      parent: host,
    });
    facade = new BoxFacade({ view, textarea, verb });
    measure();
    folds.apply(view);
  } catch (error) {
    view?.destroy();
    host.remove();
    throw error;
  }

  // Everything that writes the textarea writes through here, and a write that
  // changes nothing stops at TextSync. That covers a workflow loading, a graph
  // undo, the Prompt Writer and Vue re-rendering, none of which fire an event.
  Object.defineProperty(textarea, "value", {
    configurable: true,
    enumerable: true,
    get: () => NATIVE_VALUE.get.call(textarea),
    set: (text) => {
      NATIVE_VALUE.set.call(textarea, text);
      sync.fromTextarea();
    },
  });
  const ownTabIndex = textarea.getAttribute("tabindex");
  textarea.setAttribute("tabindex", "-1");
  textarea.classList.add("wpe-src");

  // ComfyUI selects a node from its textarea's focus and click.
  view.contentDOM.addEventListener("focus", () => textarea.dispatchEvent(new Event("focus")));
  view.contentDOM.addEventListener("click", () => textarea.dispatchEvent(new MouseEvent("click")));
  keepTyping(host);
  keepPresses(host, facade);
  shareWheel(host, view.scrollDOM);
  yieldTooltip(host);

  // --- staying in step -------------------------------------------------------

  const entry = { facade, host };
  const listening = new AbortController();

  const detach = () => {
    if (gone) return;
    gone = true;
    clearInterval(ticker);
    listening.abort();
    open.delete(entry);
    view.destroy();
    host.remove();
    // Back to the prototype's own accessor; the text is already in the textarea.
    delete textarea.value;
    if (ownTabIndex === null) textarea.removeAttribute("tabindex");
    else textarea.setAttribute("tabindex", ownTabIndex);
    textarea.classList.remove("wpe-src");
    document.body.classList.remove("wpe-own-tip");
    delete textarea._wpeControls;
  };

  // The timer the plain box has always run, doing less. The setter above sees
  // writes as they happen; this is the net under it, and how a box notices a
  // resize, a textarea that has gone, or the canvas being zoomed - nothing tells
  // the editor about a transform, and a stale scale puts clicks on the wrong
  // character.
  let tick = 0;
  let seenScale = 0;
  const ticker = setInterval(() => {
    if (!textarea.isConnected) {
      detach();
      return;
    }
    sync.fromTextarea();
    const resized =
      host.offsetWidth !== textarea.offsetWidth || host.offsetHeight !== textarea.offsetHeight;
    if (resized || ++tick % 10 === 0) {
      measure();
      paint();
    }
    if (textarea.offsetWidth) {
      const scale = textarea.getBoundingClientRect().width / textarea.offsetWidth;
      if (Math.abs(scale - seenScale) > 0.001) {
        seenScale = scale;
        view.requestMeasure();
      }
    }
  }, 100);

  open.add(entry);
  blurOnOutsidePress();

  return {
    layer: host,
    input: facade,
    signal: listening.signal,
    get detached() {
      return gone;
    },
    paint,
    measure,
    ...setters,
    detach,
  };
}
