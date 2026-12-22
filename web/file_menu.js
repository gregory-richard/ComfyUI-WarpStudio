// Download's list of a release's files (fileMenuHtml in updates_card.js). It hangs from the
// button on the page itself, so the card's edge never cuts it: below the button, or above it
// when there is no room. One at a time. It closes on a pick, a click elsewhere, Escape, or any
// scroll but its own.

import { fileMenuHtml } from "./updates_card.js";

const MARGIN = 8;

let shown = null; // { pop, anchor }

export function openFileMenu(anchor, listing, onPick, escapeHtml) {
  closeFileMenu();
  const pop = document.createElement("div");
  pop.className = "cu-u-fpop";
  pop.setAttribute("role", "group");
  pop.setAttribute("aria-label", "Files of this release");
  pop.innerHTML = fileMenuHtml(listing, escapeHtml);
  document.body.append(pop);
  place(pop, anchor.getBoundingClientRect());
  pop.addEventListener("click", (ev) => {
    const item = ev.target.closest("[data-u-file]");
    if (!item || item.getAttribute("aria-disabled") === "true") return;
    closeFileMenu();
    // Focus goes back to the row, which stays while its buttons are redrawn.
    anchor.closest(".cu-u-row")?.focus({ preventScroll: true });
    onPick(item.dataset.uFile);
  });
  // Tabbing out of the list closes it, as a click elsewhere does.
  pop.addEventListener("focusout", (ev) => {
    if (shown?.pop === pop && !pop.contains(ev.relatedTarget) && ev.relatedTarget !== anchor) {
      closeFileMenu();
    }
  });
  shown = { pop, anchor };
  document.addEventListener("click", onOutside, true);
  document.addEventListener("keydown", onKey, true);
  window.addEventListener("scroll", onScroll, true);
  window.addEventListener("resize", closeFileMenu);
  pop.querySelector('[data-u-file]:not([aria-disabled="true"])')?.focus({ preventScroll: true });
}

function place(pop, at) {
  const { offsetWidth: width, offsetHeight: height } = pop;
  const left = Math.min(Math.max(MARGIN, at.right - width), window.innerWidth - width - MARGIN);
  const below = at.bottom + 4;
  const fits = below + height <= window.innerHeight - MARGIN;
  const top = fits ? below : Math.max(MARGIN, at.top - height - 4);
  pop.style.left = `${Math.round(left)}px`;
  pop.style.top = `${Math.round(top)}px`;
}

export function closeFileMenu() {
  if (!shown) return;
  const { pop } = shown;
  // Forgotten before it is removed: removing the focused entry fires focusout, which closes too.
  shown = null;
  pop.remove();
  document.removeEventListener("click", onOutside, true);
  document.removeEventListener("keydown", onKey, true);
  window.removeEventListener("scroll", onScroll, true);
  window.removeEventListener("resize", closeFileMenu);
}

function onOutside(ev) {
  if (shown.pop.contains(ev.target)) return;
  // Download again closes the list it opened, rather than asking for it once more.
  if (shown.anchor.contains(ev.target)) ev.stopPropagation();
  closeFileMenu();
}

function onKey(ev) {
  if (ev.key !== "Escape") return;
  const { anchor } = shown;
  closeFileMenu();
  if (anchor.isConnected) anchor.focus({ preventScroll: true });
}

function onScroll(ev) {
  // A scroll event some script fires on the window has the window as its target.
  if (ev.target instanceof Node && shown.pop.contains(ev.target)) return;
  closeFileMenu();
}
