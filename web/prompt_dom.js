// Building elements, for the prompt boxes and the Prompt Writer.

/**
 * An element with its properties set in the order given. `class` and `text` are
 * short for className and textContent, `on…` adds a listener, and a null value
 * or child is left out.
 */
export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value == null) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2).toLowerCase(), value);
    else if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((child) => child != null && child !== false));
  return node;
}

export function button(text, onClick, className = "wpw-btn", title) {
  return el("button", { type: "button", class: className, text, title, onClick });
}

/** One of ComfyUI's own PrimeIcons. */
export function icon(name) {
  return el("i", { class: `pi ${name}`, "aria-hidden": "true" });
}

/** A button that is only an icon; the title says what it does. */
export function iconButton(name, onClick, className, title) {
  return el(
    "button",
    { type: "button", class: className, title, "aria-label": title, onClick },
    icon(name)
  );
}

/** A button with an icon before its words. */
export function labelledButton(name, text, onClick, className = "wpw-btn", title) {
  return el("button", { type: "button", class: className, title, onClick }, icon(name), text);
}
