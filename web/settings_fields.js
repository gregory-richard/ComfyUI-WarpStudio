/* Warp Studio's own fields in ComfyUI's settings. ComfyUI draws every text setting as
   one line, 176 px wide: a path showed its drive and little else. */

/* A list setting is stored as one text, its entries separated by "; ". */
export function listEntries(value) {
  return String(value || "")
    .split(/[;\r\n]+/)
    .map((entry) => entry.trim())
    .filter(Boolean);
}

export function listSetting(entries) {
  return Array.isArray(entries) ? entries.join("; ") : "";
}

/* Two kinds of a setting's `type`: a list with one entry per line, and a single path,
   which wraps when it is long. */
export function listField(name, save, value) {
  const box = textBox(name, save, listEntries(value).join("\n"), (text) =>
    listSetting(listEntries(text))
  );
  box.placeholder = "One per line";
  return box;
}

export function pathField(name, save, value) {
  const box = textBox(name, save, String(value || ""), (text) =>
    text.replace(/[\r\n]+/g, "").trim()
  );
  box.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault(); // a path has one line: Enter is done, as in a one-line field
    box.blur();
  });
  return box;
}

function textBox(name, save, shown, read) {
  const box = document.createElement("textarea");
  box.className = "ws-setting-box";
  box.spellcheck = false;
  box.setAttribute("aria-label", name);
  box.value = shown;
  const fit = () => {
    box.rows = box.value.split("\n").length; // for browsers without field-sizing
  };
  fit();
  box.addEventListener("input", fit);

  // Saved when the box is left. ComfyUI draws the field anew for each saved value, so
  // saving while typing would take the cursor away.
  let saved = read(shown);
  const commit = () => {
    const next = read(box.value);
    if (next === saved) return;
    saved = next;
    save(next);
  };
  box.addEventListener("change", commit);
  // Escape closes the settings without leaving the box first.
  box.addEventListener("keydown", (event) => {
    if (event.key === "Escape") commit();
  });
  return box;
}

/* `wide` settings get a line of their own below the name, `medium` ones stay beside it. */
export function fieldStyles(wide, medium) {
  const rule = (ids, part, css) =>
    `${ids.map((id) => `[data-setting-id="${id}"] > div${part}`).join(",\n")} { ${css} }`;
  return [
    rule(wide, "", "flex-wrap: wrap; row-gap: 4px;"),
    rule(wide, " > :last-child", "flex: 1 0 100%;"),
    rule(wide, " > :last-child > *", "width: 100%;"),
    rule(medium, " > :last-child", "flex: 0 1 22rem; min-width: 11rem;"),
    rule(medium, " > :last-child > *", "width: 100%;"),
    `.ws-setting-box {
      display: block;
      box-sizing: border-box;
      width: 100%;
      min-width: 11rem;
      min-height: 2.5rem;
      max-height: 14rem;
      field-sizing: content;
      padding: 0.6rem 1rem;
      border: none;
      border-radius: 0.5rem;
      background: var(--secondary-background, var(--comfy-input-bg, #222));
      color: var(--base-foreground, var(--input-text, #ddd));
      font: inherit;
      font-size: 0.875rem;
      line-height: 1.25rem;
      overflow-wrap: anywhere;
      resize: none;
    }`,
    ".ws-setting-box:focus-visible { outline: 1px solid var(--ring, var(--input-text, #ddd)); }",
  ].join("\n");
}
