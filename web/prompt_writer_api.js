// Asking the /warp-studio/llm routes, for the Prompt Writer.

import { api } from "../../scripts/api.js";
import { splitLines } from "./prompt_writer_core.js";
import { guardHeaders } from "./request_guard.js";

// Every /warp-studio/llm route refuses a request without the guard header.
export async function getJson(route, options = {}) {
  const headers = guardHeaders(options.headers);
  return readJson(await api.fetchApi(route, { ...options, headers }));
}

export async function readJson(response) {
  let body;
  try {
    body = await response.json();
  } catch {
    return { error: `HTTP ${response.status}: no JSON answer` };
  }
  if (!response.ok && !body?.error) return { error: `HTTP ${response.status}` };
  return body ?? { error: "empty answer" };
}

export function postJson(route, payload, signal) {
  return getJson(route, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
}

/**
 * A write, read as it streams: each {"type": "delta"} line goes to `onPiece`, and
 * the final {"type": "done"} line is what this returns. A server that answers in
 * one piece, or with an error, is read as plain JSON.
 */
export async function streamJson(route, payload, signal, onPiece) {
  const response = await api.fetchApi(route, {
    method: "POST",
    headers: guardHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(payload),
    signal,
  });
  if (!response.body || !(response.headers.get("Content-Type") ?? "").includes("ndjson")) {
    return readJson(response);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let rest = "";
  let done = null;
  const take = (line) => {
    let event;
    try {
      event = JSON.parse(line);
    } catch {
      return;
    }
    if (event?.type === "done") done = event;
    else if (event?.type === "delta") onPiece(event);
  };
  for (;;) {
    const { value, done: ended } = await reader.read();
    if (ended) break;
    const split = splitLines(rest + decoder.decode(value, { stream: true }));
    rest = split.rest;
    split.lines.forEach(take);
  }
  if (rest.trim()) take(rest);
  return done ?? { error: "The answer broke off before it was complete." };
}
