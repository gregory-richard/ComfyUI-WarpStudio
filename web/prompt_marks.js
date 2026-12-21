// What a prompt list holds, and what one Gallery click does to it.
// Pure string functions: every call reads the text it is given.

// warp_pipe._LORA_TAG_RE, the one the backend loads: name, then an optional
// weight and whatever follows it (a clip weight). A1111 reads <lora:name> as 1.
// Every frontend copy is built from this, so what is coloured, counted and
// nudged is what gets applied.
export const LORA_TAG_SOURCE = "<lora:([^:>]+)(?::(-?[0-9]*\\.?[0-9]+)([^>]*))?>";
const ALL_TAGS = new RegExp(LORA_TAG_SOURCE, "gi");

/** Every LoRA tag in the text, with its weight (1 when it names none). */
export function parseLoraTags(text) {
  return [...str(text).matchAll(ALL_TAGS)].map((m) => ({
    raw: m[0],
    name: m[1].trim(),
    weight: m[2] === undefined ? 1 : parseFloat(m[2]),
    start: m.index,
    end: m.index + m[0].length,
  }));
}

/** Is this position behind a // on its line? A tag there is switched off. */
export function inComment(text, index) {
  const lineStart = text.lastIndexOf("\n", index - 1) + 1;
  return text.slice(lineStart, index).includes("//");
}

// The extensions ComfyUI gives a model file. Any other dot is part of the name.
const MODEL_EXT = /\.(?:safetensors|ckpt|pt2?|pth|bin|pkl|sft)$/i;

/** What a tag calls a LoRA, without folders or a model file's extension. */
export function bareName(name) {
  return str(name).trim().replace(/\\/g, "/").split("/").pop().replace(MODEL_EXT, "");
}

/** Does this name, as a tag writes it, mean the LoRA with this stem? */
export function namesLora(name, stem) {
  return same(str(name).trim(), stem) || same(bareName(name), stem);
}

const SECTION_LINE = /^\s*\/\/\/\//;
const PARKED_LINE = /^\s*\/\//;
const COMMENT_LINE = /^(\s*)\/{2,} ?/;

const same = (a, b) => a.toLowerCase() === b.toLowerCase();

const str = (v) => String(v ?? "");
const eolOf = (text) => (text.includes("\r\n") ? "\r\n" : "\n");

/** Every LoRA tag outside the section headers, with its line and its own state. */
export function loraLines(text) {
  const out = [];
  let start = 0;
  for (const raw of str(text).split("\n")) {
    const line = raw.endsWith("\r") ? raw.slice(0, -1) : raw;
    const end = start + line.length;
    if (!SECTION_LINE.test(line)) {
      const tags = parseLoraTags(line);
      for (const tag of tags) {
        const state = inComment(line, tag.start) ? "parked" : "on";
        out.push({ name: tag.name, state, start, end, tag, alone: tags.length === 1 });
      }
    }
    start += raw.length + 1;
  }
  return out;
}

/** A line without some of its tags: the gap closed, and no // left with nothing behind it. */
function without(line, tags) {
  let rest = "";
  let at = 0;
  for (const tag of tags) {
    rest += line.slice(at, tag.start);
    at = tag.end;
  }
  rest = (rest + line.slice(at))
    .replace(/[ \t]{2,}/g, " ")
    .replace(/[ \t]+([,.])/g, "$1")
    .replace(/,(\s*,)+/g, ",")
    .replace(/(^|[^/])\/{2,3}[\s,]*$/, "$1")
    .replace(/^\s*(\/{2,})?[\s,]+/, (_, slashes) => (slashes ? `${slashes} ` : ""))
    .trim();
  return rest && /^\s*/.exec(line)[0] + rest;
}

/**
 * Take every tag out of a prompt: the text without them, and the tags, a line
 * each. One behind a // keeps it, so a LoRA that is off arrives off. A line that
 * held only tags goes; a line without a tag is left as it is.
 */
export function takeTags(text) {
  const tags = [];
  const kept = [];
  for (const line of str(text).split("\n")) {
    const found = parseLoraTags(line);
    for (const tag of found) tags.push(inComment(line, tag.start) ? `// ${tag.raw}` : tag.raw);
    const rest = found.length ? without(line, found) : line;
    if (rest || !found.length) kept.push(rest);
  }
  return { text: kept.join("\n"), tags };
}

function findLine(text, stem) {
  const lines = loraLines(text).filter((l) => namesLora(l.name, stem));
  return lines.find((l) => l.state === "on") || lines[0] || null;
}

export function loraState(text, stem) {
  const line = findLine(text, str(stem));
  return line ? line.state : null;
}

/* The tag grammar cannot hold a name with ":" or ">" in it, so no line for it could
   be recognised again; such a stem leaves the text alone and has no state. */
const holdable = (stem) => !/[:>]/.test(stem);

/** One click: absent -> on, on -> parked, parked -> on. Returns the new text and
 *  the state it holds, or the same text and a null state for a stem it cannot hold. */
export function cycleLora(text, stem) {
  text = str(text);
  stem = str(stem);
  if (!holdable(stem)) return { text, state: null };
  const line = findLine(text, stem);
  if (!line) {
    const lead = text && !text.endsWith("\n") ? eolOf(text) : "";
    const added = `${text}${lead}<lora:${stem}:1.00>`;
    return { text: added, state: loraState(added, stem) };
  }
  const old = text.slice(line.start, line.end);
  const parked = line.state === "on";
  let next;
  if (line.alone && (parked || PARKED_LINE.test(old))) {
    next = parked ? old.replace(/^(\s*)/, "$1// ") : old.replace(COMMENT_LINE, "$1");
  } else {
    // Something else shares the line: only this tag changes, on a line of its own.
    const own = /^\s*/.exec(old)[0] + (parked ? "// " : "") + line.tag.raw;
    next = [without(old, [line.tag]), own].filter(Boolean).join(eolOf(text));
  }
  const result = text.slice(0, line.start) + next + text.slice(line.end);
  return { text: result, state: loraState(result, stem) };
}

/* Whole-token match of embedding:stem, in a line that is not a comment. */
export function hasEmbedding(text, stem) {
  const want = `embedding:${str(stem)}`.toLowerCase();
  for (const line of str(text).toLowerCase().split("\n")) {
    if (PARKED_LINE.test(line)) continue;
    let from = 0;
    for (;;) {
      const at = line.indexOf(want, from);
      if (at < 0) break;
      const before = at === 0 ? "" : line[at - 1];
      const rest = line.slice(at + want.length);
      if (!/[^\s,([]/.test(before) && !/^[\w-]/.test(rest) && !/^\.\w/.test(rest)) return true;
      from = at + 1;
    }
  }
  return false;
}

export function addEmbedding(text, stem) {
  text = str(text);
  stem = str(stem);
  if (hasEmbedding(text, stem)) return text;
  const body = text.trimEnd();
  const tag = `embedding:${stem}`;
  if (!body.trim()) return tag;
  const last = body.slice(body.lastIndexOf("\n") + 1);
  if (PARKED_LINE.test(last)) return `${body}${eolOf(text)}${tag}`;
  return body.endsWith(",") ? `${body} ${tag}` : `${body}, ${tag}`;
}
