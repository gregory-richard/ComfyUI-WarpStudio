// Titles for the Prompt Writer's chats and versions, asked of a cheap model.

import { postJson } from "./prompt_writer_api.js";
import { baseUrl, chosenTitleModel } from "./prompt_writer_settings.js";

/** What the cheap model is asked to name, once per text: kind, model and text → its answer. */
const asks = new Map();

/** How a step is named: a new prompt for what it shows, an edit for what it changes. */
export function titleKind(step) {
  return step.baseId ? "edit" : "chat";
}

/**
 * The cheap title model's answer, {title, kind}, or null. `kind` is what the
 * server says it named, which a server from before edit titles leaves out.
 * The same text is asked once, so a chat and its first version share one
 * answer. A failure is asked again next time.
 */
export function titleOf(source, kind) {
  const text = String(source ?? "").trim();
  const model = chosenTitleModel().trim();
  if (!text || !model) return Promise.resolve(null);
  const key = `${kind}\n${model}\n${text}`;
  if (!asks.has(key)) asks.set(key, ask(key, { base_url: baseUrl(), model, source: text, kind }));
  return asks.get(key);
}

async function ask(key, payload) {
  try {
    const out = await postJson("/warp-studio/llm/title", payload);
    if (out.error) throw out.error;
    // A server from before edit titles is asked again after it restarts.
    if (!out.kind) asks.delete(key);
    const title = String(out.title ?? "").trim();
    return title ? { title, kind: out.kind ?? null } : null;
  } catch (why) {
    console.warn("[WarpPipe] title", why);
    asks.delete(key);
    return null;
  }
}

/** A short title from the cheap title model, or null. */
export async function askTitle(source, kind) {
  return (await titleOf(source, kind))?.title ?? null;
}
