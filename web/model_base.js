// Which base model a node is wired to, and which one a LoRA belongs to.
//
// Both the prompt's completion and the library browser need this, and they must
// not be able to disagree about what matches what, so it lives in one place.

import { fetchRoute } from "./api_base.js";
import { guardHeaders } from "./request_guard.js";

/** What a LoRA is filed under: its base type's label, else what its sidecar
 * calls the base, else where it sits.
 *
 * The type (base_label) is the server's reading of the base: the spellings of
 * one model design all land in one group. base_model comes from the
 * .civitai.info sidecar and means the same thing in anybody's collection.
 * Folder names only mean something to whoever chose them, so they are the
 * last fallback rather than the rule.
 */
export function groupOf(entry) {
  return entry.base_label || entry.base_model || entry.folder || "Unsorted";
}

/** A base name with a trailing "base" or "turbo" folded away.
 *
 * The gallery's saved filters list Civitai's own spelling, so "ZImageTurbo"
 * there matches a LoRA filed as "ZImage". It is also how two names compare
 * when a base has no type: the types are the server's, and unknown names get
 * the old rules. Whitespace collapsed, the word dropped with the dash or space
 * before it, and null for nothing left.
 */
export function normaliseBase(value) {
  if (typeof value !== "string" || !value.trim()) return null;
  const cleaned = value
    .trim()
    .replace(/\s+/g, " ")
    .replace(/[-\s]*(?:base|turbo)$/i, "");
  return cleaned || null;
}

/** "Flux.2 Klein 9B" and "flux2 klein 9b" are the same base written twice:
 *  this is what they share. Empty for an unknown base. */
export function baseKey(name) {
  return (name || "").toLowerCase().replace(/[^a-z0-9]/g, "");
}

/** Do these two name the same base model? Unknown never matches anything. */
export function sameBase(a, b) {
  const left = baseKey(a);
  return left !== "" && left === baseKey(b);
}

/** Is this LoRA made for the connected model? True, false, or null for "can't
 * tell" - a LoRA with no sidecar says nothing about its base, and a guess that
 * it does not fit would hide one that works.
 *
 * When the LoRA and the model both have a base type, the types decide: the
 * same type fits, and so does a type whose LoRAs the model accepts
 * (base.type.loraFrom). Otherwise the names are compared, as below.
 *
 * A base found only from the checkpoint's folder is a folder name, not a base
 * model: "moss" for Unet\moss\, which no Civitai sidecar will ever spell. Held
 * against the sidecars it matched nothing, so on a checkpoint from Hugging Face
 * every properly tagged LoRA read as made for another model. The folder means
 * something to whoever filed it, though, and they filed the LoRAs the same way:
 * a LoRA in Lora\moss\ fits a model in Unet\moss\, whatever its sidecar calls
 * the base. Anywhere else, the folder name is compared as before.
 */
export function fitsBase(entry, base) {
  if (!entry || !base?.name) return null;
  if (entry.base_type && base.type) {
    return (
      entry.base_type === base.type.tag || (base.type.loraFrom || []).includes(entry.base_type)
    );
  }
  if (base.fromFolder && sameBase(entry.folder, base.name)) return true;
  if (!entry.base_model) return null;
  return sameBase(normaliseBase(entry.base_model), normaliseBase(base.name));
}

/** The families - as groupOf names them - holding LoRAs that fit this base,
 *  each with how many of its LoRAs do, largest first. */
export function fittingFamilies(entries, base) {
  const counts = new Map();
  for (const entry of entries) {
    if (fitsBase(entry, base) !== true) continue;
    const group = groupOf(entry);
    counts.set(group, (counts.get(group) || 0) + 1);
  }
  return new Map([...counts.entries()].sort((a, b) => b[1] - a[1]));
}

/** The connected base, the way a sentence should name it. A type is named by
 *  its label; a bare folder is named as a folder. */
export function describeBase(base) {
  return base?.fromFolder && !base.type ? `a model filed under ${base.name}` : (base?.name ?? "");
}

/** The model file feeding this node, found by walking back up the graph. */
export function connectedModelName(node) {
  const seen = new Set();
  const walk = (current, depth) => {
    if (!current || depth > 12 || seen.has(current.id)) return null;
    seen.add(current.id);
    for (const widget of current.widgets || []) {
      const isModel = /^(unet_name|ckpt_name|model_name)$/.test(widget.name || "");
      if (isModel && typeof widget.value === "string" && widget.value) return widget.value;
    }
    for (let slot = 0; slot < (current.inputs || []).length; slot++) {
      const found = walk(current.getInputNode?.(slot), depth + 1);
      if (found !== null) return found;
    }
    return null;
  };
  return walk(node, 0);
}

// Asked of the server once per file: the answer is a sidecar read, and the
// same checkpoint stays connected for as long as anyone keeps typing.
const asked = new Map();

/** Forget the answers, so a sidecar written since is read again. */
export function forgetBases() {
  asked.clear();
}

/** The base model of the file wired into this node, asked of the server.
 *
 * { name, fromFolder, type }, or null when nothing is known. type is the base
 * type the server found ({tag, label, loraFrom}) or null, and name is its label
 * when there is one. fromFolder says the base is only the folder the file sits
 * in - see fitsBase for what that changes.
 */
export async function connectedBase(node) {
  const name = connectedModelName(node);
  if (!name) return null;
  if (asked.has(name)) return asked.get(name);

  let answer = null;
  let answered = false;
  try {
    const info = await fetchRoute(`/warp-studio/model/base?name=${encodeURIComponent(name)}`, {
      headers: guardHeaders(),
    }).then((r) => {
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    });
    answered = true;
    const type = info.base_type || null;
    const shown = type?.label ?? info.base_model;
    if (shown) answer = { name: shown, fromFolder: info.from_folder === true, type };
  } catch {
    /* fall through to the folder, without remembering it */
  }
  if (!answer) answer = folderBase(name);
  // Only the server's own answer is kept: a failed ask (a restart) is asked again.
  if (answered) asked.set(name, answer);
  return answer;
}

/** The base of the model wired into this node, kept for as long as that model stays.
 *
 * `follow()` asks only when the model changed, and `heard()` runs once the answer
 * is in: what was painted before it was judged without a base.
 */
export function followBase(node, heard, ask = connectedBase) {
  let seen = { name: undefined, base: null };
  let asking = null;
  return {
    get base() {
      return seen.base;
    },
    forget() {
      seen = { name: undefined, base: null };
      asking = null;
    },
    follow() {
      const name = connectedModelName(node);
      if (name === seen.name) return Promise.resolve(seen.base);
      if (asking?.name === name) return asking.answer;
      const mine = { name };
      mine.answer = ask(node).then((base) => {
        // Rewired or forgotten while it was asked: a later question counts.
        if (asking === mine) {
          asking = null;
          seen = { name, base };
          heard();
        }
        return base;
      });
      asking = mine;
      return mine.answer;
    },
  };
}

/** No sidecar: fall back to the folder, which is right for collections filed
 *  that way and simply matches nothing for the rest. */
export function folderBase(modelName) {
  const parts = (modelName || "").replace(/\\/g, "/").split("/");
  return parts.length > 1 && parts[0] ? { name: parts[0], fromFolder: true, type: null } : null;
}
