// The panel's stylesheet: the tab icon, the panel, the Gallery's cards and the lightbox.
// The Updates cards and the new-model box bring their own rules; the Rename view adds its
// sheet itself (rename_view.js). Only strings: the panel puts them on the page.

import { NEW_MODEL_CSS } from "./new_model.js";
import { UPDATES_CARD_CSS } from "./updates_card.js";

export const TAB_ICON_CLASS = "cu-tab-icon";
const TAB_ICON_URL = new URL("./icon-monochrome.svg", import.meta.url).href;

/* The panel's two fonts come with the pack (web/fonts/), so opening it asks no other server. */
const FONT_RANGES = {
  "latin-ext":
    "U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+0304, U+0308, U+0329, U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, U+2020, U+20A0-20AB, U+20AD-20C0, U+2113, U+2C60-2C7F, U+A720-A7FF",
  latin:
    "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD",
};
const FONT_FACES = [
  ["IBM Plex Mono", "ibm-plex-mono", 400],
  ["IBM Plex Mono", "ibm-plex-mono", 500],
  ["Space Grotesk", "space-grotesk", 500],
  ["Space Grotesk", "space-grotesk", 700],
]
  .flatMap(([family, file, weight]) =>
    Object.entries(FONT_RANGES).map(([subset, range]) => {
      const url = new URL(`./fonts/${file}-${subset}-${weight}-normal.woff2`, import.meta.url).href;
      return `@font-face { font-family: "${family}"; font-style: normal; font-weight: ${weight}; font-display: swap; src: url("${url}") format("woff2"); unicode-range: ${range}; }`;
    })
  )
  .join("\n    ");

export const PANEL_CSS = `
    ${FONT_FACES}

    .${TAB_ICON_CLASS} {
      display: inline-block;
      width: 1em;
      height: 1em;
      vertical-align: middle;
    }

    @supports ((mask: url("")) or (-webkit-mask: url(""))) {
      .${TAB_ICON_CLASS} {
        background-color: currentColor;
        -webkit-mask: url("${TAB_ICON_URL}") center / contain no-repeat;
        mask: url("${TAB_ICON_URL}") center / contain no-repeat;
      }

      .${TAB_ICON_CLASS}::before {
        content: none !important;
      }
    }

    /* ================================================================
       Civitai Updater — "release ledger" theme.
       Flat warm-ink surfaces, hairline seams, mono data columns.
       Red is reserved for one meaning: a new release exists.
       ================================================================ */

    .sidebar-content-container:has(.cu-root) {
      scrollbar-gutter: stable;
    }

    .cu-root {
      --cu-ink: #131316;
      --cu-slate: #1b1b20;
      --cu-raise: #232329;
      --cu-seam: #2e2e36;
      --cu-seam-strong: #40404b;
      --cu-bone: #eceae4;
      --cu-ash: #a9a6b0;
      --cu-dust: #8b8894;
      --cu-red: #ff4b3e;
      --cu-red-soft: #f2857b;
      --cu-red-dim: rgba(255, 75, 62, 0.12);
      --cu-moss: #93b578;
      --cu-amber: #d2a24c;
      --cu-h-ctl: 26px;
      --cu-h-btn: 30px;
      --cu-radius: 5px;
      --cu-mono: "IBM Plex Mono", "Cascadia Mono", Consolas, ui-monospace, monospace;
      --cu-disp: "Space Grotesk", "Segoe UI", system-ui, sans-serif;
      --cu-body: "Segoe UI", system-ui, -apple-system, sans-serif;
      font-family: var(--cu-body);
      color: var(--cu-bone);
      display: flex;
      flex-direction: column;
      gap: 10px;
      padding: 12px;
      font-size: 12px;
      line-height: 1.45;
      background: var(--cu-ink);
      container: cu-root / inline-size;
    }

    .cu-root ::selection {
      background: var(--cu-red-dim);
    }

    /* ---- Masthead ---- */

    .cu-hero {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      padding: 4px 2px 10px;
      border-bottom: 1px solid var(--cu-seam);
    }

    .cu-hero-title {
      font-family: var(--cu-disp);
      font-size: 14px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.18em;
      color: var(--cu-bone);
      margin: 0;
    }

    .cu-hero-title::after {
      content: ".";
      color: var(--cu-red);
      letter-spacing: 0;
    }

    /* ---- Cards ---- */

    .cu-card {
      border: 1px solid var(--cu-seam);
      border-radius: 6px;
      padding: 11px;
      background: var(--cu-slate);
    }

    .cu-label {
      margin: 10px 0 5px;
      font-family: var(--cu-mono);
      color: var(--cu-dust);
      font-size: 10px;
      font-weight: 500;
      text-transform: uppercase;
      letter-spacing: 0.12em;
    }

    .cu-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      min-height: var(--cu-h-ctl);
      margin-bottom: 9px;
    }

    .cu-head .cu-label {
      margin: 0;
    }

    .cu-small {
      font-size: 11px;
      color: var(--cu-ash);
    }

    .cu-small strong {
      color: var(--cu-bone);
      font-weight: 600;
    }

    .cu-divider {
      border: none;
      border-top: 1px solid var(--cu-seam);
      margin: 10px 0;
    }

    .cu-row {
      display: flex;
      gap: 6px;
      flex-wrap: wrap;
      align-items: center;
    }

    /* ---- Buttons ---- */

    .cu-btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      height: var(--cu-h-btn);
      padding: 0 12px;
      font-family: var(--cu-disp);
      font-weight: 600;
      font-size: 11.5px;
      letter-spacing: 0.015em;
      line-height: 1;
      border: 1px solid var(--cu-seam-strong);
      border-radius: var(--cu-radius);
      background: var(--cu-raise);
      color: var(--cu-bone);
      cursor: pointer;
      white-space: nowrap;
      transition: border-color 0.15s ease, background-color 0.15s ease, color 0.15s ease;
    }

    .cu-btn:hover {
      border-color: var(--cu-dust);
      background: #2a2a31;
    }

    .cu-btn:disabled {
      opacity: 0.35;
      cursor: default;
      pointer-events: none;
    }

    .cu-btn-primary {
      border-color: #e63d31;
      background: linear-gradient(180deg, #ff5749 0%, #f0392c 100%);
      color: #1a0705;
      font-weight: 700;
      box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.24), 0 1px 2px rgba(0, 0, 0, 0.45);
    }

    .cu-btn-primary:hover {
      border-color: #ff6558;
      background: linear-gradient(180deg, #ff6659 0%, #f8483a 100%);
    }

    .cu-btn-primary:active {
      background: linear-gradient(180deg, #ef3e31 0%, #e5342a 100%);
      box-shadow: inset 0 1px 3px rgba(0, 0, 0, 0.35);
    }

    /* Quiet utility action, deliberately subordinate to the lead button. */
    .cu-btn-ghost {
      height: var(--cu-h-ctl);
      padding: 0 10px;
      font-size: 11px;
      font-weight: 500;
      background: transparent;
      border-color: var(--cu-seam);
      color: var(--cu-ash);
    }

    .cu-btn-ghost:hover {
      background: var(--cu-raise);
      border-color: var(--cu-seam-strong);
      color: var(--cu-bone);
    }

    .cu-btn-sm {
      height: var(--cu-h-ctl);
      padding: 0 10px;
      font-size: 11px;
    }

    .cu-text-btn {
      background: none;
      border: none;
      color: var(--cu-ash);
      cursor: pointer;
      font-size: 11px;
      font-weight: 600;
      padding: 2px 0;
      transition: color 0.15s ease;
    }

    a.cu-text-btn {
      text-decoration: none;
    }

    .cu-text-btn:hover {
      color: var(--cu-bone);
      text-decoration: underline;
    }

    /* ---- Header, settings, job bar ---- */

    .cu-root [hidden] {
      display: none !important;
    }

    .cu-gear {
      flex: 0 0 auto;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      box-sizing: border-box;
      width: var(--cu-h-ctl);
      height: var(--cu-h-ctl);
      margin: 0;
      padding: 0;
      border: 1px solid var(--cu-seam-strong);
      border-radius: var(--cu-radius);
      background: var(--cu-raise);
      color: var(--cu-ash);
      font-size: 14px;
      line-height: 1;
      cursor: pointer;
      transition: border-color 0.15s ease, color 0.15s ease;
    }

    .cu-gear:hover,
    .cu-gear[aria-expanded="true"] {
      border-color: var(--cu-dust);
      color: var(--cu-bone);
    }

    .cu-settings-card {
      margin: 0;
    }

    /* The status pill floats over the bottom of the panel, in every tab. Its dock
       has no height and sticks to the bottom of the scrolled area, so the pill
       coming and going never moves anything. */
    .cu-dock {
      position: sticky;
      bottom: 0;
      z-index: 6;
      height: 0;
      pointer-events: none;
    }

    .cu-job-bar {
      position: absolute;
      left: 50%;
      bottom: 12px;
      box-sizing: border-box;
      display: flex;
      align-items: center;
      gap: 8px;
      max-width: calc(100% - 20px);
      height: 32px;
      padding: 0 5px 0 9px;
      border: 1px solid var(--cu-seam-strong);
      border-radius: 16px;
      background: #202026;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.5);
      transform: translateX(-50%);
      pointer-events: auto;
      transition: opacity 0.15s ease, transform 0.15s ease, visibility 0s linear 0s;
    }

    .cu-job-bar.is-hidden {
      opacity: 0;
      visibility: hidden;
      transform: translate(-50%, 6px);
      pointer-events: none;
      transition: opacity 0.15s ease, transform 0.15s ease, visibility 0s linear 0.15s;
    }

    .cu-job-bar .is-off {
      display: none;
    }

    .cu-job-bar .cu-icon-btn {
      border-color: transparent;
      border-radius: 11px;
    }

    .cu-job-bar .cu-icon-btn:hover:not(:disabled) {
      border-color: var(--cu-seam-strong);
    }

    .cu-job-bar .cu-pill-stop {
      color: var(--cu-red-soft);
    }

    .cu-job-text.is-error {
      color: var(--cu-amber);
    }

    .cu-job-text {
      flex: 0 1 auto;
      min-width: 0;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      font-family: var(--cu-mono);
      font-size: 10.5px;
      color: var(--cu-ash);
    }

    /* Both buttons the size of the toolbar's controls: Check for Updates keeps
       its colour, not a bigger size. */
    .cu-action-bar .cu-btn {
      display: block;
      min-width: 0;
      height: var(--cu-h-ctl);
      padding: 0 8px;
      overflow: hidden;
      font-size: 11px;
      text-align: center;
      text-overflow: ellipsis;
      line-height: calc(var(--cu-h-ctl) - 2px);
    }

    .cu-action-bar {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto;
      gap: 6px;
      margin-bottom: 9px;
    }

    /* While a check runs the button is its progress: red fills it left to right
       over a dim red track. Its size never changes. */
    .cu-check-btn.is-checking,
    .cu-check-btn.is-checking:hover,
    .cu-check-btn.is-checking:active {
      cursor: default;
      border-color: rgba(255, 75, 62, 0.55);
      background:
        linear-gradient(180deg, #ff5749 0%, #f0392c 100%) left / var(--cu-check-fill, 0%) 100% no-repeat,
        var(--cu-red-dim);
      color: var(--cu-bone);
      font-variant-numeric: tabular-nums;
      box-shadow: none;
      transition: background-size 600ms ease-out;
    }

    .cu-check-btn.is-checking .cu-check-label {
      text-shadow: 0 1px 2px rgba(0, 0, 0, 0.55);
    }

    /* The ring while the check starts: the same SVG ring as the pill's, drawn
       once and turned whole (its own layer), at the button's left edge so the
       centred label never shifts. */
    .cu-check-ring {
      position: absolute;
      top: 50%;
      left: 9px;
      display: none;
      width: 12px;
      height: 12px;
      margin-top: -6px;
      will-change: transform;
    }

    .cu-check-ring circle {
      fill: none;
      stroke: currentColor;
      stroke-width: 2.5;
      stroke-linecap: round;
      stroke-dasharray: 43.98;
      stroke-dashoffset: 30.79;
    }

    .cu-check-btn.is-spin .cu-check-ring {
      display: block;
      animation: cu-ring-spin 1s linear infinite;
    }

    /* Meanwhile the ⋯ square beside it is the check's Stop. */
    .cu-check-btn.is-checking + .cu-more .cu-btn {
      color: var(--cu-red-soft);
      border-color: rgba(255, 75, 62, 0.45);
    }

    /* The box that asks before checking fresh results again. */
    .cu-dialog {
      /* ComfyUI's own styles take a dialog's margin, which is what centres it. */
      margin: auto;
      max-width: min(340px, calc(100vw - 32px));
      padding: 16px 18px 14px;
      border: 1px solid var(--cu-seam-strong);
      border-radius: 8px;
      background: var(--cu-slate);
      color: var(--cu-bone);
      box-shadow: 0 18px 48px rgba(0, 0, 0, 0.55);
    }

    .cu-dialog::backdrop {
      background: rgba(8, 8, 10, 0.55);
    }

    .cu-dialog-text {
      margin: 0 0 14px;
      font-size: 12.5px;
      line-height: 1.5;
    }

    .cu-dialog-actions {
      display: flex;
      justify-content: flex-end;
      gap: 8px;
    }

    /* Choose source…: the listings holding this very file. */
    .cu-src-dialog {
      position: fixed;
      inset: 0;
      margin: auto;
      height: fit-content;
      max-width: min(560px, calc(100vw - 32px));
      width: 560px;
    }

    .cu-src-name {
      opacity: 0.7;
      word-break: break-all;
    }

    .cu-src-list {
      display: flex;
      flex-direction: column;
      gap: 4px;
      max-height: 300px;
      overflow: auto;
      margin: 0 0 10px;
    }

    .cu-src-row {
      display: grid;
      grid-template-columns: auto 92px 1fr;
      gap: 8px;
      align-items: start;
      padding: 6px 8px;
      border: 1px solid var(--cu-seam-strong);
      border-radius: 6px;
      font-size: 12px;
      cursor: pointer;
    }

    .cu-src-row:has(input:checked) {
      border-color: var(--cu-bone);
    }

    .cu-src-site {
      opacity: 0.75;
    }

    .cu-src-who {
      font-weight: 600;
    }

    .cu-src-now {
      font-size: 10.5px;
      opacity: 0.7;
      text-transform: uppercase;
    }

    .cu-src-file {
      display: block;
      opacity: 0.65;
      font-size: 11px;
      word-break: break-all;
    }

    .cu-src-url {
      width: 100%;
      box-sizing: border-box;
      margin: 0 0 12px;
      padding: 6px 8px;
      border: 1px solid var(--cu-seam-strong);
      border-radius: 6px;
      background: transparent;
      color: inherit;
      font-size: 12px;
    }

    /* The ⋯ button and its menu, which opens under it like the toolbar's. */
    .cu-more {
      position: relative;
    }

    .cu-more .cu-btn {
      min-width: var(--cu-h-ctl);
    }

    .cu-more-menu .cu-filter-panel {
      left: auto;
      right: 0;
      width: max-content;
      max-width: 240px;
      padding: 4px;
    }

    .cu-more-item {
      display: block;
      width: 100%;
      padding: 6px 8px;
      border: 0;
      border-radius: 4px;
      background: none;
      color: var(--cu-bone);
      font: inherit;
      font-size: 11px;
      text-align: left;
      cursor: pointer;
    }

    .cu-more-item:hover:not(:disabled),
    .cu-more-item:focus-visible {
      background: var(--cu-seam);
    }

    .cu-more-item:disabled {
      color: var(--cu-dust);
      cursor: default;
    }

    .cu-job-controls {
      display: flex;
      flex: 0 0 auto;
      gap: 6px;
      align-items: center;
    }

    /* ---- Progress ---- */

    /* A ring that fills; it spins while the total isn't known yet. */
    .cu-ring {
      flex: 0 0 auto;
      width: 16px;
      height: 16px;
      transform: rotate(-90deg);
    }

    .cu-ring-track {
      fill: none;
      stroke: var(--cu-seam-strong);
      stroke-width: 2.5;
    }

    .cu-ring-fill {
      fill: none;
      stroke: var(--cu-red);
      stroke-width: 2.5;
      stroke-linecap: round;
      stroke-dasharray: 50.27;
      stroke-dashoffset: 50.27;
      transition: stroke-dashoffset 200ms linear;
    }

    .cu-ring.is-spin {
      animation: cu-ring-spin 1s linear infinite;
    }

    .cu-ring.is-spin .cu-ring-fill {
      stroke-dashoffset: 37.7;
    }

    @keyframes cu-ring-spin {
      from { transform: rotate(-90deg); }
      to { transform: rotate(270deg); }
    }

    /* Fixed widths and even digits: the numbers change, the pill doesn't wobble. */
    .cu-progress-pct {
      flex: 0 0 auto;
      min-width: 30px;
      font-family: var(--cu-mono);
      font-size: 10px;
      font-variant-numeric: tabular-nums;
      color: var(--cu-bone);
      text-align: right;
    }

    .cu-progress-eta {
      flex: 0 0 auto;
      min-width: 70px;
      font-family: var(--cu-mono);
      font-size: 10px;
      font-variant-numeric: tabular-nums;
      color: var(--cu-ash);
      white-space: nowrap;
    }

    /* ---- Sidecar warnings ---- */

    .cu-sidecar-warnings {
      display: none;
      margin: 2px 0 8px;
    }

    .cu-warning-panel {
      border: 1px solid rgba(210, 162, 76, 0.4);
      border-radius: 5px;
      background: rgba(210, 162, 76, 0.06);
      overflow: hidden;
    }

    .cu-warning-panel > summary {
      padding: 7px 9px;
      color: var(--cu-amber);
      cursor: pointer;
      font-size: 11px;
      font-weight: 600;
      user-select: none;
      list-style: none;
    }

    .cu-warning-panel > summary::-webkit-details-marker {
      display: none;
    }

    .cu-sidecar-warning-list {
      display: flex;
      flex-direction: column;
      gap: 7px;
      padding: 0 9px 9px;
    }

    .cu-sidecar-warning-row {
      border-top: 1px solid rgba(210, 162, 76, 0.2);
      padding-top: 7px;
    }

    .cu-sidecar-warning-name {
      color: var(--cu-bone);
      font-weight: 600;
      overflow-wrap: anywhere;
    }

    .cu-sidecar-warning-message {
      margin-top: 2px;
      color: var(--cu-ash);
      font-size: 11px;
    }

    .cu-sidecar-warning-path {
      display: block;
      margin-top: 4px;
      color: var(--cu-dust);
      font-family: var(--cu-mono);
      font-size: 10px;
      white-space: normal;
      overflow-wrap: anywhere;
    }

    /* ---- Tooltips ---- */

    .cu-tooltip {
      position: relative;
    }

    .cu-tooltip::after {
      content: attr(data-tooltip);
      position: absolute;
      bottom: 130%;
      left: 50%;
      transform: translateX(-50%);
      background: #26262c;
      border: 1px solid var(--cu-seam-strong);
      color: var(--cu-bone);
      padding: 6px 9px;
      border-radius: 4px;
      font-family: var(--cu-body);
      font-size: 10.5px;
      font-weight: 400;
      letter-spacing: 0;
      white-space: normal;
      width: max-content;
      max-width: 220px;
      z-index: 99999;
      pointer-events: none;
      opacity: 0;
      transition: opacity 0.12s ease;
      box-shadow: 0 4px 16px rgba(0, 0, 0, 0.55);
      line-height: 1.35;
      text-transform: none;
      text-align: left;
    }

    .cu-tooltip:hover::after {
      opacity: 1;
    }

    .cu-info-trigger {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 14px;
      height: 14px;
      border-radius: 50%;
      background: var(--cu-raise);
      color: var(--cu-dust);
      font-size: 10px;
      cursor: help;
      margin-left: 6px;
      vertical-align: middle;
      transition: color 0.15s ease, background-color 0.15s ease;
    }

    .cu-info-trigger:hover {
      background: var(--cu-seam-strong);
      color: var(--cu-bone);
    }

    /* ---- Status line ---- */

    /* The error shows in the status row; this copy is for screen readers and takes no room. */
    .cu-status {
      position: absolute;
      width: 1px;
      height: 1px;
      overflow: hidden;
      clip-path: inset(50%);
      white-space: nowrap;
    }

    /* ---- Scan report ---- */

    .cu-scan-report {
      display: none;
      margin-bottom: 8px;
      border: 1px solid var(--cu-seam);
      border-radius: 5px;
      background: var(--cu-ink);
      padding: 8px 10px;
    }

    .cu-scan-report.is-visible {
      display: block;
    }

    /* ---- Results header ---- */

    .cu-summary {
      font-family: var(--cu-mono);
      font-size: 10.5px;
      color: var(--cu-ash);
      margin-bottom: 8px;
    }

    /* ---- Loading: a bar sweeping under the tabs ---- */

    .cu-loading-bar {
      position: relative;
      height: 2px;
      margin: -6px 0 6px;
      overflow: hidden;
      border-radius: 1px;
      visibility: hidden;
    }

    .cu-loading-bar.is-on {
      visibility: visible;
    }

    .cu-loading-bar::after {
      content: "";
      position: absolute;
      inset: 0 auto 0 0;
      width: 35%;
      background: linear-gradient(90deg, transparent, var(--cu-red-soft), transparent);
    }

    /* Only while it shows: a hidden bar would keep sweeping for nothing. */
    .cu-loading-bar.is-on::after {
      animation: cu-sweep 2.6s cubic-bezier(0.45, 0, 0.55, 1) infinite;
    }

    @keyframes cu-sweep {
      from { transform: translateX(-100%); }
      to { transform: translateX(300%); }
    }

    .cu-loading-note {
      display: flex;
      align-items: center;
      gap: 8px;
      font-family: var(--cu-mono);
      font-size: 10.5px;
      color: var(--cu-ash);
      padding: 10px 0;
    }

    .cu-spinner {
      width: 12px;
      height: 12px;
      border-radius: 50%;
      border: 2px solid var(--cu-seam-strong);
      border-top-color: var(--cu-red-soft);
      animation: cu-spin 1.6s linear infinite;
    }

    @keyframes cu-spin {
      to { transform: rotate(360deg); }
    }

    /* ---- Updates / Issues switch ---- */

    .cu-view-switch {
      display: grid;
      grid-auto-flow: column;
      grid-auto-columns: 1fr;
      margin-bottom: 8px;
      border: 1px solid var(--cu-seam-strong);
      border-radius: var(--cu-radius);
      overflow: hidden;
    }

    .cu-view-tab {
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 7px;
      height: var(--cu-h-ctl);
      margin: 0;
      padding: 0 8px;
      border: 0;
      background: transparent;
      color: var(--cu-ash);
      font-family: var(--cu-body);
      font-size: 11px;
      cursor: pointer;
      transition: background-color 120ms ease, color 120ms ease;
    }

    .cu-view-tab + .cu-view-tab {
      border-left: 1px solid var(--cu-seam-strong);
    }

    .cu-view-tab:hover {
      color: var(--cu-bone);
    }

    .cu-view-tab[aria-selected="true"] {
      background: var(--cu-raise);
      color: var(--cu-bone);
    }

    .cu-view-tab .pi {
      font-size: 12px;
    }

    .cu-view-count {
      font-family: var(--cu-mono);
      font-size: 10px;
      font-variant-numeric: tabular-nums;
      color: var(--cu-dust);
    }

    .cu-view-tab[data-view="updates"][aria-selected="true"] .cu-view-count {
      color: var(--cu-red-soft);
    }

    .cu-view-tab[data-view="issues"][aria-selected="true"] .cu-view-count {
      color: var(--cu-amber);
    }

    /* ---- Checkbox and radio: drawn, not inherited from the platform ---- */

    .cu-root input[type="checkbox"],
    .cu-root input[type="radio"] {
      -webkit-appearance: none;
      appearance: none;
      display: inline-grid;
      place-content: center;
      box-sizing: border-box;
      width: 13px;
      height: 13px;
      margin: 0;
      flex: 0 0 auto;
      border: 1px solid var(--cu-seam-strong);
      border-radius: 3px;
      background: var(--cu-ink);
      cursor: pointer;
      transition: background-color 120ms ease, border-color 120ms ease;
    }

    .cu-root input[type="radio"] {
      border-radius: 50%;
    }

    .cu-root input[type="checkbox"]:hover,
    .cu-root input[type="radio"]:hover {
      border-color: var(--cu-dust);
    }

    .cu-root input[type="checkbox"]:checked,
    .cu-root input[type="radio"]:checked {
      border-color: #b7b4bd;
    }

    .cu-root input[type="checkbox"]:checked {
      background: #b7b4bd;
    }

    .cu-root input[type="checkbox"]::after {
      content: "";
      width: 3px;
      height: 6px;
      margin-top: -2px;
      border: solid var(--cu-ink);
      border-width: 0 1.6px 1.6px 0;
      transform: rotate(45deg) scale(0);
      transition: transform 120ms ease;
    }

    .cu-root input[type="checkbox"]:checked::after {
      transform: rotate(45deg) scale(1);
    }

    .cu-root input[type="radio"]::after {
      content: "";
      width: 5px;
      height: 5px;
      border-radius: 50%;
      background: #b7b4bd;
      transform: scale(0);
      transition: transform 120ms ease;
    }

    .cu-root input[type="radio"]:checked::after {
      transform: scale(1);
    }

    /* ---- Toolbar: 🔍, Filter, Sort, ⓘ ---- */

    .cu-tb {
      position: relative;
      margin-bottom: 9px;
    }

    .cu-tb-row {
      display: flex;
      align-items: center;
      gap: 6px;
    }

    .cu-tb-end {
      display: flex;
      align-items: center;
      gap: 6px;
      margin-left: auto;
    }

    .cu-tb-btn {
      display: inline-flex;
      align-items: center;
      flex: 0 1 auto;
      box-sizing: border-box;
      height: var(--cu-h-ctl);
      min-width: 0;
      margin: 0;
      padding: 0 9px 0 8px;
      border: 1px solid var(--cu-seam-strong);
      border-radius: var(--cu-radius);
      background: var(--cu-raise);
      color: var(--cu-bone);
      font-family: var(--cu-body);
      font-size: 11px;
      line-height: 1;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      cursor: pointer;
      transition: border-color 0.15s ease;
    }

    .cu-tb-btn:hover {
      border-color: var(--cu-dust);
    }

    .cu-tb-btn[aria-expanded="true"] {
      border-color: var(--cu-dust);
      background: #26262d;
    }

    /* A search that is hiding things stays lit, with its text. */
    .cu-tb-btn[data-active] {
      border-color: rgba(147, 181, 120, 0.55);
      color: var(--cu-moss);
    }

    /* Icon buttons: a square, or wider when a search shows its text. A dot marks
       a filter or search that narrows the list. */
    .cu-tb-icon {
      position: relative;
      justify-content: center;
      min-width: var(--cu-h-ctl);
      padding: 0 7px;
      overflow: visible;
    }

    .cu-tb-icon .pi {
      font-size: 12px;
    }

    .cu-tb-icon[data-active]::after {
      content: "";
      position: absolute;
      top: 3px;
      right: 3px;
      width: 5px;
      height: 5px;
      border-radius: 50%;
      background: var(--cu-moss);
    }

    .cu-tb-query {
      margin-left: 6px;
      min-width: 0;
      overflow: hidden;
      text-overflow: ellipsis;
      font-family: var(--cu-mono);
      font-size: 10px;
    }

    .cu-tb-info {
      flex: 0 0 auto;
      justify-content: center;
      width: var(--cu-h-ctl);
      margin-left: auto;
      padding: 0;
      color: var(--cu-ash);
    }

    .cu-tb-field {
      display: block;
      box-sizing: border-box;
      width: 100%;
      height: var(--cu-h-ctl);
      margin: 6px 0 0;
      padding: 0 9px 0 8px;
      border: 1px solid var(--cu-seam-strong);
      border-radius: var(--cu-radius);
      background: var(--cu-raise);
      color: var(--cu-bone);
      font-family: var(--cu-body);
      font-size: 11px;
      transition: border-color 0.15s ease;
    }

    .cu-tb-field::placeholder {
      color: var(--cu-dust);
    }

    .cu-tb-field:hover,
    .cu-root .cu-tb-field:focus {
      outline: none;
      border-color: var(--cu-dust);
    }

    .cu-tb-title {
      margin: 0 0 5px;
      font-family: var(--cu-mono);
      color: var(--cu-dust);
      font-size: 10px;
      font-weight: 500;
      text-transform: uppercase;
      letter-spacing: 0.12em;
    }

    .cu-tb-section + .cu-tb-section {
      margin-top: 9px;
      padding-top: 9px;
      border-top: 1px solid var(--cu-seam);
    }

    .cu-tb-menu .cu-filter-panel {
      max-height: min(70vh, 440px);
      overflow: auto;
    }

    .cu-tb-menu[data-tb-menu="info"] .cu-filter-panel {
      display: flex;
      flex-direction: column;
      gap: 6px;
      left: auto;
      right: 0;
      width: max-content;
    }

    .cu-tb-line {
      font-family: var(--cu-mono);
      font-size: 10.5px;
      color: var(--cu-ash);
      overflow-wrap: anywhere;
    }

    .cu-tb-act {
      align-self: flex-start;
      margin-top: 2px;
    }

    .cu-filter-panel {
      position: absolute;
      z-index: 5;
      top: calc(100% + 4px);
      left: 0;
      min-width: 180px;
      max-width: 260px;
      border: 1px solid var(--cu-seam-strong);
      border-radius: 6px;
      background: #202026;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.5);
      padding: 8px;
      animation: cu-fade-in 0.12s ease-out;
    }

    @keyframes cu-fade-in {
      from { opacity: 0; }
      to { opacity: 1; }
    }

    .cu-filter-actions {
      display: flex;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: 6px;
    }

    .cu-filter-options {
      display: flex;
      flex-direction: column;
      gap: 4px;
      max-height: 220px;
      overflow: auto;
    }

    .cu-filter-option {
      display: flex;
      align-items: center;
      gap: 6px;
      font-size: 11px;
      color: var(--cu-bone);
      cursor: pointer;
    }

    .cu-filter-empty {
      font-size: 10.5px;
      color: var(--cu-dust);
    }

    /* ---- Results list: a grid of cards (UPDATES_CARD_CSS, at the end) ---- */

    .cu-empty {
      color: var(--cu-dust);
      font-size: 11.5px;
      padding: 4px 0;
    }

    /* ---- Result cards ---- */

    .cu-item {
      display: grid;
      grid-template-columns: 56px 1fr;
      gap: 10px;
      border: 1px solid var(--cu-seam);
      border-radius: 5px;
      padding: 8px;
      background: rgba(0, 0, 0, 0.18);
      transition: border-color 0.15s ease;
    }

    .cu-item:hover {
      border-color: var(--cu-seam-strong);
    }

    .cu-thumb {
      width: 56px;
      height: 56px;
      border-radius: 4px;
      overflow: hidden;
      background: var(--cu-raise);
      border: 1px solid var(--cu-seam);
      flex-shrink: 0;
      cursor: zoom-in;
      position: relative;
    }

    .cu-thumb::after {
      content: "";
      position: absolute;
      inset: 0;
      background: rgba(0, 0, 0, 0.35);
      opacity: 0;
      transition: opacity 150ms;
      pointer-events: none;
    }

    .cu-thumb:hover::after {
      opacity: 1;
    }

    .cu-thumb img,
    .cu-thumb video {
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
    }

    .cu-thumb-empty {
      width: 100%;
      height: 100%;
      display: flex;
      align-items: center;
      justify-content: center;
      color: var(--cu-dust);
      font-family: var(--cu-mono);
      font-size: 10px;
      text-align: center;
    }

    .cu-item-body {
      min-width: 0;
    }

    /* Model header: name owns the full row, type sits at the right edge. */

    .cu-item-header {
      margin-bottom: 5px;
    }

    .cu-ver-row.cu-ver-row-model {
      display: flex;
      align-items: baseline;
      gap: 8px;
    }

    .cu-ver-row-model .cu-ver-date,
    .cu-ver-row-model .cu-ver-base {
      display: none;
    }

    .cu-ver-label.cu-ver-label-model {
      order: 2;
      margin-left: auto;
      flex-shrink: 0;
      padding: 0;
      background: transparent;
      border: 0;
      overflow: visible;
    }

    .cu-ver-label.cu-ver-label-model::before {
      content: none;
    }

    .cu-ver-row-model .cu-ver-main {
      order: 1;
      min-width: 0;
      flex: 1 1 auto;
    }

    .cu-item-header h4 {
      flex: 1 1 auto;
      margin: 0;
      font-family: var(--cu-disp);
      font-size: 12.5px;
      font-weight: 500;
      letter-spacing: 0.01em;
      color: var(--cu-bone);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      min-width: 0;
    }

    .cu-type-pill {
      display: inline-block;
      font-family: var(--cu-mono);
      font-size: 10px;
      font-weight: 500;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: var(--cu-dust);
      border: 1px solid var(--cu-seam);
      border-radius: 3px;
      padding: 2px 5px;
      line-height: 1.2;
    }

    .cu-creator {
      font-size: 10.5px;
      color: var(--cu-dust);
      font-weight: 400;
      white-space: nowrap;
      flex-shrink: 0;
    }

    /* In the card header the model name wins the fight for space. */

    .cu-ver-row-model .cu-creator {
      flex: 0 1 auto;
      min-width: 0;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    /* A card the running check has not re-checked yet: dimmed until it is. */
    .cu-item.is-provisional {
      opacity: 0.42;
    }

    /* ---- The rail (Rename's cards) ----
       Each file's line is a dot on a shared rail: hollow = saved, dust ring = an info
       file alone, amber = an issue, dashed = found outside Civitai. */

    .cu-versions {
      container: cu-vers / inline-size;
      position: relative;
      display: flex;
      flex-direction: column;
      gap: 6px;
      margin-bottom: 3px;
      font-size: 11px;
    }

    .cu-versions::before {
      content: "";
      position: absolute;
      left: 3px;
      top: 9px;
      bottom: 9px;
      width: 1px;
      background: var(--cu-seam);
    }

    /* Rename sets the columns of its lines (.cu-rn-line). */
    .cu-ver-row {
      display: grid;
      align-items: center;
      gap: 6px;
    }

    /* The sidebar is not the viewport: adapt columns to the panel width. */

    @container cu-root (max-width: 430px) {
      .cu-versions .cu-ver-base {
        display: none;
      }
    }

    .cu-ver-label {
      position: relative;
      display: flex;
      align-items: center;
      font-family: var(--cu-mono);
      font-size: 10px;
      font-weight: 500;
      text-transform: uppercase;
      letter-spacing: 0.07em;
      white-space: nowrap;
      overflow: hidden;
    }

    .cu-ver-label::before {
      content: "";
      flex-shrink: 0;
      width: 7px;
      height: 7px;
      border-radius: 50%;
      margin-right: 7px;
      background: var(--cu-slate);
      border: 1.5px solid var(--cu-dust);
      box-sizing: border-box;
    }

    a.cu-ver-label.cu-rn-found-link {
      text-decoration: none;
      cursor: pointer;
    }

    a.cu-ver-label.cu-rn-found-link:hover {
      text-decoration: underline;
    }

    .cu-ver-label[data-role="saved"],
    .cu-ver-label[data-role="nomatch"] {
      color: var(--cu-ash);
    }

    .cu-ver-label[data-role="saved"]::before {
      border-color: #b7b4bd;
    }

    .cu-ver-label[data-role="nomatch"]::before {
      border-style: dashed;
      border-color: var(--cu-ash);
    }

    .cu-ver-label[data-role="metadata"] {
      color: var(--cu-dust);
    }

    /* Issues are amber, never red: red means a new release exists. */
    .cu-ver-label[data-role="duplicate"],
    .cu-ver-label[data-role="error"] {
      color: var(--cu-amber);
    }

    .cu-ver-label[data-role="duplicate"]::before,
    .cu-ver-label[data-role="error"]::before {
      background: var(--cu-amber);
      border-color: var(--cu-amber);
    }

    /* The reason sits under its row, aligned with the columns after the label. */

    .cu-issue-msg {
      margin: -3px 0 1px 78px;
      font-family: var(--cu-mono);
      font-size: 10px;
      line-height: 1.4;
      color: var(--cu-dust);
      overflow-wrap: anywhere;
    }

    .cu-ver-date,
    .cu-ver-base {
      font-family: var(--cu-mono);
      font-variant-numeric: tabular-nums;
      font-size: 10px;
      color: var(--cu-dust);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .cu-ver-main {
      position: relative;
      min-width: 0;
      display: flex;
      align-items: center;
      gap: 6px;
      overflow: hidden;
    }

    .cu-ver-link {
      color: var(--cu-red-soft);
      cursor: pointer;
      text-decoration: none;
      transition: color 100ms;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      min-width: 0;
      flex: 1 1 auto;
    }

    .cu-ver-link:hover {
      color: var(--cu-red);
      text-decoration: underline;
    }

    /* Saved rows: the name copies a file path, it doesn't open Civitai. */

    .cu-copy-path {
      color: var(--cu-ash);
      border-bottom: 1px dotted var(--cu-seam-strong);
    }

    .cu-copy-path:hover {
      color: var(--cu-bone);
      text-decoration: none;
      border-bottom-color: var(--cu-dust);
    }

    /* Self-contained (no panel tokens) so it also renders in the lightbox. */

    .cu-buzz {
      font-family: "IBM Plex Mono", "Cascadia Mono", Consolas, ui-monospace, monospace;
      font-size: 10px;
      font-weight: 500;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      color: #d2a24c;
      background: rgba(210, 162, 76, 0.07);
      border: 1px dashed rgba(210, 162, 76, 0.5);
      border-radius: 3px;
      padding: 1px 5px;
      white-space: nowrap;
      flex: 0 0 auto;
    }

    .cu-buzz[data-paid="permanent"] {
      border-style: solid;
      background: rgba(210, 162, 76, 0.16);
    }

    .cu-lb-vname .cu-buzz {
      margin-left: 6px;
      vertical-align: 1px;
    }

    .cu-inline-btn {
      border: 1px solid var(--cu-seam-strong);
      background: transparent;
      color: var(--cu-dust);
      border-radius: 4px;
      font-family: var(--cu-body);
      font-size: 10px;
      padding: 1px 7px;
      cursor: pointer;
      white-space: nowrap;
      flex: 0 0 auto;
      transition: color 0.15s ease, border-color 0.15s ease;
    }

    .cu-inline-btn:hover {
      border-color: var(--cu-dust);
      color: var(--cu-bone);
    }

    /* One slot, one width: every state fits two icon buttons, or the percentage and a button. */
    .cu-dl {
      display: block;
      width: 72px;
      height: 22px;
      flex: 0 0 72px;
    }

    .cu-icon-btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      box-sizing: border-box;
      width: 24px;
      height: 22px;
      padding: 0;
      border: 1px solid var(--cu-seam-strong);
      background: transparent;
      color: var(--cu-dust);
      border-radius: 4px;
      font-size: 11px;
      line-height: 1;
      cursor: pointer;
      flex: 0 0 24px;
      transition: color 0.15s ease, border-color 0.15s ease;
    }

    .cu-icon-btn:hover:not(:disabled):not([data-offline]) {
      border-color: var(--cu-dust);
      color: var(--cu-bone);
    }

    .cu-icon-btn:disabled {
      cursor: default;
    }

    .cu-icon-btn[data-confirm] {
      border-color: var(--cu-red);
      color: var(--cu-red);
      background: var(--cu-red-dim);
    }

    .cu-dl-icon {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 24px;
      height: 22px;
      flex: 0 0 24px;
      font-size: 11px;
      color: var(--cu-dust);
    }

    .cu-dl-icon.is-warn {
      color: var(--cu-amber);
    }

    .cu-dl-icon.is-done {
      color: var(--cu-moss);
    }

    /* A download in the button's place: a ring that fills, spinning while it starts
       and while the file is checked. */
    .cu-dl-ring {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      flex: 0 0 24px;
      width: 24px;
      height: 22px;
    }

    .cu-dl-ring svg {
      width: 14px;
      height: 14px;
      transform: rotate(-90deg);
    }

    .cu-dl-ring-track {
      fill: none;
      stroke: var(--cu-seam-strong);
      stroke-width: 2.5;
    }

    .cu-dl-ring-fill {
      fill: none;
      stroke: var(--cu-moss);
      stroke-width: 2.5;
      stroke-linecap: round;
      stroke-dasharray: 43.98;
      transition: stroke-dashoffset 0.4s linear;
    }

    .cu-dl-ring.is-spin svg {
      animation: cu-ring-spin 0.9s linear infinite;
    }

    /* ---- Pagination ---- */

    .cu-pagination {
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 10px;
      margin-top: 8px;
    }

    .cu-page-btn {
      background: var(--cu-raise);
      border: 1px solid var(--cu-seam-strong);
      border-radius: 4px;
      color: var(--cu-bone);
      cursor: pointer;
      font-size: 13px;
      width: 24px;
      height: 24px;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 0;
      line-height: 1;
      transition: border-color 0.15s ease;
    }

    .cu-page-btn:hover {
      border-color: var(--cu-dust);
    }

    .cu-page-btn:disabled {
      opacity: 0.3;
      cursor: default;
      pointer-events: none;
    }

    .cu-page-info {
      font-family: var(--cu-mono);
      font-size: 10.5px;
      color: var(--cu-ash);
    }

    /* ---- Settings: scope chips + options ---- */

    .cu-chip {
      border: 1px solid var(--cu-seam-strong);
      border-radius: 4px;
      padding: 3px 7px;
      display: inline-flex;
      gap: 5px;
      align-items: center;
      background: var(--cu-raise);
      color: var(--cu-ash);
      font-size: 11px;
      cursor: pointer;
      transition: border-color 0.15s ease, color 0.15s ease;
    }

    .cu-chip:hover {
      border-color: var(--cu-dust);
      color: var(--cu-bone);
    }

    .cu-option {
      display: flex;
      align-items: center;
      gap: 6px;
      color: var(--cu-ash);
      font-size: 11.5px;
      cursor: pointer;
      margin: 4px 0;
    }

    .cu-settings-body {
      margin-top: 8px;
    }

    /* ---- Resolved roots ---- */

    .cu-roots-sum {
      font-family: var(--cu-mono);
      font-size: 10px;
      color: var(--cu-dust);
    }

    .cu-roots {
      display: flex;
      flex-direction: column;
      gap: 4px;
      margin-top: 6px;
      font-family: var(--cu-mono);
      font-size: 10px;
      color: var(--cu-ash);
    }

    .cu-root-row {
      display: grid;
      grid-template-columns: 80px 1fr;
      gap: 6px;
      padding-bottom: 4px;
      border-bottom: 1px solid var(--cu-seam);
      overflow-wrap: anywhere;
    }

    .cu-root-type {
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: var(--cu-dust);
      font-size: 10px;
    }

    /* ---- Group bands ----
       Hierarchy is carried by weight and colour, not indentation: a sidebar
       has no horizontal room to spend on nesting. */

    .cu-group-head-wrap {
      margin: 13px 0 1px;
    }

    .cu-results > .cu-group-head-wrap:first-child {
      margin-top: 1px;
    }

    .cu-group-head,
    .cu-subgroup-head {
      display: flex;
      align-items: center;
      gap: 7px;
      width: 100%;
      padding: 0 0 5px 0;
      background: none;
      border: none;
      cursor: pointer;
      text-align: left;
      color: inherit;
    }

    .cu-group-head {
      border-bottom: 1px solid var(--cu-seam-strong);
    }

    .cu-group-caret {
      flex: 0 0 auto;
      font-size: 10px;
      line-height: 1;
      color: var(--cu-dust);
      transition: transform 140ms ease;
    }

    [data-collapsed="true"] .cu-group-caret {
      transform: rotate(-90deg);
    }

    .cu-group-name {
      font-family: var(--cu-mono);
      font-size: 10px;
      font-weight: 500;
      text-transform: uppercase;
      letter-spacing: 0.14em;
      color: var(--cu-bone);
    }

    .cu-group-count,
    .cu-subgroup-count {
      margin-left: auto;
      font-family: var(--cu-mono);
      font-size: 10px;
      color: var(--cu-dust);
      white-space: nowrap;
    }

    /* The count of waiting releases keeps the release colour. */
    .cu-group-count b {
      font-weight: 500;
      color: var(--cu-red-soft);
    }

    .cu-group-cont {
      font-family: var(--cu-mono);
      font-size: 10px;
      letter-spacing: 0.08em;
      color: var(--cu-dust);
      border: 1px solid var(--cu-seam-strong);
      border-radius: 3px;
      padding: 0 4px;
      line-height: 1.5;
    }

    .cu-subgroup-head-wrap {
      margin: 9px 0 0;
      padding-left: 9px;
      border-left: 1px solid var(--cu-seam);
    }

    .cu-subgroup-name {
      font-family: var(--cu-mono);
      font-size: 10px;
      letter-spacing: 0.08em;
      color: var(--cu-ash);
    }

    .cu-group-head:hover .cu-group-name,
    .cu-subgroup-head:hover .cu-subgroup-name {
      color: #ffffff;
    }

    .cu-mature-note {
      margin-top: 10px;
      font-family: var(--cu-mono);
      font-size: 10px;
      color: var(--cu-dust);
    }

    /* ---- Mature previews: blur the picture, never the information ---- */

    .cu-item[data-mature="blur"] .cu-thumb img,
    .cu-item[data-mature="blur"] .cu-thumb video {
      filter: blur(10px) saturate(0.6);
      transform: scale(1.06);
    }

    .cu-item[data-mature="blur"] .cu-thumb::before {
      content: "MATURE";
      position: absolute;
      inset: auto 0 4px 0;
      z-index: 1;
      text-align: center;
      font-family: var(--cu-mono);
      font-size: 10px;
      letter-spacing: 0.09em;
      color: var(--cu-bone);
      text-shadow: 0 1px 3px rgba(0, 0, 0, 0.9);
      pointer-events: none;
    }

    /* ---- Gallery ----
       The Updates look: the summary line, one control, the group bands. Every
       box has a fixed size, so a card without a preview or a creator is as tall
       as the rest, and a thumbnail arriving late moves nothing. */

    .cu-g-top {
      margin-bottom: 9px;
    }

    /* The type switch, the note, the marks, the version chip and its list, folding. */
    .cu-g-types { display: flex; gap: 14px; margin-bottom: 9px; }
    .cu-g-type { padding: 0 0 3px; background: none; border: none; border-bottom: 1px solid transparent; color: var(--cu-dust); font-family: var(--cu-mono); font-size: 10px; letter-spacing: 0.12em; text-transform: uppercase; cursor: pointer; }
    .cu-g-type:hover { color: var(--cu-bone); }
    .cu-g-type[aria-pressed="true"] { color: var(--cu-bone); border-bottom-color: var(--cu-seam-strong); }
    .cu-g-note { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-bottom: 9px; }
    .cu-g-note:empty { display: none; }
    .cu-g .cu-g-band-head:hover .cu-group-name { color: #ffffff; }
    .cu-g-band:not([data-workflow="true"]) .cu-g-fit { visibility: hidden; }
    .cu-g-band[data-folded] .cu-g-grid { display: none; }
    .cu-g-card[data-mark="on"] .cu-g-pick { border-color: rgba(147, 181, 120, 0.55); }
    .cu-g-layer { position: absolute; inset: 0 0 auto 0; aspect-ratio: 3 / 4; pointer-events: none; }
    /* The versions pill matches the type pill; its list is the panel's own menu. */
    .cu-g-vers { position: absolute; right: 6px; top: 34px; pointer-events: auto; display: inline-flex; align-items: center; gap: 4px; box-sizing: border-box; height: 22px; padding: 0 8px; border: 0; border-radius: 11px; background: rgba(19, 19, 22, 0.72); color: var(--cu-bone); font-family: var(--cu-mono); font-size: 10px; line-height: 1; cursor: pointer; }
    .cu-g-vers .pi { font-size: 9px; color: var(--cu-ash); }
    .cu-g-vers:hover, .cu-g-vers:focus-visible, .cu-g-vers[aria-expanded="true"] { background: rgba(19, 19, 22, 0.92); }
    .cu-g-vmenu { position: absolute; z-index: 3; top: 60px; right: 6px; left: 6px; max-height: calc(100% - 66px); box-sizing: border-box; display: flex; flex-direction: column; padding: 4px; overflow: auto; border: 1px solid var(--cu-seam-strong); border-radius: 6px; background: #202026; box-shadow: 0 8px 24px rgba(0, 0, 0, 0.5); animation: cu-fade-in 0.12s ease-out; }
    .cu-g-vitem { display: flex; align-items: center; gap: 6px; padding: 6px 8px; border: 0; border-radius: 4px; background: none; color: var(--cu-bone); font-family: var(--cu-body); font-size: 11px; text-align: left; cursor: pointer; }
    .cu-g-vitem:hover, .cu-g-vitem:focus-visible { background: var(--cu-seam); }
    .cu-g-vcheck { flex: 0 0 auto; font-size: 10px; color: var(--cu-moss); visibility: hidden; }
    .cu-g-vitem[aria-current="true"] .cu-g-vcheck { visibility: visible; }
    .cu-g-vname { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .cu-g-vdate { flex: 0 0 auto; font-family: var(--cu-mono); font-size: 10px; color: var(--cu-dust); }
    /* The picker: which Prompt + LoRAs node a click goes to, in the version chip's look. */
    .cu-g-dest-wrap { position: relative; display: inline-block; flex: 0 1 auto; min-width: 0; max-width: 100%; vertical-align: top; }
    /* The base filter, beside the picker: pressed, it lists only the workflow's base. */
    .cu-g-only { display: inline-flex; flex: 0 0 auto; align-items: center; gap: 5px; box-sizing: border-box; height: 22px; padding: 0 9px; border: 1px solid var(--cu-seam); border-radius: 11px; background: transparent; color: var(--cu-dust); font-family: var(--cu-mono); font-size: 10px; line-height: 1; white-space: nowrap; cursor: pointer; }
    .cu-g-only .pi { font-size: 8px; }
    .cu-g-only:hover, .cu-g-only:focus-visible { border-color: var(--cu-seam-strong); color: var(--cu-bone); }
    .cu-g-only[aria-pressed="true"] { border-color: rgba(147, 181, 120, 0.55); background: var(--cu-raise); color: var(--cu-bone); }
    .cu-g-only[aria-pressed="true"] .pi { color: var(--cu-moss); }
    /* A card's version list may reach past the card, so a long name shows whole. */
    .cu-g-card > .cu-g-vmenu { left: auto; width: max-content; min-width: calc(100% - 12px); }
    .cu-g-dest { display: inline-flex; align-items: center; gap: 6px; box-sizing: border-box; max-width: 100%; height: 22px; padding: 0 9px; border: 1px solid var(--cu-seam); border-radius: 11px; background: var(--cu-raise); color: var(--cu-bone); font-family: var(--cu-mono); font-size: 10px; line-height: 1; cursor: pointer; }
    .cu-g-dest:hover, .cu-g-dest:focus-visible, .cu-g-dest[aria-expanded="true"] { border-color: var(--cu-seam-strong); }
    .cu-g-dest-lead { flex: 0 0 auto; color: var(--cu-dust); font-size: 10px; letter-spacing: 0.12em; text-transform: uppercase; }
    .cu-g-dest-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .cu-g-dest .pi { flex: 0 0 auto; font-size: 8px; color: var(--cu-ash); }
    .cu-g-dmenu { top: calc(100% + 4px); right: auto; left: 0; z-index: 20; width: max-content; min-width: 100%; max-width: min(320px, 90vw); max-height: 280px; }

    .cu-g-error {
      padding: 6px 9px;
      border-left: 2px solid var(--cu-amber);
      color: var(--cu-amber);
      font-size: 11px;
      overflow-wrap: anywhere;
    }

    .cu-g-band {
      display: flex;
      flex-direction: column;
      gap: 6px;
    }

    .cu-g-bands > .cu-g-band:first-child > .cu-group-head-wrap {
      margin-top: 1px;
    }

    .cu-g .cu-g-band-head .cu-group-name {
      min-width: 0;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      color: var(--cu-bone);
    }

    /* With a connected model, the bases that don't fit it step back. */
    .cu-g .cu-g-band[data-quiet] .cu-group-name {
      color: var(--cu-ash);
    }

    .cu-g-fit {
      flex: 0 0 auto;
      font-family: var(--cu-mono);
      font-size: 10px;
      letter-spacing: 0.08em;
      color: var(--cu-moss);
      border: 1px solid rgba(147, 181, 120, 0.35);
      border-radius: 3px;
      background: rgba(147, 181, 120, 0.07);
      padding: 0 4px;
      line-height: 1.5;
    }

    .cu-g-grid {
      display: grid;
      /* Two beside each other even in the narrowest sidebar. */
      grid-template-columns: repeat(auto-fill, minmax(min(140px, calc(50% - 3px)), 1fr));
      gap: 6px;
      align-items: start;
    }

    .cu-g-card {
      position: relative;
      min-width: 0;
    }

    /* The face only shows; Add is the button that puts the model in the workflow. */
    .cu-g-pick {
      position: relative;
      display: block;
      aspect-ratio: 3 / 4;
      box-sizing: border-box;
      width: 100%;
      margin: 0;
      padding: 0;
      border: 1px solid var(--cu-seam);
      border-radius: 5px;
      background: rgba(0, 0, 0, 0.18);
      color: inherit;
      font: inherit;
      text-align: left;
      overflow: hidden;
      /* Off screen it is not drawn: a search over thousands of cards stays quick. */
      content-visibility: auto;
      transition: border-color 0.15s ease;
    }

    /* Not on this drive: dimmed, and it can't be added to a prompt. */
    .cu-g-card[data-missing] .cu-g-pick {
      opacity: 0.45;
      cursor: default;
    }

    /* The whole card is the picture; what it says lies over it. */
    .cu-g-thumb {
      position: absolute;
      inset: 0;
      display: block;
      overflow: hidden;
      background: var(--cu-raise);
    }

    .cu-g-thumb img {
      position: absolute;
      inset: 0;
      display: block;
      width: 100%;
      height: 100%;
      object-fit: cover;
    }

    /* Mature: the picture only; what lies over it stays readable. */
    .cu-g-card[data-mature="blur"] .cu-g-thumb img {
      filter: blur(16px) saturate(0.6);
      transform: scale(1.12);
    }

    .cu-g-noimg {
      position: absolute;
      inset: 0;
      display: flex;
      align-items: center;
      justify-content: center;
      box-sizing: border-box;
      padding: 10px;
      overflow: hidden;
      color: var(--cu-dust);
      font-family: var(--cu-mono);
      font-size: 10px;
      line-height: 1.4;
      text-align: center;
      overflow-wrap: anywhere;
    }

    /* Top row: the pill. The right is left to the link out. */
    .cu-g-pills {
      position: absolute;
      top: 6px;
      left: 6px;
      right: 34px;
      display: flex;
      align-items: center;
      gap: 4px;
      pointer-events: none;
    }

    .cu-g-pill {
      box-sizing: border-box;
      flex: 0 1 auto;
      min-width: 0;
      height: 22px;
      padding: 0 9px;
      overflow: hidden;
      border-radius: 11px;
      background: rgba(19, 19, 22, 0.72);
      color: var(--cu-bone);
      font-family: var(--cu-mono);
      font-size: 10px;
      line-height: 22px;
      white-space: nowrap;
      text-overflow: ellipsis;
    }

    /* Green, as trigger words are in the prompt. */
    .cu-g-badge {
      flex: none;
      margin-left: auto;
      display: inline-flex;
      align-items: center;
      height: 16px;
      padding: 0 5px;
      border-radius: 3px;
      border: 1px solid rgba(147, 181, 120, 0.35);
      background: rgba(19, 19, 22, 0.8);
      color: var(--cu-moss);
      font-family: var(--cu-mono);
      font-size: 10px;
      line-height: 1;
    }

    /* The bottom: the creator, the title and the numbers on a gradient. Three
       fixed rows, so a card without numbers is as tall as one with them. */
    .cu-g-info {
      position: absolute;
      left: 0;
      right: 0;
      bottom: 0;
      box-sizing: border-box;
      display: flex;
      flex-direction: column;
      gap: 2px;
      padding: 30px 7px 7px;
      background: linear-gradient(to top, rgba(10, 10, 12, 0.92) 0%, rgba(10, 10, 12, 0.7) 60%, rgba(10, 10, 12, 0));
      color: var(--cu-bone);
      text-shadow: 0 1px 2px rgba(0, 0, 0, 0.75);
      pointer-events: none;
    }

    .cu-g-by {
      display: flex;
      align-items: center;
      gap: 5px;
      height: 20px;
      min-width: 0;
    }

    /* A model whose creator is unknown has no circle. */
    span.cu-g-avatar:empty {
      display: none;
    }

    .cu-g-avatar {
      box-sizing: border-box;
      flex: none;
      display: flex;
      align-items: center;
      justify-content: center;
      width: 20px;
      height: 20px;
      border-radius: 50%;
      object-fit: cover;
      background: var(--cu-raise);
      border: 1px solid var(--cu-seam-strong);
      color: var(--cu-bone);
      font-family: var(--cu-disp);
      font-size: 10px;
      line-height: 1;
      text-shadow: none;
    }

    .cu-g-creator {
      display: block;
      min-width: 0;
      overflow: hidden;
      white-space: nowrap;
      text-overflow: ellipsis;
      font-size: 10.5px;
      line-height: 20px;
      color: var(--cu-bone);
    }

    .cu-g-title {
      display: block;
      height: 17px;
      overflow: hidden;
      white-space: nowrap;
      text-overflow: ellipsis;
      font-family: var(--cu-disp);
      font-size: 13px;
      font-weight: 700;
      line-height: 17px;
      letter-spacing: 0.01em;
      color: #ffffff;
    }

    .cu-g-ver {
      font-weight: 400;
      color: var(--cu-dust);
    }

    .cu-g-foot {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      height: 22px;
    }

    .cu-g-stats {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      align-content: flex-start;
      gap: 20px 8px;
      min-width: 0;
      height: 20px;
      overflow: hidden;
      font-family: var(--cu-mono);
      font-size: 10px;
      line-height: 20px;
    }

    /* A number that does not fit drops out whole (Buzz first) instead of being cut. */
    .cu-g-stat,
    .cu-g-likes {
      display: inline-flex;
      align-items: center;
      gap: 3px;
      white-space: nowrap;
      color: rgba(236, 233, 226, 0.72);
    }

    .cu-g-stat .pi,
    .cu-g-likes .pi {
      font-size: 10px;
    }

    .cu-g-likes {
      box-sizing: border-box;
      flex: none;
      height: 20px;
      padding: 0 8px;
      border-radius: 10px;
      background: rgba(255, 255, 255, 0.14);
      font-family: var(--cu-mono);
      font-size: 10px;
    }

    .cu-g-likes:empty {
      visibility: hidden;
    }

    /* So that the first number too moves out of sight when there is no room, instead of
       losing its last digits. */
    .cu-g-stats::before {
      content: "";
      width: 0;
      height: 20px;
      margin-right: -8px;
    }

    /* The number the Gallery is sorted by. */
    .cu-g-hot {
      color: #ffffff;
      font-weight: 600;
    }

    .cu-g-likes.cu-g-hot {
      background: rgba(255, 255, 255, 0.28);
    }

    /* Add, then Download, Cancel, Stop or Delete: top-left, under the pill.
       Delete shows on hover or focus; visibility keeps the box where it is. */
    .cu-g-acts {
      position: absolute;
      top: 32px;
      left: 6px;
      display: flex;
      align-items: center;
      gap: 4px;
      height: 22px;
    }

    .cu-g-add,
    .cu-g-act {
      display: flex;
      align-items: center;
    }

    .cu-g .cu-g-btn {
      height: 22px;
      padding: 0;
      border-color: var(--cu-seam-strong);
      background: rgba(19, 19, 22, 0.72);
      color: var(--cu-bone);
      line-height: 1;
    }

    .cu-g .cu-g-btn:hover:not(:disabled),
    .cu-g .cu-g-btn:focus-visible {
      border-color: var(--cu-dust);
    }

    .cu-g .cu-g-btn:disabled {
      cursor: default;
      color: var(--cu-dust);
    }

    .cu-g .cu-g-btn[data-confirm] {
      border-color: var(--cu-red);
      color: var(--cu-red);
      background: rgba(40, 14, 14, 0.88);
    }

    /* Add shows where the model is: in (moss), parked (dust), or not yet (+). */
    .cu-g .cu-g-addbtn[data-on] {
      border-color: rgba(147, 181, 120, 0.55);
      color: var(--cu-moss);
    }

    .cu-g .cu-g-addbtn[data-parked] {
      color: var(--cu-dust);
    }

    .cu-g .cu-g-addbtn:disabled:not([data-on]) {
      opacity: 0.55;
    }

    .cu-g-card:not(:hover):not(:focus-within) .cu-g-del:not([data-confirm]):not([data-deleting]) {
      visibility: hidden;
    }

    /* Covers exactly the thumbnail; the state sits in its middle. */
    .cu-g-over {
      position: absolute;
      inset: 0 0 auto 0;
      aspect-ratio: 3 / 4;
      display: flex;
      align-items: center;
      justify-content: center;
      box-sizing: border-box;
      padding: 30px 8px;
      overflow: hidden;
      pointer-events: none;
    }

    .cu-g-state {
      max-width: 100%;
      max-height: 100%;
      box-sizing: border-box;
      padding: 5px 10px;
      overflow: hidden;
      border-radius: var(--cu-radius);
      border: 1px solid var(--cu-seam-strong);
      background: rgba(19, 19, 22, 0.88);
      color: var(--cu-bone);
      font-family: var(--cu-mono);
      font-size: 10px;
      line-height: 1.4;
      text-align: center;
      overflow-wrap: anywhere;
    }

    .cu-g-state[data-error] {
      border-color: rgba(255, 75, 62, 0.35);
      color: var(--cu-red-soft);
    }

    .cu-g-state:empty {
      display: none;
    }

    /* The link out sits on the card, beside its button rather than inside it. */
    .cu-g-open {
      position: absolute;
      top: 6px;
      right: 6px;
      display: flex;
      align-items: center;
      justify-content: center;
      box-sizing: border-box;
      width: 22px;
      height: 22px;
      border-radius: 3px;
      border: 1px solid var(--cu-seam-strong);
      background: rgba(19, 19, 22, 0.72);
      color: var(--cu-bone);
      font-size: 12px;
      line-height: 1;
      text-decoration: none;
      opacity: 0.62;
      transition: opacity 0.12s ease, border-color 0.12s ease;
    }

    .cu-g-card:hover .cu-g-open {
      opacity: 0.9;
    }

    .cu-g-open:hover,
    .cu-g-open:focus-visible {
      opacity: 1;
      border-color: var(--cu-dust);
    }

    /* ---- Motion ----
       Four moments only: results arriving, a card settling from provisional
       to checked, the card Show in Updates leads to, and a caret turning.
       Nothing else moves. */

    @keyframes cu-rise {
      from { opacity: 0; transform: translateY(6px); }
      to { opacity: 1; transform: none; }
    }

    .cu-results .cu-item {
      animation: cu-rise 220ms cubic-bezier(0.2, 0.7, 0.3, 1) backwards;
      animation-delay: calc(var(--cu-i, 1) * 18ms);
    }

    /* Same page, fresher data: update in place. Only a card that actually
       changed state still announces itself. */
    .cu-results.cu-quiet .cu-item:not(.cu-settled) {
      animation: none;
    }

    @keyframes cu-settle {
      0% { border-color: var(--cu-red); background: rgba(255, 75, 62, 0.07); opacity: 0.42; }
      100% { border-color: var(--cu-seam); background: rgba(0, 0, 0, 0.18); }
    }

    .cu-item.cu-settled {
      animation: cu-rise 220ms cubic-bezier(0.2, 0.7, 0.3, 1) backwards,
                 cu-settle 900ms ease-out 220ms backwards;
    }

    @keyframes cu-found {
      0%, 40% { border-color: var(--cu-red); background: rgba(255, 75, 62, 0.07); }
    }

    .cu-results .cu-item.cu-u-card.cu-found {
      animation: cu-found 1800ms ease-out;
    }

    /* ---- Focus + reduced motion ---- */

    .cu-root :focus-visible,
    .cu-lightbox :focus-visible {
      outline: 1px solid var(--cu-red);
      outline-offset: 2px;
    }

    @media (prefers-reduced-motion: reduce) {
      .cu-root *,
      .cu-root *::before,
      .cu-root *::after,
      .cu-lightbox,
      .cu-lightbox * {
        transition-duration: 0.01ms !important;
        animation-duration: 0.01ms !important;
        animation-delay: 0ms !important;
      }

      /* The loading indicators loop: cut to 0.01ms they would flicker, so they
         slow down instead. More specific than the rule above, so they win. */
      .cu-root .cu-spinner,
      .cu-root .cu-loading-bar.is-on::after {
        animation-duration: 5s !important;
      }
    }

    /* ---- Very narrow sidebar ----
       The panel's own width decides, not the window's: a viewport query
       never fired for a sidebar. */

    @container cu-root (max-width: 330px) {
      .cu-item {
        grid-template-columns: 46px minmax(0, 1fr);
        gap: 8px;
      }

      .cu-thumb {
        width: 46px;
        height: 61px;
      }

      .cu-g-pill,
      .cu-g-likes {
        padding: 0 6px;
      }

      /* No room for both: the base model says more than the type. */
      .cu-g-ptype {
        display: none;
      }
    }

    /* ---- Lightbox (appended to body, outside .cu-root) ---- */

    .cu-lightbox {
      position: fixed;
      inset: 0;
      z-index: 99999;
      display: flex;
      align-items: center;
      justify-content: center;
      opacity: 0;
      transition: opacity 150ms ease;
    }

    .cu-lightbox.cu-lb-open {
      opacity: 1;
    }

    .cu-lb-backdrop {
      position: absolute;
      inset: 0;
      background: rgba(8, 8, 10, 0.85);
    }

    .cu-lb-container {
      position: relative;
      background: #1b1b20;
      border: 1px solid #40404b;
      border-radius: 8px;
      max-width: 92vw;
      max-height: 92vh;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
      box-shadow: 0 12px 48px rgba(0, 0, 0, 0.6);
    }

    .cu-lb-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 13px 16px;
      border-bottom: 1px solid #2e2e36;
      flex-shrink: 0;
    }

    .cu-lb-title {
      color: #eceae4;
      font-family: "Space Grotesk", "Segoe UI", system-ui, sans-serif;
      font-size: 14px;
      font-weight: 500;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      min-width: 0;
    }

    .cu-lb-title .cu-creator {
      color: #8b8894;
      font-family: "Segoe UI", system-ui, sans-serif;
      font-size: 11px;
    }

    .cu-lb-close {
      background: none;
      border: none;
      color: #8b8894;
      font-size: 24px;
      cursor: pointer;
      padding: 0 2px;
      line-height: 1;
      flex-shrink: 0;
      transition: color 120ms;
    }

    .cu-lb-close:hover {
      color: #eceae4;
    }

    .cu-lb-body {
      padding: 16px;
      display: flex;
      gap: 16px;
      justify-content: center;
      flex-wrap: wrap;
    }

    .cu-lb-card {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 6px;
      min-width: 0;
      flex: 0 1 auto;
    }

    .cu-lb-label {
      font-family: "IBM Plex Mono", Consolas, ui-monospace, monospace;
      font-size: 10px;
      font-weight: 500;
      text-transform: uppercase;
      letter-spacing: 0.12em;
      color: #8b8894;
    }

    .cu-lb-label[data-role="new"] {
      color: #f2857b;
    }

    .cu-lb-vname {
      font-size: 12px;
      color: #a9a6b0;
      text-align: center;
      max-width: 400px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    .cu-lb-base {
      font-family: "IBM Plex Mono", Consolas, ui-monospace, monospace;
      font-size: 10px;
      color: #8b8894;
    }

    .cu-lb-card img,
    .cu-lb-card video {
      max-width: min(420px, 42vw);
      max-height: 65vh;
      border-radius: 5px;
      border: 1px solid #2e2e36;
      object-fit: contain;
      background: rgba(0, 0, 0, 0.3);
    }

    .cu-lb-body:not(.cu-lb-compare) .cu-lb-card img,
    .cu-lb-body:not(.cu-lb-compare) .cu-lb-card video {
      max-width: min(600px, 80vw);
      max-height: 75vh;
    }

    .cu-lb-empty {
      width: min(240px, 42vw);
      aspect-ratio: 1;
      display: flex;
      align-items: center;
      justify-content: center;
      border-radius: 5px;
      border: 1px solid #2e2e36;
      background: rgba(0, 0, 0, 0.3);
      color: #8b8894;
      font-family: "IBM Plex Mono", Consolas, ui-monospace, monospace;
      font-size: 10px;
    }

    /* ---- Updates and Issues cards (updates_card.js) ---- */
    ${UPDATES_CARD_CSS}
    ${NEW_MODEL_CSS}

    /* A second-level band head spans the grid like the first-level one. */
    .cu-results > .cu-subgroup-head-wrap {
      grid-column: 1 / -1;
    }
`;
