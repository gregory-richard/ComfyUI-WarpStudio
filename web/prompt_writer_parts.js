// The pieces the Prompt Writer's cards, chat list and info dialog are built from.
// They only draw what they are given.

import { api } from "../../scripts/api.js";
import { el, icon } from "./prompt_dom.js";

export const versionsWord = (count) => `${count} ${count === 1 ? "version" : "versions"}`;

export function secondsSince(started) {
  return `${Math.max(0, Math.round((Date.now() - started) / 1000))} s`;
}

/** Seconds that count up: the pop-up's tick writes them anew. */
export function secondsEl(started) {
  const span = el("span", { text: secondsSince(started) });
  span.dataset.started = String(started);
  return span;
}

export function timeAgo(when) {
  const at = new Date(when).getTime();
  if (!at) return "";
  const minutes = Math.floor((Date.now() - at) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days} d ago`;
  return new Date(at).toLocaleDateString("en-US");
}

/** Uploaded names are "subfolder/name" when there is a subfolder. */
export function thumbUrl(name) {
  const at = name.lastIndexOf("/");
  const filename = encodeURIComponent(at < 0 ? name : name.slice(at + 1));
  const subfolder = at < 0 ? "" : `&subfolder=${encodeURIComponent(name.slice(0, at))}`;
  return api.apiURL(`/view?filename=${filename}&type=input${subfolder}`);
}

/** What a request says on its card's first line; an empty one asked to optimise. */
export function requestText(step) {
  return step.request
    ? { text: step.request, empty: false }
    : { text: "Optimise the prompt", empty: true };
}

/** Who said it, and what: the two cells of one line in a `.wpw-said-grid`. */
export function said(who, text, extra = "") {
  return [
    el("span", { class: `wpw-who${extra}`, text: who }),
    el("span", { class: `wpw-said${extra}`, text }),
  ];
}

const asked = (question) => said("AI", question, " is-question");

/** The questions the AI asked on the way, each with its answer. */
export function turnLines(turns) {
  return (turns ?? []).flatMap((turn) => [...asked(turn.question), ...said("You", turn.answer)]);
}

/**
 * Under a card's first line: the images its request sent and the questions the
 * AI asked on the way. `question` is one still waiting for its answer. Null
 * when there is neither.
 */
export function stepTurns({ images, turns }, question = null) {
  const names = (images ?? []).filter((name) => typeof name === "string");
  const lines = [...turnLines(turns), ...(question ? asked(question) : [])];
  if (!names.length && !lines.length) return null;
  return el(
    "div",
    { class: "wpw-turns" },
    names.length > 0 &&
      el(
        "div",
        { class: "wpw-thumbs" },
        ...names.map((name) => el("img", { src: thumbUrl(name), alt: "", loading: "lazy" }))
      ),
    lines.length > 0 && el("div", { class: "wpw-said-grid" }, ...lines)
  );
}

/**
 * A switch in a card's row of extras, under the prompt: the changes, the
 * thinking, the LoRAs, what it was written with. Open, it shows its part.
 */
export function metaToggle(label, { open, onToggle, title }, ...extra) {
  return el(
    "button",
    {
      type: "button",
      class: `wpw-toggle${open ? " is-open" : ""}`,
      title,
      "aria-expanded": String(open),
      onClick: onToggle,
    },
    icon("pi-chevron-right"),
    label,
    ...extra
  );
}

/**
 * A card's first line: its number, its title (or what was asked), what its
 * fold hides, how it stands, and its menu. One line of the same height closed
 * and open, so opening a card only adds what is under it. Where a version came
 * from is in the graph, and in its generation info.
 */
export function cardHead({ label, text, empty = false, folded, rewind, status, menu }) {
  return el(
    "div",
    { class: "wpw-card-head" },
    el("span", { class: "wpw-ver", text: label }),
    el("span", { class: `wpw-head-text${empty ? " is-empty" : ""}`, text, title: text }),
    folded,
    rewind,
    status,
    menu
  );
}
