// The before/after compare widget shared by Warp Send and Warp Compare.
//
// It is a DOM widget, so the same element shows on the classic canvas (the
// frontend lays it over the node) and in Vue nodes (mounted inside the node).
// The right image lies under the left one: each shows on its own side of the
// split, the split follows the pointer, and a bar steps through the pairs. A
// live frame covers the pairs until it is cleared.
//
// No app or api import: the helpers at the top run under node for the tests,
// and the DOM is only touched when a widget is added.

export const NO_RESULT = "no result yet";
export const WIDGET_TYPE = "warp-compare";
export const MIN_HEIGHT = 240;
export const DEFAULT_LABELS = ["before", "after"];

const BAR_H = 24;
const ARROW_W = 32;
const BG = "#111";

/** Image refs from an `executed` output list; anything without a filename is dropped. */
export function imageRefs(list) {
  return (Array.isArray(list) ? list : [])
    .filter((ref) => ref && typeof ref.filename === "string")
    .map((ref) => ({
      filename: ref.filename,
      subfolder: ref.subfolder ?? "",
      type: ref.type ?? "temp",
    }));
}

/** The /view path for an image ref, before the api base is put in front. */
export function viewPath(ref) {
  const params = new URLSearchParams({
    filename: ref.filename,
    subfolder: ref.subfolder ?? "",
    type: ref.type ?? "temp",
  });
  return `/view?${params}`;
}

/** The [left, right] side labels; anything that is not a non-empty string falls back to the default. */
export function sideLabels(labels) {
  const pick = (i) =>
    typeof labels?.[i] === "string" && labels[i] !== "" ? labels[i] : DEFAULT_LABELS[i];
  return [pick(0), pick(1)];
}

/** How many pairs there are: a side that is shorter has nothing for the rest. */
export function pairCount(a, b) {
  return Math.max(a?.length ?? 0, b?.length ?? 0);
}

/** One pair's images. With only one side there is nothing to compare: it is shown whole. */
export function pairAt(a, b, index) {
  const left = a?.[index] ?? null;
  const right = b?.[index] ?? null;
  return { left, right, single: !left !== !right };
}

/** The pair after stepping by `step`, wrapping around; 0 when there is none. */
export function stepPair(index, step, count) {
  if (!(count > 0)) return 0;
  return (((index + step) % count) + count) % count;
}

/** Where the split sits, 0..1, for a pointer at `x` over a box from `left`, `width` wide. */
export function splitAt(x, left, width) {
  if (!(width > 0)) return 0.5;
  return Math.min(1, Math.max(0, (x - left) / width));
}

/** The label shown in the bar, "i/n" counted from 1. */
export function counterText(index, count) {
  return count > 0 ? `${index + 1}/${count}` : "0/0";
}

// --- DOM -------------------------------------------------------------------------

function el(tag, style = {}, text) {
  const node = document.createElement(tag);
  Object.assign(node.style, style);
  if (text != null) node.textContent = text;
  return node;
}

const FILL = { position: "absolute", inset: "0", width: "100%", height: "100%" };
const IMAGE = { ...FILL, objectFit: "contain", pointerEvents: "none", display: "none" };

function cornerLabel(text, side) {
  return el(
    "div",
    {
      position: "absolute",
      top: "4px",
      [side]: "4px",
      padding: "0 6px",
      height: "18px",
      lineHeight: "18px",
      borderRadius: "3px",
      textAlign: "center",
      font: "12px sans-serif",
      color: "#fff",
      background: "rgba(0,0,0,0.55)",
      pointerEvents: "none",
      display: "none",
    },
    text
  );
}

function arrowButton(text, title) {
  const button = el(
    "button",
    {
      width: `${ARROW_W}px`,
      height: `${BAR_H - 6}px`,
      padding: "0",
      border: "none",
      borderRadius: "3px",
      background: "#2a2a2a",
      color: "#ddd",
      font: "14px sans-serif",
      cursor: "pointer",
    },
    text
  );
  button.type = "button";
  button.title = title;
  return button;
}

/**
 * On the classic canvas the element floats over the canvas, so the wheel
 * (zoom) and the middle button (pan) are handed on to it. A Vue node handles
 * those itself, so nothing is forwarded there.
 */
export function forwardToCanvas(element, getCanvas) {
  /** The canvas an event is handed on to, or null when it is left alone. */
  const target = () => (element.closest(".dom-widget") ? getCanvas() : null);
  element.addEventListener(
    "wheel",
    (event) => {
      const canvas = target();
      if (!canvas) return;
      event.preventDefault();
      canvas.dispatchEvent(new WheelEvent(event.type, event));
    },
    { passive: false }
  );
  for (const type of ["pointerdown", "pointermove", "pointerup"]) {
    element.addEventListener(type, (event) => {
      const middle = type === "pointerdown" ? event.button === 1 : (event.buttons & 4) !== 0;
      const canvas = middle ? target() : null;
      if (!canvas) return;
      event.preventDefault();
      event.stopPropagation();
      canvas.dispatchEvent(new PointerEvent(event.type, event));
    });
  }
}

/** One side: its image, and its label in that corner. */
function makeSide(text, corner) {
  const img = el("img", IMAGE);
  img.alt = text;
  img.draggable = false;
  return { img, label: cornerLabel(text, corner) };
}

/** Where the images lie: both sides, the split line, the live frame and the words for no result. */
function makeStage([leftText, rightText]) {
  const stage = el("div", {
    position: "relative",
    flex: "1 1 auto",
    minHeight: "0",
    overflow: "hidden",
  });
  const left = makeSide(leftText, "left");
  const right = makeSide(rightText, "right");
  const line = el("div", {
    position: "absolute",
    top: "0",
    bottom: "0",
    width: "1px",
    background: "#fff",
    pointerEvents: "none",
    display: "none",
  });
  const live = el("canvas", { ...FILL, objectFit: "contain", display: "none" });
  const placeholder = el(
    "div",
    {
      ...FILL,
      display: "flex",
      alignItems: "center",
      justifyContent: "center",
      color: "#888",
      pointerEvents: "none",
    },
    NO_RESULT
  );
  stage.append(right.img, left.img, line, left.label, right.label, live, placeholder);
  return { stage, left, right, line, live, placeholder };
}

/** The bar that steps through the pairs. */
function makeBar() {
  const bar = el("div", {
    display: "none",
    flex: `0 0 ${BAR_H}px`,
    alignItems: "center",
    justifyContent: "space-between",
    padding: "0 2px",
  });
  const prev = arrowButton("◀", "previous pair");
  const next = arrowButton("▶", "next pair");
  const counter = el("span", { color: "#ddd" });
  bar.append(prev, counter, next);
  return { bar, prev, next, counter };
}

const NO_PAIR = { left: null, right: null, single: false };

/**
 * Add the compare widget to `node` as `name`.
 *
 * `labels` is [left, right] (default ["before", "after"]). `apiURL` turns a
 * /view path into a URL (pass `api.apiURL`), and `getCanvas` returns the canvas
 * element events are forwarded to.
 */
export function addCompareWidget(node, name, { labels, apiURL, getCanvas }) {
  const root = el("div", {
    display: "flex",
    flexDirection: "column",
    width: "100%",
    height: "100%",
    minHeight: `${MIN_HEIGHT}px`,
    boxSizing: "border-box",
    background: BG,
    borderRadius: "4px",
    overflow: "hidden",
    userSelect: "none",
    color: "#ddd",
    font: "14px sans-serif",
  });
  root.className = "warppipe-compare";
  const { stage, left, right, line, live, placeholder } = makeStage(sideLabels(labels));
  const { bar, prev, next, counter } = makeBar();
  root.append(stage, bar);

  const state = { a: [], b: [], index: 0, split: 0.5, live: false, single: false };
  // The images that failed to load (the temp files are gone after a ComfyUI restart).
  const failed = new Set();

  function renderSplit() {
    if (state.single) {
      left.img.style.clipPath = right.img.style.clipPath = "none";
      return;
    }
    const pct = state.split * 100;
    left.img.style.clipPath = `inset(0 ${100 - pct}% 0 0)`;
    right.img.style.clipPath = `inset(0 0 0 ${pct}%)`;
    line.style.left = `calc(${pct}% - 0.5px)`;
  }

  /** Show a side's image with its label, or neither; says which. */
  function showSide({ img, label }, ref) {
    const src = ref && apiURL(viewPath(ref));
    if (!src) img.removeAttribute("src");
    else if (img.getAttribute("src") !== src) img.src = src;
    const shown = !!src && !failed.has(img.src);
    img.style.display = label.style.display = shown ? "block" : "none";
    return shown;
  }

  function renderBar(count, shown) {
    bar.style.display = shown ? "flex" : "none";
    counter.textContent = counterText(state.index, count);
    for (const button of [prev, next]) {
      button.disabled = count < 2;
      button.style.opacity = count < 2 ? "0.4" : "1";
    }
  }

  function render() {
    const count = pairCount(state.a, state.b);
    const showPairs = !state.live && count > 0;
    const pair = showPairs ? pairAt(state.a, state.b, state.index) : NO_PAIR;
    state.single = pair.single;

    const leftShown = showSide(left, pair.left);
    const rightShown = showSide(right, pair.right);
    const any = leftShown || rightShown;
    live.style.display = state.live ? "block" : "none";
    line.style.display = any && !pair.single ? "block" : "none";
    placeholder.style.display = state.live || any ? "none" : "flex";
    renderBar(count, showPairs);
    renderSplit();
  }

  for (const { img } of [left, right]) {
    img.addEventListener("load", () => {
      failed.delete(img.src);
      render();
    });
    img.addEventListener("error", () => {
      if (img.getAttribute("src")) failed.add(img.src);
      render();
    });
  }

  stage.addEventListener("pointermove", (event) => {
    const box = stage.getBoundingClientRect();
    state.split = splitAt(event.clientX, box.left, box.width);
    renderSplit();
  });
  stage.addEventListener("pointerleave", () => {
    state.split = 0.5;
    renderSplit();
  });

  for (const [button, by] of [
    [prev, -1],
    [next, 1],
  ]) {
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      state.index = stepPair(state.index, by, pairCount(state.a, state.b));
      render();
    });
  }

  forwardToCanvas(root, getCanvas);

  const widget = node.addDOMWidget(name, WIDGET_TYPE, root, {
    serialize: false,
    hideOnZoom: true,
    // No maximum: the widget takes whatever height the node has left.
    getMinHeight: () => MIN_HEIGHT,
  });
  widget.serialize = false;

  render();
  return {
    /** Show these pairs from the first: `a` on the left, `b` on the right; a pair with one side shows it whole. */
    setPairs(a, b) {
      state.a = imageRefs(a);
      state.b = imageRefs(b);
      state.index = 0;
      render();
    },
    /** Draw `bitmap` over the pairs until it is called with null. */
    setLive(bitmap) {
      const w = bitmap?.width ?? 0;
      const h = bitmap?.height ?? 0;
      state.live = w > 0 && h > 0;
      if (state.live) {
        if (live.width !== w) live.width = w;
        if (live.height !== h) live.height = h;
        live.getContext("2d")?.drawImage(bitmap, 0, 0, w, h);
      }
      render();
    },
  };
}
