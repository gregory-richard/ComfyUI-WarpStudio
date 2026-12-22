// What a version changed in the one it was made from, as the Prompt Writer shows it.

import { KIND_HAND, rowText, versionOf } from "./prompt_chats.js";
import { el } from "./prompt_dom.js";
import { diffLines, diffStats, diffWords } from "./prompt_writer_core.js";

/**
 * version id → its last comparison; the texts say when it is out of date. The
 * line rows are worked out the first time the changes are shown. Emptied when
 * the pop-up closes.
 */
export const comparisons = new Map();

/** The version this one was made from, as a text to compare it with. */
export function versionBase(chat, version) {
  const base = versionOf(chat, version.baseId);
  return base ? { text: base.text, name: `v${base.n}` } : null;
}

export function compare(version, before) {
  const known = comparisons.get(version.id);
  if (known?.before === before && known.after === version.text) return known;
  const stats = diffStats(diffWords(before, version.text));
  const fresh = { before, after: version.text, stats, rows: null };
  comparisons.set(version.id, fresh);
  return fresh;
}

/** A closed row's line: what was asked, or for a hand edit how many words it changed. */
export function rowLine(chat, version) {
  const text = rowText(version);
  const base = version.kind === KIND_HAND ? versionBase(chat, version) : null;
  if (!base) return text;
  const { stats } = compare(version, base.text);
  return `${text} · +${stats.added} −${stats.removed}`;
}

/** The changes: marked in the text, or side by side when most of it is new. */
export function changesView(chat, version) {
  const base = versionBase(chat, version);
  const comparison = compare(version, base.text);
  if (comparison.stats.rewrite) {
    return el(
      "div",
      { class: "wpw-diff-cols" },
      column(base.name, base.text),
      column(`v${version.n}`, version.text)
    );
  }
  comparison.rows ??= diffLines(base.text, version.text);
  const diff = el("div", { class: "wpw-diff" }, ...comparison.rows.map(diffRow));
  requestAnimationFrame(() => keepLabelsInside(diff));
  return diff;
}

function column(name, text) {
  return el(
    "div",
    { class: "wpw-diff-col" },
    el("div", { class: "wpw-diff-col-name", text: name }),
    el("div", { text })
  );
}

function diffRow(row) {
  if (row.kind === "changed") {
    const pieces = row.parts.map(changedPiece).filter((piece) => piece !== null);
    const hasOld = pieces.some((piece) => piece.classList?.contains("wpw-diff-change"));
    return el("div", { class: `wpw-diff-row is-changed${hasOld ? " has-old" : ""}` }, ...pieces);
  }
  const { text } = (row.kind === "removed" ? row.was : row.now)[0];
  const extra = row.kind === "same" ? "" : ` is-${row.kind}`;
  return el("div", { class: `wpw-diff-row${extra}`, text: text || " " });
}

/** One part of a changed line. Removed words show with what replaced them, or as a mark where they went. */
function changedPiece(part, i, parts) {
  if (part.type === "same") return part.text;
  if (part.type === "add") {
    const now = el("span", { class: "wpw-diff-add", text: part.text });
    const old = oldWords(parts[i - 1]);
    return old ? replaced(old, now) : now;
  }
  const old = parts[i + 1]?.type === "add" ? "" : oldWords(part);
  return old ? replaced(old, el("span", { class: "wpw-diff-mark" })) : null;
}

/** The words a part removed, or "": a comma or a dot that went is not worth a label. */
function oldWords(part) {
  const old = part?.type === "del" ? part.text.trim() : "";
  return /[\p{L}\p{N}]/u.test(old) ? old : "";
}

/** What was there before sits small above what replaced it, or above a mark where it went. */
function replaced(old, now) {
  return el(
    "span",
    { class: "wpw-diff-change", title: `Was: ${old}` },
    el("span", { class: "wpw-diff-old", text: old }),
    now
  );
}

/** A label that would run past the right edge hangs to the left of its change instead. */
function keepLabelsInside(diff) {
  if (!diff.isConnected) return;
  const edge = diff.getBoundingClientRect().right - 8;
  for (const label of diff.querySelectorAll(".wpw-diff-old")) {
    if (label.getBoundingClientRect().right > edge) label.classList.add("is-flipped");
  }
}
