// The model library, fetched once and shared.
//
// Both views want it: the prompt colours its tags against it and completes from
// it, and the browser lists it. They used to hold a cache each and fetch
// /warp-studio/loras separately, which is the expensive call on the server - it
// reads a sidecar for every file in the folder. One cache means one fetch, and
// it also means the two can never be describing different libraries.

import { fetchRoute, withThumbnails } from "./api_base.js";
import { guardHeaders } from "./request_guard.js";

// Throws on failure rather than returning nothing: the browser wants to say why
// it is empty, and the prompt - which does not care - catches at its own call.
async function ask(url, key) {
  const response = await fetchRoute(url, { headers: guardHeaders() });
  if (!response.ok) {
    // A refusal from the request guard says what to do about it; pass that on.
    const reason = await response
      .json()
      .then((body) => (typeof body?.error === "string" ? body.error : ""))
      .catch(() => "");
    throw new Error(reason || `${url} answered ${response.status}`);
  }
  // The backend names thumbnails by root-absolute path, which 404s under a URL
  // prefix. Fixed here, once, so the Gallery and the prompt both get a usable one.
  return withThumbnails((await response.json())[key] || []);
}

/** One list, asked for once and shared until it is forgotten. */
function sharedList(read) {
  let cached = null;
  let pending = null;
  return {
    get() {
      if (cached) return Promise.resolve(cached);
      if (pending) return pending;
      const mine = read()
        .then((list) => {
          // forget() may have run since: a stale list must not become the cache.
          if (pending === mine) cached = list;
          return list;
        })
        .finally(() => {
          if (pending === mine) pending = null;
        });
      pending = mine;
      return mine;
    },
    forget() {
      cached = null;
      pending = null;
    },
  };
}

const modelList = sharedList(() => ask("/warp-studio/models", "models"));
const missingList = sharedList(() => ask("/warp-studio/loras/missing", "loras"));
const fullList = sharedList(async () => {
  const [lora, embedding] = await Promise.all([
    ask("/warp-studio/loras", "loras"),
    // An installation may have no embeddings folder configured, and that is not
    // a reason for the LoRAs to be unavailable too.
    ask("/warp-studio/embeddings", "embeddings").catch(() => []),
  ]);
  return [...lora, ...embedding];
});

/** Every LoRA and embedding, in one list. Each carries its own `kind`. */
export const everything = () => fullList.get();

/** Every LoRA. */
export async function loras() {
  return (await everything()).filter((entry) => entry.kind !== "embeddings");
}

/** Every embedding, out of the shared list. */
export async function embeddings() {
  return (await everything()).filter((entry) => entry.kind === "embeddings");
}

/** Every checkpoint and diffusion model. */
export const models = () => modelList.get();

/** The LoRAs Civitai knows of that are not on this drive. */
export const missingLoras = () => missingList.get();

/** Forget it, so a model added since is picked up on the next ask. */
export function forget() {
  for (const list of [fullList, missingList, modelList]) list.forget();
}
