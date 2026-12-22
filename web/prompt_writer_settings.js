// The Prompt Writer's settings: their ids, what they are when nothing was chosen,
// and reading and writing them.

import { app } from "../../scripts/app.js";
import { LORA_SCOPES } from "./prompt_chats.js";
import { reasoningLevel } from "./prompt_writer_core.js";

export const SETTING_DIR = "WarpStudio.PromptWriter.SystemPromptDir";
export const SETTING_BASE_URL = "WarpStudio.PromptWriter.BaseUrl";
export const SETTING_MODEL = "WarpStudio.PromptWriter.Model";
export const SETTING_SYSTEM_PROMPT = "WarpStudio.PromptWriter.SystemPrompt";
export const SETTING_TEMPERATURE = "WarpStudio.PromptWriter.Temperature";
export const SETTING_TITLE_MODEL = "WarpStudio.PromptWriter.TitleModel";
export const SETTING_LORA_SCOPE = "WarpStudio.PromptWriter.LoraScope";
export const SETTING_REASONING = "WarpStudio.PromptWriter.ReasoningEffort";

const DEFAULT_BASE_URL = "https://nano-gpt.com/api/v1";
const DEFAULT_TITLE_MODEL = "gemma-4-26b-a4b-it-chimeraxheretic";
const DEFAULT_TEMPERATURE = 0.6;

export const LORA_SCOPE_NAMES = { off: "Off", list: "List", all: "All" };

const hidden = (id, name, defaultValue) => ({ id, name, type: "hidden", defaultValue });

/** What the pop-up itself sets, so ComfyUI's settings page does not show it. */
export const HIDDEN_SETTINGS = [
  hidden(SETTING_BASE_URL, "Prompt Writer base URL", DEFAULT_BASE_URL),
  hidden(SETTING_MODEL, "Prompt Writer model", ""),
  hidden(SETTING_TITLE_MODEL, "Prompt Writer title model", DEFAULT_TITLE_MODEL),
  hidden(SETTING_SYSTEM_PROMPT, "Prompt Writer system prompt", ""),
  hidden(SETTING_TEMPERATURE, "Prompt Writer temperature", DEFAULT_TEMPERATURE),
  hidden(SETTING_REASONING, "Prompt Writer thinking level", ""),
  hidden(SETTING_LORA_SCOPE, "Prompt Writer LoRA suggestions", "all"),
];

/** Settings changed from here, readable at once however the frontend stores them. */
const written = new Map();

function getSetting(id, fallback) {
  if (written.has(id)) return written.get(id);
  const value = app.extensionManager?.setting?.get?.(id) ?? app.ui?.settings?.getSettingValue?.(id);
  return value ?? fallback;
}

export function setSetting(id, value) {
  written.set(id, value);
  const manager = app.extensionManager?.setting;
  const done = manager?.set
    ? manager.set(id, value)
    : app.ui?.settings?.setSettingValue?.(id, value);
  Promise.resolve(done).catch((error) => console.error("[WarpPipe] setting", id, error));
}

/** An address as typed, or the default one for none. */
export function urlOrDefault(value) {
  return String(value).trim() || DEFAULT_BASE_URL;
}

export function clampTemperature(value) {
  const number = Number(value);
  if (value === "" || value == null || !Number.isFinite(number)) return DEFAULT_TEMPERATURE;
  return Math.min(2, Math.max(0, number));
}

export const baseUrl = () => urlOrDefault(getSetting(SETTING_BASE_URL, ""));
export const chosenModel = () => String(getSetting(SETTING_MODEL, ""));
export const chosenTitleModel = () => String(getSetting(SETTING_TITLE_MODEL, DEFAULT_TITLE_MODEL));
export const chosenSystemPrompt = () => String(getSetting(SETTING_SYSTEM_PROMPT, ""));
export const chosenThinking = () => reasoningLevel(getSetting(SETTING_REASONING, ""));
export const chosenTemperature = () =>
  clampTemperature(getSetting(SETTING_TEMPERATURE, DEFAULT_TEMPERATURE));

export function loraScope() {
  const scope = getSetting(SETTING_LORA_SCOPE, "all");
  return LORA_SCOPES.includes(scope) ? scope : "all";
}
