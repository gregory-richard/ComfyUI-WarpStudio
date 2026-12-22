// The look of the Prompt Writer (prompt_writer.js) and of its button above each prompt box.

// The AI Prompt Writer button floats just above the prompt box, in the middle of
// the node's last row of slots, where nothing is drawn: it takes no room of its own.
// Canvas pixels from the box's top edge to the button's bottom edge.
const WRITE_BUTTON_GAP = 12;
// The same in Nodes 2.0, where the slots end closer to the box.
const WRITE_BUTTON_GAP_VUE = 4;
// Below this width (canvas pixels) the full name would run into the slot labels.
const WRITE_BUTTON_SHORT = 280;

// The height of a card's first line, which the graph's dots sit in the middle of.
export const HEAD_LINE = 30;
// The side padding of the conversation and of the input, which line up.
export const COMPOSER_PAD = 24;
// The line height of the input, whose height is counted in lines.
export const INPUT_LINE = 19;

export const STYLE = `
/* Above the prompt box, never over its text, in the empty middle of the node's last
   row of slots. The row it spans lets every press through but the button's own, so
   the slots and the node still drag as before; the canvas scales it with the box. */
.wpw-open-bar {
  position: absolute; left: 0; right: 0; bottom: calc(100% + ${WRITE_BUTTON_GAP}px); z-index: 4; height: 20px;
  display: flex; justify-content: center; pointer-events: none; container-type: inline-size;
}
.wpw-open-bar.is-around { bottom: calc(100% + ${WRITE_BUTTON_GAP_VUE}px); }
.wpw-open {
  position: relative; height: 20px; padding: 0 10px; cursor: pointer; white-space: nowrap; pointer-events: auto;
  font: 500 12px/20px var(--font-inter, Inter, Arial, sans-serif);
  color: #fff; background: var(--primary-background, #0b8ce9); border: 0; border-radius: 5px;
}
@container (max-width: ${WRITE_BUTTON_SHORT - 1}px) { .wpw-open-more { display: none; } }
.wpw-open:hover { background: var(--primary-background-hover, #31b9f4); }
.wpw-open.is-writing { color: #1a1a1a; background: #e8c44e; border-color: #e8c44e; }
.wpw-open.has-unseen::after {
  content: ""; position: absolute; top: -3px; right: -3px; width: 8px; height: 8px;
  border-radius: 50%; background: #5fd38a; box-shadow: 0 0 0 1px #1a1a1a;
}

/* The pop-up sits over ComfyUI's toasts otherwise, and they report from here. */
body:has(.wpw-backdrop) .p-toast { z-index: 1500 !important; }

.wpw-backdrop {
  position: fixed; inset: 0; z-index: 1400;
  background: rgba(0, 0, 0, 0.62);
  display: flex; align-items: center; justify-content: center;
}
.wpw-modal {
  --wpw-warp: var(--primary-background, #0b8ce9);
  --wpw-warp-hover: var(--primary-background-hover, #31b9f4);
  --wpw-raised: var(--secondary-background, #262729);
  --wpw-raised-hover: var(--secondary-background-hover, #313235);
  --wpw-yellow: #e8c44e;
  --wpw-green: #5fd38a;
  --wpw-red: #f07070;
  --wpw-ground: var(--comfy-menu-bg, #202020);
  --wpw-panel: var(--secondary-background, var(--comfy-input-bg, #262729));
  --wpw-ink: var(--base-foreground, var(--input-text, #fff));
  --wpw-rule: var(--border-default, var(--border-color, #494a50));
  --wpw-line: color-mix(in srgb, var(--wpw-rule) 55%, transparent);
  --wpw-muted: color-mix(in srgb, var(--wpw-ink) 58%, transparent);

  position: relative; width: min(1280px, 94vw); height: 88vh;
  display: grid; grid-template-columns: 248px minmax(0, 1fr); grid-template-rows: minmax(0, 1fr);
  grid-template-areas: "rail main";
  background: var(--wpw-ground); color: var(--wpw-ink); color-scheme: dark;
  border: 1px solid var(--wpw-rule); border-radius: 10px; outline: none;
  overflow: hidden; box-shadow: 0 24px 70px rgba(0, 0, 0, 0.55);
  font: 400 14px/1.45 var(--font-inter, Inter, Arial, sans-serif);
}
.wpw-modal button, .wpw-modal input, .wpw-modal select, .wpw-modal textarea { font: inherit; color: inherit; }
.wpw-modal :focus-visible { outline: 2px solid var(--wpw-warp); outline-offset: 1px; }
/* Parts given a display of their own still hide while they have nothing to show. */
.wpw-modal [hidden] { display: none !important; }
.wpw-modal .pi { font-size: inherit; line-height: 1; }
.wpw-spacer { flex: 1; }

.wpw-icon {
  flex: none; width: 30px; height: 30px; padding: 0; background: none; cursor: pointer; font-size: 14px;
  border: 0; border-radius: 6px; display: inline-flex; align-items: center; justify-content: center; color: var(--wpw-muted);
}
.wpw-icon:hover { background: var(--wpw-raised-hover); color: var(--wpw-ink); }
.wpw-btn {
  height: 30px; padding: 0 12px; background: var(--wpw-raised); cursor: pointer; white-space: nowrap;
  border: 0; border-radius: 6px; display: inline-flex; align-items: center; justify-content: center; gap: 6px;
}
.wpw-btn .pi { font-size: 12px; }
.wpw-btn:hover { background: var(--wpw-raised-hover); }
.wpw-btn:disabled { opacity: 0.45; cursor: default; }
.wpw-primary { background: var(--wpw-warp); color: #fff !important; }
.wpw-primary:hover { background: var(--wpw-warp-hover); }
.wpw-field {
  height: 30px; box-sizing: border-box; background: var(--wpw-ground);
  border: 1px solid var(--wpw-rule); border-radius: 6px; padding: 0 8px;
}
.wpw-danger { color: var(--wpw-red); }

/* The rail: the app, its settings, and the chats. */
.wpw-rail {
  grid-area: rail; display: flex; flex-direction: column; min-height: 0;
  border-right: 1px solid var(--wpw-line); background: var(--wpw-panel);
}
.wpw-rail-head { display: flex; align-items: center; gap: 6px; padding: 12px 10px 6px 16px; }
.wpw-brand { flex: 1; display: flex; align-items: center; gap: 8px; font-size: 13px; font-weight: 600; }
.wpw-brand .pi { color: var(--wpw-warp); }
.wpw-new { margin: 6px 10px 10px; flex: none; background: none; border: 1px solid var(--wpw-line); }
.wpw-new:hover { background: var(--wpw-raised-hover); }
.wpw-chats { flex: 1; min-height: 0; overflow-y: auto; padding: 0 8px 10px; }
.wpw-chat { position: relative; border-radius: 7px; }
.wpw-chat + .wpw-chat { margin-top: 1px; }
.wpw-chat:hover { background: rgba(255, 255, 255, 0.04); }
.wpw-chat.is-open { background: color-mix(in srgb, var(--wpw-warp) 16%, transparent); }
.wpw-chat-open {
  display: block; width: 100%; padding: 8px 30px 8px 10px; background: none; border: 0;
  text-align: left; cursor: pointer;
}
.wpw-chat-title { display: flex; align-items: center; gap: 6px; font-size: 13px; font-weight: 500; }
.wpw-chat-title span:first-child { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.wpw-check { flex: none; color: var(--wpw-green); font-size: 11px; }
.wpw-chat-sub {
  display: flex; gap: 10px; margin-top: 1px; font-size: 11.5px; color: var(--wpw-muted);
  white-space: nowrap; overflow: hidden;
}
.wpw-chat-sub.is-writing, .wpw-chat-sub.is-question { color: var(--wpw-yellow); }
.wpw-chat-sub.is-failed { color: var(--wpw-red); }
.wpw-chat-more {
  position: absolute; top: 7px; right: 4px; width: 22px; height: 22px; padding: 0; cursor: pointer;
  display: inline-flex; align-items: center; justify-content: center;
  background: none; border: 0; border-radius: 5px; font-size: 12px; color: var(--wpw-muted); opacity: 0;
}
.wpw-chat:hover .wpw-chat-more, .wpw-chat.is-open .wpw-chat-more, .wpw-chat-more:focus-visible { opacity: 1; }
.wpw-chat-more:hover { background: var(--wpw-raised-hover); color: var(--wpw-ink); }
.wpw-rename-input {
  width: 100%; height: 30px; box-sizing: border-box; padding: 0 8px;
  background: var(--wpw-ground); border: 1px solid var(--wpw-warp); border-radius: 6px;
}
.wpw-confirm { padding: 8px 10px; display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.wpw-confirm span { flex: 1 1 100%; font-size: 12px; }

/* Pop-overs: the settings and the chat menu. */
.wpw-pop {
  position: absolute; z-index: 6; box-sizing: border-box;
  background: var(--wpw-ground); border: 1px solid var(--wpw-rule); border-radius: 9px;
  box-shadow: 0 16px 40px rgba(0, 0, 0, 0.5); padding: 6px;
}
.wpw-chat-menu { position: fixed; width: 130px; display: flex; flex-direction: column; }
.wpw-menu-item {
  height: 30px; padding: 0 8px; background: none; border: 0; border-radius: 5px;
  text-align: left; cursor: pointer;
}
.wpw-menu-item:hover { background: var(--wpw-raised-hover); }
.wpw-menu-item.is-danger { color: var(--wpw-red); }
.wpw-settings {
  top: 48px; left: 12px; width: 420px; max-width: calc(100% - 24px); max-height: calc(100% - 60px);
  overflow-y: auto; padding: 16px; display: flex; flex-direction: column; gap: 10px;
}
.wpw-settings-title { font-size: 14px; font-weight: 600; margin-bottom: 2px; }
.wpw-set { display: grid; grid-template-columns: 104px minmax(0, 1fr); align-items: center; gap: 10px; font-size: 13px; }
.wpw-set-name { color: var(--wpw-muted); font-size: 12px; }
.wpw-set-control { display: flex; align-items: center; gap: 6px; min-width: 0; }
.wpw-set-control > .wpw-field { flex: 1; min-width: 0; }
.wpw-set-group { margin-top: 4px; padding-top: 12px; border-top: 1px solid var(--wpw-line); }
.wpw-combo {
  display: flex; align-items: center; gap: 8px; cursor: pointer; text-align: left; white-space: nowrap; overflow: hidden;
}
.wpw-combo.is-error { color: var(--wpw-red); }
.wpw-combo:hover, .wpw-prompts:hover { border-color: var(--wpw-warp); }
.wpw-combo .pi-chevron-down { font-size: 10px; color: var(--wpw-muted); }
.wpw-prompts { cursor: pointer; }
.wpw-prompts option { background: var(--wpw-ground); color: var(--wpw-ink); }
.wpw-models { display: flex; flex-direction: column; gap: 6px; padding: 8px; border: 1px solid var(--wpw-line); border-radius: 8px; }
.wpw-filter { width: 100%; }
.wpw-options { max-height: 38vh; overflow-y: auto; }
.wpw-option {
  display: flex; align-items: center; gap: 10px; width: 100%; padding: 5px 8px; background: none; border: 0;
  border-radius: 5px; text-align: left; cursor: pointer;
}
.wpw-option:hover { background: color-mix(in srgb, var(--wpw-warp) 14%, transparent); }
.wpw-option.is-current { color: var(--wpw-warp); }
.wpw-option-name { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.wpw-option-price { flex: none; font-size: 11.5px; color: var(--wpw-muted); font-variant-numeric: tabular-nums; }
.wpw-option .pi-eye { flex: none; font-size: 11px; color: var(--wpw-muted); }
.wpw-none { padding: 8px; color: var(--wpw-muted); }
.wpw-peek-text {
  max-height: 34vh; overflow-y: auto; padding: 10px 12px; white-space: pre-wrap; overflow-wrap: anywhere;
  font-size: 12.5px; line-height: 1.55; user-select: text; background: var(--wpw-panel); border-radius: 8px;
}
.wpw-key-state { font-size: 12px; color: var(--wpw-muted); }
.wpw-key-state.is-set { color: var(--wpw-green); }

.wpw-spin {
  display: inline-block; flex: none; width: 9px; height: 9px; margin-right: 6px; vertical-align: -1px;
  border: 2px solid currentColor; border-right-color: transparent; border-radius: 50%;
  animation: wpw-turn 0.8s linear infinite;
}
@keyframes wpw-turn { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .wpw-spin { animation-duration: 2.4s; } }

/* The chat: its title and node on top, then a reading column of cards and the input. */
.wpw-main { grid-area: main; display: flex; flex-direction: column; min-height: 0; }
.wpw-chat-head {
  display: flex; align-items: center; gap: 12px; padding: 10px 12px 10px 24px;
  border-bottom: 1px solid var(--wpw-line);
}
.wpw-title, .wpw-title-input { flex: 0 1 auto; min-width: 0; max-width: 60%; font-size: 16px; font-weight: 600; }
.wpw-title {
  background: none; border: 1px solid transparent; border-radius: 6px; padding: 3px 8px; margin-left: -9px;
  cursor: text; text-align: left; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.wpw-title:hover { border-color: var(--wpw-line); }
.wpw-title-input { flex: 1 1 auto; background: var(--wpw-panel); border: 1px solid var(--wpw-warp); border-radius: 6px; padding: 3px 8px; }
.wpw-for { flex: none; display: inline-flex; align-items: center; gap: 8px; font-size: 12px; color: var(--wpw-muted); }
.wpw-modal .wpw-target {
  height: 30px; box-sizing: border-box; min-width: 120px; max-width: 240px; padding: 0 8px; cursor: pointer;
  font-size: 13px; font-weight: 500; color: var(--wpw-ink); background: var(--wpw-panel);
  border: 1px solid color-mix(in srgb, var(--wpw-warp) 65%, transparent); border-radius: 6px;
}
.wpw-modal .wpw-target:hover { border-color: var(--wpw-warp); }
.wpw-modal .wpw-target:disabled { opacity: 0.6; cursor: default; }
.wpw-target option { background: var(--wpw-ground); color: var(--wpw-ink); }

.wpw-convo { flex: 1; min-height: 0; overflow-y: auto; padding: 22px 24px 28px; display: flex; flex-direction: column; gap: 14px; }
.wpw-convo > * { width: 100%; max-width: 780px; margin-inline: auto; box-sizing: border-box; flex: none; }
.wpw-convo > .wpw-hint { margin: auto; max-width: 420px; text-align: center; color: var(--wpw-muted); }
.wpw-hint.is-error { color: var(--wpw-red); }

/* The versions in the order they were made, with a graph on their left of what came from
   what. A closed version is a light row and only an open one is a card, so the history
   reads as a list and the open card is what stands out. */
.wpw-history { position: relative; display: flex; flex-direction: column; gap: 2px; }
.wpw-graph { position: absolute; top: 0; left: 0; overflow: visible; pointer-events: none; }
.wpw-edge { fill: none; stroke: var(--wpw-muted); stroke-width: 1.5; opacity: 0.55; }
.wpw-edge.is-path { stroke: var(--wpw-warp); stroke-width: 2; opacity: 1; }
.wpw-edge.is-next { stroke: var(--wpw-yellow); stroke-dasharray: 3 3; opacity: 0.8; }
.wpw-node { fill: var(--wpw-muted); stroke: var(--wpw-muted); stroke-width: 1.5; }
.wpw-node.is-path { fill: var(--wpw-warp); stroke: var(--wpw-warp); }
.wpw-node.is-hand { fill: var(--wpw-ground); stroke-width: 2; }
.wpw-node.is-next { fill: var(--wpw-ground); stroke: var(--wpw-yellow); stroke-dasharray: 2 2; }
/* A version's dot is a button: it makes the version the input of the next request. The
   chosen one has a ring; pointing at another shows where its ring would be. */
.wpw-graph .wpw-pick { pointer-events: auto; cursor: pointer; }
.wpw-graph .wpw-hit { fill: transparent; pointer-events: all; }
.wpw-ring { fill: none; stroke: transparent; stroke-width: 1.5; }
.wpw-pick:hover .wpw-ring { stroke: color-mix(in srgb, var(--wpw-warp) 55%, transparent); }
.wpw-pick.is-chosen .wpw-ring { stroke: var(--wpw-warp); }
/* Fold controls sit in the graph's margin, beside the dot of the version they fold. */
.wpw-modal .wpw-fold {
  position: absolute; left: 0; top: 0; z-index: 1; width: 16px; height: 16px; padding: 0;
  border: 0; border-radius: 4px; background: transparent; opacity: 0.55;
  color: var(--wpw-muted); cursor: pointer; font-size: 9px;
  display: flex; align-items: center; justify-content: center;
}
.wpw-modal .wpw-fold:hover { opacity: 1; color: var(--wpw-ink); background: var(--wpw-raised-hover); }

.wpw-card { border: 1px solid transparent; border-radius: 8px; padding: 3px 10px; }
.wpw-card:not(.is-open):hover { background: color-mix(in srgb, var(--wpw-ink) 4%, transparent); }
/* Open, a card grows only downwards: its first line stays exactly where it was. */
.wpw-card.is-open {
  margin-bottom: 6px; padding: 3px 10px 12px; background: var(--wpw-panel); border-color: var(--wpw-line);
}
.wpw-card.is-writing, .wpw-card.is-question { border-color: color-mix(in srgb, var(--wpw-yellow) 45%, transparent); }
.wpw-card.is-error { border-color: color-mix(in srgb, var(--wpw-red) 50%, transparent); }
/* One line of one height, closed or open: the number, the title, the menu. */
.wpw-card-head { display: flex; align-items: center; gap: 10px; height: ${HEAD_LINE}px; line-height: ${HEAD_LINE}px; }
.wpw-card-head.is-toggle { cursor: pointer; }
.wpw-ver { flex: none; min-width: 20px; font-size: 12.5px; font-weight: 600; font-variant-numeric: tabular-nums; }
.wpw-fold-count { flex: none; font-size: 11.5px; color: var(--wpw-muted); }
.wpw-head-text {
  flex: 1; min-width: 0; color: var(--wpw-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.wpw-card.is-open .wpw-head-text { color: var(--wpw-ink); font-weight: 500; }
.wpw-card .wpw-head-text.is-empty { font-style: italic; font-weight: 400; color: var(--wpw-muted); }
/* A version's ⋮: always there on the open card, on a closed one while pointed at. */
.wpw-modal .wpw-card-menu { width: 26px; height: 26px; }
.wpw-card:not(.is-open):not(:hover) .wpw-card-menu:not(.is-active):not(:focus-visible) { opacity: 0; }
.wpw-modal .wpw-card-menu.is-active { background: var(--wpw-raised-hover); color: var(--wpw-ink); }

/* The menu of a version. Each line says what it does, so Retry and Recreate read apart. */
.wpw-vmenu { position: fixed; width: 280px; display: flex; flex-direction: column; padding: 5px; }
.wpw-vmenu-item {
  display: flex; align-items: flex-start; gap: 10px; width: 100%; padding: 6px 8px; text-align: left;
  background: none; border: 0; border-radius: 6px; cursor: pointer;
}
.wpw-vmenu-item .pi { flex: none; width: 14px; margin-top: 3px; font-size: 12px; color: var(--wpw-muted); }
.wpw-vmenu-item:hover:not(:disabled) { background: var(--wpw-raised-hover); }
.wpw-vmenu-item:disabled { cursor: default; opacity: 0.5; }
.wpw-vmenu-item.is-danger, .wpw-vmenu-item.is-danger .pi { color: var(--wpw-red); }
.wpw-vmenu-words { display: flex; flex-direction: column; min-width: 0; line-height: 1.35; }
.wpw-vmenu-label { font-size: 13px; }
.wpw-vmenu-sub { font-size: 11.5px; color: var(--wpw-muted); }
.wpw-vmenu-rule { height: 1px; margin: 4px 6px; background: var(--wpw-line); }
.wpw-vmenu-confirm { padding: 8px 8px 10px; font-size: 12.5px; line-height: 1.45; }
.wpw-vmenu-buttons { display: flex; justify-content: flex-end; gap: 6px; padding: 0 4px 4px; }

/* Generation info: everything about how a version came to be, over the conversation. */
.wpw-info-shade {
  position: absolute; inset: 0; z-index: 7; padding: 28px;
  display: flex; align-items: center; justify-content: center; background: rgba(0, 0, 0, 0.45);
}
.wpw-info {
  width: min(720px, 100%); max-height: 100%; display: flex; flex-direction: column; outline: none;
  background: var(--wpw-ground); border: 1px solid var(--wpw-rule); border-radius: 10px;
  box-shadow: 0 16px 40px rgba(0, 0, 0, 0.5);
}
.wpw-info-head { display: flex; align-items: center; gap: 10px; padding: 10px 10px 10px 18px; border-bottom: 1px solid var(--wpw-line); }
.wpw-info-title { flex: 1; min-width: 0; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.wpw-info-body { overflow-y: auto; padding: 14px 18px 18px; display: flex; flex-direction: column; gap: 16px; }
.wpw-info-grid { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 4px 18px; margin: 0; font-size: 12.5px; }
.wpw-info-grid dt { color: var(--wpw-muted); }
.wpw-info-grid dd { margin: 0; overflow-wrap: anywhere; user-select: text; }
.wpw-info-name { margin: 0 0 6px; font-size: 12px; font-weight: 500; color: var(--wpw-muted); }
.wpw-info-text {
  max-height: 220px; overflow-y: auto; padding: 8px 10px; border-radius: 6px; background: var(--wpw-panel);
  font-size: 12.5px; line-height: 1.5; white-space: pre-wrap; overflow-wrap: anywhere; user-select: text;
}
.wpw-info-text.is-note { padding: 0; background: none; font-style: italic; color: var(--wpw-muted); }
.wpw-info-part .wpw-turns { margin-top: 8px; }
.wpw-status {
  flex: none; display: flex; align-items: center; gap: 8px; height: ${HEAD_LINE}px;
  font-size: 12px; color: var(--wpw-muted); white-space: nowrap; font-variant-numeric: tabular-nums;
}
.wpw-card.is-writing .wpw-status, .wpw-card.is-question .wpw-status { color: var(--wpw-yellow); }
.wpw-card.is-error .wpw-status { color: var(--wpw-red); }
/* Puts the request back into the input. On a version only while pointed at. */
.wpw-modal .wpw-rewind {
  flex: none; width: 26px; height: 26px; margin-top: 2px; padding: 0;
  display: inline-flex; align-items: center; justify-content: center;
  border: 0; border-radius: 6px; background: transparent; color: var(--wpw-muted);
  font-size: 12px; cursor: pointer; opacity: 0;
}
.wpw-card:hover .wpw-rewind, .wpw-modal .wpw-rewind:focus-visible, .wpw-modal .wpw-rewind.is-shown { opacity: 1; }
.wpw-modal .wpw-rewind:hover { background: var(--wpw-raised-hover); color: var(--wpw-ink); }

/* The images a request sent and the questions on the way, quiet under the request. */
.wpw-turns { margin: 0 0 4px; font-size: 12.5px; }
.wpw-said-grid { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 3px 10px; line-height: 19px; }
.wpw-who { font-size: 11px; color: var(--wpw-muted); }
.wpw-said { white-space: pre-wrap; overflow-wrap: anywhere; }
.wpw-who.is-question, .wpw-said.is-question { color: var(--wpw-yellow); }
.wpw-said.is-empty { font-style: italic; color: var(--wpw-muted); }
/* Your request on an open version: quiet, with a rule so it does not read as the prompt. */
.wpw-request { padding: 2px 0 2px 10px; border-left: 2px solid var(--wpw-line); font-size: 13px; }
.wpw-request .wpw-thumbs { margin: 6px 0 2px; }
/* Recreate: the request in a field of its own, in the place where it was shown. */
.wpw-modal .wpw-recreate-input {
  display: block; width: 100%; box-sizing: border-box; margin: 0; padding: 6px 10px; resize: none;
  font-size: 13px; line-height: 19px; background: var(--wpw-ground); border-radius: 6px; outline: none;
  border: 1px solid color-mix(in srgb, var(--wpw-warp) 70%, transparent);
}
.wpw-recreate-row { display: flex; justify-content: flex-end; gap: 6px; margin: 8px 0 2px; }
.wpw-thumbs { display: flex; flex-wrap: wrap; gap: 6px; margin: 2px 0 6px; }
.wpw-thumbs img { width: 64px; height: 64px; object-fit: cover; border-radius: 6px; display: block; }
.wpw-hint-line { margin-top: 8px; font-size: 12px; color: var(--wpw-muted); }

/* Above the prompt, one row of switches: the changes and the LoRAs. An open switch shows
   its part below the row, so the switch itself never moves. */
.wpw-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 0 16px; margin: 0 0 2px; font-size: 12px; color: var(--wpw-muted); }
.wpw-modal .wpw-toggle {
  display: inline-flex; align-items: center; gap: 6px; height: 26px; padding: 0;
  border: 0; background: none; color: var(--wpw-muted); cursor: pointer; font-size: 12px;
}
.wpw-modal .wpw-toggle:hover, .wpw-modal .wpw-toggle.is-open { color: var(--wpw-ink); }
.wpw-modal .wpw-toggle .pi { font-size: 8px; transition: transform 0.12s ease; }
.wpw-modal .wpw-toggle.is-open .pi { transform: rotate(90deg); }
@media (prefers-reduced-motion: reduce) { .wpw-modal .wpw-toggle .pi { transition: none; } }
.wpw-toggle-count { color: var(--wpw-muted); font-variant-numeric: tabular-nums; }
.wpw-toggle-count.is-new { color: var(--wpw-ink); }
.wpw-meta-note { line-height: 26px; }
.wpw-panel { margin: 4px 0 6px; }
/* The one button under the prompt, naming where it writes; a long group name is cut short. */
.wpw-send-to { max-width: 100%; }
.wpw-send-label { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.wpw-diff-added { color: var(--wpw-green); font-variant-numeric: tabular-nums; }
.wpw-diff-removed { color: var(--wpw-red); font-variant-numeric: tabular-nums; }
.wpw-diff, .wpw-diff-col {
  background: var(--wpw-ground); border-radius: 8px; padding: 10px 12px; max-height: 60vh; overflow-y: auto;
  white-space: pre-wrap; overflow-wrap: anywhere; user-select: text;
}
.wpw-diff { margin-top: 6px; padding-left: 14px; font-size: 13.5px; line-height: 1.6; }
/* The new text reads as it is; a changed line has its old self small above it. */
.wpw-diff-row { min-height: 1lh; margin-left: -14px; padding-left: 12px; border-left: 2px solid transparent; }
.wpw-diff-row.is-changed { border-left-color: color-mix(in srgb, var(--wpw-warp) 70%, transparent); }
.wpw-diff-row.is-added { border-left-color: color-mix(in srgb, var(--wpw-green) 75%, transparent); }
.wpw-diff-row.is-removed {
  border-left-color: color-mix(in srgb, var(--wpw-red) 60%, transparent);
  font-size: 12px; line-height: 1.5; color: color-mix(in srgb, var(--wpw-red) 80%, var(--wpw-ink));
}
/* A line with something replaced keeps room above each line it wraps to, for what was there. */
.wpw-diff-row.has-old { line-height: 2.35; padding-top: 5px; }
.wpw-diff-add { background: color-mix(in srgb, var(--wpw-green) 20%, transparent); border-radius: 3px; }
.wpw-diff-change { position: relative; }
.wpw-diff-old {
  position: absolute; left: 0; bottom: 100%; max-width: 32ch; overflow: hidden; text-overflow: ellipsis;
  font-size: 10.5px; line-height: 1.2; white-space: nowrap; pointer-events: none;
  color: color-mix(in srgb, var(--wpw-red) 80%, var(--wpw-ink));
}
/* Near the right edge it hangs to the left instead, so it stays in view. */
.wpw-diff-old.is-flipped { left: auto; right: 0; }
/* Where something was only taken out: a thin mark, with what went small above it. */
.wpw-diff-mark {
  display: inline-block; width: 2px; height: 1.05em; margin: 0 2px; vertical-align: -0.15em;
  border-radius: 1px; background: color-mix(in srgb, var(--wpw-red) 75%, transparent);
}
.wpw-diff-cols { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 10px; margin-top: 6px; }
.wpw-diff-col { font-size: 13px; line-height: 1.55; }
.wpw-diff-col-name { margin-bottom: 6px; font-size: 11px; color: var(--wpw-muted); white-space: normal; }
/* What the model thought: quiet, scrolled to its newest line while it comes. */
.wpw-thinking-text {
  margin-top: 6px; max-height: 180px; overflow-y: auto; padding: 8px 10px; border-radius: 6px;
  background: var(--wpw-ground); color: var(--wpw-muted); font-size: 12px; line-height: 1.5;
  white-space: pre-wrap; overflow-wrap: anywhere; user-select: text;
}
.wpw-text.is-live { color: color-mix(in srgb, var(--wpw-ink) 80%, transparent); }

/* The prompt itself, set for reading: the one thing on a card with a field of its own. */
.wpw-modal .wpw-editor, .wpw-text { font-size: 13.5px; line-height: 1.6; }
.wpw-modal .wpw-editor, .wpw-text {
  display: block; width: 100%; box-sizing: border-box; margin-top: 4px; padding: 10px 12px;
  background: var(--wpw-ground); border: 1px solid transparent; border-radius: 8px;
}
.wpw-modal .wpw-editor { resize: none; }
.wpw-modal .wpw-editor:hover { border-color: var(--wpw-line); }
.wpw-modal .wpw-editor:focus { border-color: color-mix(in srgb, var(--wpw-warp) 70%, transparent); outline: none; }
.wpw-text { white-space: pre-wrap; overflow-wrap: anywhere; user-select: text; }
.wpw-actions { display: flex; align-items: center; justify-content: flex-end; gap: 2px; flex: none; }
.wpw-actions.is-block { margin-top: 10px; flex-wrap: wrap; }
.wpw-vmenu-buttons .wpw-danger { background: color-mix(in srgb, var(--wpw-red) 22%, var(--wpw-raised)); color: var(--wpw-red); }
.wpw-vmenu-buttons .wpw-danger:hover { background: color-mix(in srgb, var(--wpw-red) 32%, var(--wpw-raised)); }
.wpw-error-text { margin-top: 10px; color: var(--wpw-red); white-space: pre-wrap; overflow-wrap: anywhere; }

.wpw-suggest + .wpw-suggest { margin-top: 10px; }
.wpw-suggest-label { font-size: 12px; color: var(--wpw-muted); margin-bottom: 6px; }
.wpw-suggest-row { display: flex; flex-wrap: wrap; gap: 6px; }
/* A fixed box, and + and the check share one size: pressing moves nothing. */
.wpw-lora {
  display: flex; align-items: center; gap: 8px; box-sizing: border-box;
  width: 290px; max-width: 100%; height: 48px; padding: 4px 6px 4px 4px;
  background: var(--wpw-ground); border: 1px solid var(--wpw-line); border-radius: 8px;
}
.wpw-lora.is-added { border-color: color-mix(in srgb, var(--wpw-warp) 70%, transparent); }
.wpw-lora-thumb {
  flex: none; display: block; width: 38px; height: 38px; object-fit: cover;
  border-radius: 5px; background: var(--wpw-raised);
}
.wpw-lora-body { flex: 1; min-width: 0; display: flex; flex-direction: column; line-height: 1.3; }
.wpw-lora-top { display: flex; align-items: baseline; gap: 6px; font-size: 12px; font-weight: 500; }
.wpw-lora-title { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.wpw-lora-strength { flex: none; font-size: 11px; font-weight: 400; color: var(--wpw-muted); font-variant-numeric: tabular-nums; }
.wpw-lora-reason { font-size: 11px; color: var(--wpw-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.wpw-lora-add {
  flex: none; width: 26px; height: 26px; padding: 0; cursor: pointer; font-size: 11px;
  display: inline-flex; align-items: center; justify-content: center;
  background: var(--wpw-raised); border: 0; border-radius: 6px;
}
.wpw-lora-add:hover { background: var(--wpw-raised-hover); }
.wpw-lora.is-added .wpw-lora-add { background: var(--wpw-warp); color: #fff; }
.wpw-lora.is-added .wpw-lora-add:hover { background: var(--wpw-warp-hover); }
.wpw-lora-add:disabled { cursor: default; opacity: 0.6; }
/* What is on already takes little room, so what is new stands out. */
.wpw-lora.is-compact { width: auto; max-width: 260px; height: 30px; padding: 2px 4px 2px 2px; gap: 6px; }
.wpw-lora.is-compact .wpw-lora-thumb { width: 24px; height: 24px; }
.wpw-lora.is-compact .wpw-lora-add { width: 22px; height: 22px; font-size: 10px; }

/* The input: one box with the settings of the next request on top, its images, its text,
   and send in the corner. Its edges line up with the cards above (alignComposer). */
.wpw-composer { flex: none; padding: 4px ${COMPOSER_PAD}px 18px; }
.wpw-composer > * { max-width: 780px; margin-inline: auto; }
.wpw-box { position: relative; border: 1px solid var(--wpw-rule); border-radius: 12px; background: var(--wpw-panel); }
.wpw-box:focus-within { border-color: color-mix(in srgb, var(--wpw-warp) 75%, transparent); }
.wpw-composer.is-drag .wpw-box { border-color: var(--wpw-warp); box-shadow: 0 0 0 3px color-mix(in srgb, var(--wpw-warp) 25%, transparent); }
.wpw-attached { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; padding: 8px 12px 0; }
.wpw-attached:empty { display: none; }
.wpw-input {
  display: block; width: 100%; box-sizing: border-box; padding: 11px 56px 10px 14px; resize: none;
  line-height: ${INPUT_LINE}px; background: transparent; border: 0;
}
.wpw-modal .wpw-input:focus-visible { outline: none; }
.wpw-tools {
  display: flex; align-items: center; gap: 6px; padding: 8px 8px 7px;
  border-bottom: 1px solid var(--wpw-line);
}
.wpw-tools-left { flex: 1; min-width: 0; display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.wpw-tool {
  flex: none; width: 28px; height: 28px; padding: 0; border: 0; border-radius: 6px; background: none;
  display: inline-flex; align-items: center; justify-content: center; cursor: pointer; font-size: 14px; color: var(--wpw-muted);
}
.wpw-tool:hover { background: var(--wpw-raised-hover); color: var(--wpw-ink); }
.wpw-chip {
  display: inline-flex; align-items: center; gap: 6px; height: 26px; box-sizing: border-box; padding: 0 8px;
  background: var(--wpw-ground); border: 1px solid var(--wpw-line); border-radius: 13px; font-size: 12px;
}
.wpw-chip img { width: 20px; height: 20px; object-fit: cover; border-radius: 4px; display: block; }
.wpw-chip.is-base { border-color: color-mix(in srgb, var(--wpw-warp) 60%, transparent); color: var(--wpw-warp); }
.wpw-chip-x { background: none; border: 0; padding: 0 1px; cursor: pointer; font-size: 14px; line-height: 1; color: var(--wpw-muted); }
.wpw-chip-x:hover { color: var(--wpw-red); }
.wpw-start-chip { gap: 6px; padding: 0 4px 0 10px; font-size: 11px; }
/* Use as input changes this choice: it lights up so you see where it went. */
.wpw-start-chip.is-flash { animation: wpw-flash 1.1s ease-out; }
@keyframes wpw-flash {
  0%, 35% {
    background: color-mix(in srgb, var(--wpw-warp) 30%, var(--wpw-ground));
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--wpw-warp) 40%, transparent);
  }
  100% { box-shadow: 0 0 0 3px transparent; }
}
.wpw-modal .wpw-start {
  height: 22px; max-width: 280px; padding: 0 2px; border: 0; background: transparent;
  color: var(--wpw-warp); font-size: 12px; font-weight: 500; cursor: pointer;
}
.wpw-start option { background: var(--wpw-ground); color: var(--wpw-ink); }
.wpw-seg {
  display: inline-flex; align-items: center; height: 26px; overflow: hidden;
  border: 1px solid var(--wpw-line); border-radius: 13px; font-size: 12px;
}
.wpw-seg-label { padding: 0 8px 0 10px; color: var(--wpw-muted); white-space: nowrap; }
.wpw-seg-btn { height: 100%; padding: 0 9px; background: none; border: 0; cursor: pointer; white-space: nowrap; }
.wpw-seg-btn:hover { background: var(--wpw-raised-hover); }
/* A quiet fill: the send button is the one solid colour in the input. */
.wpw-seg-btn.is-on { background: color-mix(in srgb, var(--wpw-ink) 16%, transparent); color: var(--wpw-ink); }
.wpw-seg-count { margin-left: 5px; opacity: 0.6; font-variant-numeric: tabular-nums; }
.wpw-seg-btn.is-on .wpw-seg-count { opacity: 0.85; }
/* Round and the same size whatever it does: write, answer or stop. */
.wpw-send {
  position: absolute; right: 10px; bottom: 10px;
  width: 32px; height: 32px; padding: 0; border-radius: 50%; font-size: 13px;
  display: inline-flex; align-items: center; justify-content: center;
}
.wpw-send.is-stop { background: var(--wpw-yellow); color: #1a1a1a !important; }
.wpw-note { font-size: 12px; margin-top: 6px; padding-left: 4px; color: var(--wpw-muted); }
.wpw-note.is-error { color: var(--wpw-red); }
.wpw-note:empty { display: none; }
`;
