// The generation info of a version, over the Prompt Writer: everything about how it came to be.

import { KIND_WRITTEN, originLabel, systemPromptOf, versionOf } from "./prompt_chats.js";
import { el, iconButton } from "./prompt_dom.js";
import { rowLine } from "./prompt_writer_changes.js";
import { REASONING_LEVELS } from "./prompt_writer_core.js";
import { requestText, stepTurns } from "./prompt_writer_parts.js";
import { LORA_SCOPE_NAMES } from "./prompt_writer_settings.js";

/**
 * In one place: where a version came from, when, the model and settings, what
 * it cost, your request and the questions on the way, the prompt it edited,
 * the system prompt as it was read for that write, and the model's thinking.
 * The answer is the shade; the dialog in it takes the focus.
 */
export function infoDialog(chat, version, onClose) {
  const panel = el(
    "div",
    {
      class: "wpw-info",
      role: "dialog",
      "aria-modal": "true",
      "aria-label": `Generation info for v${version.n}`,
      tabIndex: -1,
    },
    el(
      "div",
      { class: "wpw-info-head" },
      el("span", { class: "wpw-ver", text: `v${version.n}` }),
      el("span", { class: "wpw-info-title", text: rowLine(chat, version) }),
      iconButton("pi-times", onClose, "wpw-icon", "Close (Esc)")
    ),
    el(
      "div",
      { class: "wpw-info-body" },
      el(
        "dl",
        { class: "wpw-info-grid" },
        ...factsOf(chat, version).flatMap(([name, value]) => [
          el("dt", { text: name }),
          el("dd", { text: value }),
        ])
      ),
      ...partsOf(chat, version)
    )
  );
  const shade = el("div", { class: "wpw-info-shade" }, panel);
  shade.addEventListener("pointerdown", (event) => {
    if (event.target === shade) onClose();
  });
  return shade;
}

/** [name, value] of everything known; what this version does not say is left out. */
function factsOf(chat, version) {
  const from = originLabel(chat, version);
  const written = version.kind === KIND_WRITTEN;
  return [
    ["Made from", from.charAt(0).toUpperCase() + from.slice(1)],
    [written ? "Written" : "Made", writtenAt(version.created)],
    ...(written ? settingsOf(version) : []),
    ["Cost", version.cost != null && `${Number((version.cost * 100).toFixed(2))} ¢`],
    ["Time", version.seconds != null && `${Math.round(version.seconds)} s`],
    ["Tokens", tokensOf(version.usage)],
    ["Sent to ComfyUI", version.sentAt != null && writtenAt(version.sentAt)],
  ].filter(([, value]) => value);
}

/** What a written version was written with. */
function settingsOf({ model, temperature, thinkingLevel, loraScope, server }) {
  return [
    ["Model", model],
    ["Temperature", temperature != null && String(temperature)],
    ["Thinking level", thinkingLevel != null && thinkingName(thinkingLevel)],
    ["LoRAs offered", LORA_SCOPE_NAMES[loraScope]],
    ["Server", server],
  ];
}

function thinkingName(level) {
  return REASONING_LEVELS.find(([value]) => value === level)?.[1] ?? level;
}

function tokensOf(usage) {
  if (usage?.prompt_tokens == null || usage.completion_tokens == null) return null;
  const count = (n) => Number(n).toLocaleString("en-US");
  return `${count(usage.prompt_tokens)} in → ${count(usage.completion_tokens)} out`;
}

function writtenAt(when) {
  const at = new Date(when);
  return Number.isNaN(at.getTime())
    ? ""
    : at.toLocaleString("en-US", { dateStyle: "medium", timeStyle: "short" });
}

/** The texts under the facts. A version by hand only has the one it was edited from. */
function partsOf(chat, version) {
  const base = versionOf(chat, version.baseId);
  if (version.kind !== KIND_WRITTEN) {
    return base ? [infoPart(`Edited from · v${base.n}`, infoText(base.text))] : [];
  }
  const { text, empty } = requestText(version);
  const { questions, reasoning } = version;
  return [
    infoPart("Your request", infoText(text, empty), stepTurns({ images: version.images })),
    questions?.length && infoPart("Questions on the way", stepTurns({ turns: questions })),
    base && infoPart(`The prompt it edited · v${base.n}`, infoText(base.text)),
    systemPromptPart(chat, version),
    reasoning && infoPart("Thinking", infoText(reasoning)),
  ].filter(Boolean);
}

function systemPromptPart(chat, version) {
  const name = version.systemPrompt ? `System prompt · ${version.systemPrompt}` : "System prompt";
  const text = systemPromptOf(chat, version);
  if (text) return infoPart(name, infoText(text));
  const why =
    version.temperature == null
      ? "Written before versions kept their settings: only the model and the system prompt's name are known."
      : "The system prompt's text was not kept with this version.";
  return infoPart(name, infoText(why, true));
}

/** One part of the generation info: its name, then what it holds. */
function infoPart(name, ...body) {
  return el(
    "section",
    { class: "wpw-info-part" },
    el("h3", { class: "wpw-info-name", text: name }),
    ...body
  );
}

function infoText(text, note = false) {
  return el("div", { class: `wpw-info-text${note ? " is-note" : ""}`, text });
}
