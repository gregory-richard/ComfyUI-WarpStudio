// The graph beside the Prompt Writer's cards: a dot per version, and a line to
// each version made from it.

import { KIND_HAND, KIND_NODE, historyLayout, pathTo, versionOf } from "./prompt_chats.js";
import { HEAD_LINE } from "./prompt_writer_styles.js";

/** The entry of what is not a version yet: a write in progress, a question or a failure. */
export const NEXT = "next";

const LANE = 14;
// The first lane's centre, from the left edge of the lanes.
const GRAPH_EDGE = 8;
// The column of fold controls, left of the lanes.
const FOLD_COLUMN = 20;
const CONVO_WIDTH = 780;
const SVG_NS = "http://www.w3.org/2000/svg";

export function svgEl(tag, attrs = {}) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  return node;
}

/**
 * Draws it, measured from where the cards' first lines are now: a dot per
 * version (filled: written, hollow: by hand, square: from the node), a line to
 * each version made from it, and the next request's version and its path back
 * to the start in the accent colour. A press on a dot goes to `onPick`.
 * Returns the width it took, left of the cards.
 */
export function drawGraph({ chat, entries, history, svg }, chosen, onPick) {
  const layout = historyLayout(entries);
  // The fold controls get a column of their own, left of the lanes.
  const folds = entries.some((e) => e.toggle) ? FOLD_COLUMN : 0;
  const width = folds + GRAPH_EDGE * 2 + Math.max(0, layout.lanes - 1) * LANE;
  const gutter = width + 6;
  history.style.paddingLeft = `${gutter}px`;
  history.style.maxWidth = `${CONVO_WIDTH + gutter}px`;
  const box = history.getBoundingClientRect();
  // At the middle of a card's first line, which an open card's request may run past.
  const ys = entries.map(({ card }) => {
    const rect = (card.querySelector(".wpw-card-head") ?? card).getBoundingClientRect();
    return rect.top - box.top + Math.min(rect.height / 2, HEAD_LINE / 2);
  });
  entries.forEach(({ toggle }, i) => {
    if (toggle) toggle.style.top = `${ys[i] - 8}px`;
  });
  svg.setAttribute("width", String(width));
  svg.setAttribute("height", String(box.height));

  const path = pathTo(chat, chosen);
  const points = layout.rows.map((row, i) => ({
    x: folds + GRAPH_EDGE + row.lane * LANE,
    y: ys[i],
  }));
  const edges = [];
  const dots = layout.rows.map((row, i) => {
    const kind = entries[i].kind;
    const mark = kind === NEXT ? " is-next" : path.has(row.id) ? " is-path" : "";
    if (row.parentRow != null) edges.push(edgeOf(points[row.parentRow], points[i], mark));
    const dot = dotOf(kind, points[i], mark);
    const version = kind === NEXT ? null : versionOf(chat, row.id);
    return version ? pickOf(version, dot, points[i], row.id === chosen, onPick) : dot;
  });
  svg.replaceChildren(...edges, ...dots);
  return gutter;
}

function edgeOf(from, to, mark) {
  const start = `M${from.x} ${from.y}`;
  const bend = from.x === to.x ? "" : `Q${to.x} ${from.y} ${to.x} ${from.y + LANE}`;
  return svgEl("path", { class: `wpw-edge${mark}`, d: `${start}${bend}V${to.y}` });
}

function dotOf(kind, { x, y }, mark) {
  const cls = `wpw-node${mark}${kind === KIND_HAND ? " is-hand" : ""}`;
  return kind === KIND_NODE
    ? svgEl("rect", { class: cls, x: x - 4, y: y - 4, width: 8, height: 8, rx: 1.5 })
    : svgEl("circle", { class: cls, cx: x, cy: y, r: 4.5 });
}

/** A version's dot chooses it as the input of the next request; the chosen one has a ring. */
function pickOf(version, dot, { x, y }, isChosen, onPick) {
  const tip = svgEl("title");
  tip.textContent = isChosen
    ? `v${version.n} is the input: your next request edits it`
    : `Use v${version.n} as the input of your next request`;
  const pick = svgEl("g", { class: `wpw-pick${isChosen ? " is-chosen" : ""}` });
  pick.append(
    tip,
    svgEl("circle", { class: "wpw-ring", cx: x, cy: y, r: 8 }),
    dot,
    svgEl("circle", { class: "wpw-hit", cx: x, cy: y, r: 10 })
  );
  pick.addEventListener("click", () => onPick(version));
  return pick;
}
