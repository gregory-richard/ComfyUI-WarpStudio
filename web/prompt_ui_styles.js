// The look of the prompt boxes, the strip under them and the details dialog (prompt_ui.js).

export const STYLE = `
/* The layer sits inside ComfyUI's own widget wrapper, which is positioned,
   and copies every metric that decides where a glyph lands. */
.wpe-hl {
  position: absolute; z-index: 0; pointer-events: none; overflow: hidden;
  color: var(--input-text, #dcdcdc);
  white-space: pre-wrap; overflow-wrap: break-word; word-break: normal;
  /* The textarea above is transparent so this layer shows through, which left
     the prompt the colour of the node body rather than of a field. The layer
     covers exactly the textarea's box, so it is what carries the field's own
     background now. */
  background: var(--comfy-input-bg, #222);
}
/* The textarea keeps selection, undo and IME. Only its ink is hidden. */
.wpe-live { position: relative; z-index: 1; background: transparent !important; }
.wpe-live.is-lit { color: transparent !important; }
/* Selecting text paints it in the browser's own selection colour, which is
   opaque - so a selection put plain grey text over the coloured layer and the
   notes stopped being italic while they were highlighted. Keeping the selected
   ink transparent as well leaves the layer showing through, and the highlight
   is a tint rather than a fill so it still shows what is selected. */
.wpe-live.is-lit::selection { color: transparent !important; background: rgba(78,200,232,0.28); }
.wpe-live.is-lit::-moz-selection { color: transparent !important; background: rgba(78,200,232,0.28); }
/* Set while the pointer is over a coloured word that has its own title. */
body.wpe-own-tip .p-tooltip { display: none !important; }
.wpe-tag { color: #4ec8e8; }
/* Two different complaints, told apart at a glance: red is a file that is not
   there, orange is a file that is there and is for another base model. The
   second still loads, so it is a warning rather than an error. */
.wpe-tag-unknown { color: #e0705a; text-decoration: underline wavy rgba(224,112,90,0.5); }
.wpe-tag-other { color: #e59440; text-decoration: underline dotted rgba(229,148,64,0.65); }
.wpe-embed { color: #e8b34e; }
.wpe-note { color: #7b7f86; font-style: italic; }
.wpe-trigger { color: #9ad9a4; }
/* A trigger word whose LoRA is not loaded - switched off, at weight 0, or in
   the second list while that is off. Still coloured, because it is still a
   trigger word and the prompt still sends it; muted, because nothing it was
   written for is there to answer it. */
.wpe-trigger-off { color: #6c8f73; }
/* One LoRA and everything that is its: the tag and its trigger words, in every
   box, while the caret is in any of them. A background only - anything that
   took room would move the glyphs off the textarea's. */
.wpe-linked {
  border-radius: 2px;
  background: rgba(255,255,255,0.1);
  background: color-mix(in srgb, currentColor 22%, transparent);
}

/* The code editor, laid over its textarea by its own measure(), under the strip,
   the grip and the AI Prompt Writer button. The textarea is still there and still laid out,
   so a box goes on being sized from it; it just cannot be seen or pressed. */
.wpc-host {
  position: absolute; z-index: 1; overflow: hidden;
  color: var(--input-text, #dcdcdc); background: var(--comfy-input-bg, #222);
}
.wpe-src { visibility: hidden !important; pointer-events: none !important; }
.wpc-host.is-quiet .cm-scroller { overflow: hidden; }
.wpc-host.is-quiet:hover .cm-scroller,
.wpc-host.is-quiet:focus-within .cm-scroller { overflow: auto; }
.wpc-head .wpe-note { font-weight: 600; font-style: normal; }
/* Nodes 2.0 marks a node select-none, which a textarea ignores and this would not. */
.wpc-host .cm-content { user-select: text; -webkit-user-select: text; }

/* Drawn, never typed: only its colour says it is provisional. */
.wpe-ghost { color: #767e8b; }
.wpe-ghost-key { color: #9aa3b0; }

/* One line along the bottom of the prompt field, for whichever tag the caret
   is in. It replaced a scrolling list of cards - one per LoRA - which repeated
   what the text already said and needed a draggable split to hold them all.
   One line needs no split: it is a fixed strip the prompt reserves room for. */
.wps {
  position: absolute; left: 0; right: 0; bottom: 0; z-index: 2;
  display: flex; align-items: center; gap: 7px; box-sizing: border-box;
  /* The prompt's grip lies along the strip's bottom edge, so the row sits a
     little above centre and the band takes none of a chip. */
  height: 24px; padding: 0 6px 4px; overflow: hidden;
  font-size: 10px; line-height: 1; color: var(--input-text, #dcdcdc);
  /* Darker than the field it sits in, so the two read as separate things. */
  background: var(--comfy-menu-bg, #171718);
  border-top: 1px solid var(--border-color, #3a3a3a);
}
.wps-idle { opacity: 0.45; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.wps-thumb {
  width: 18px; height: 18px; flex: 0 0 18px; border-radius: 3px;
  object-fit: cover; background: #0d0d0d; display: block;
}
.wps-name {
  flex: 0 1 auto; min-width: 3em; font-weight: 600;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.wps-name.is-missing { color: #e0705a; font-weight: 400; }
.wps-by {
  flex: 0 2 auto; min-width: 0; opacity: 0.5;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.wps-by.is-other { color: #e59440; opacity: 0.9; }
/* Everything that can be acted on is the same shape and the same height, so
   the row reads as one line rather than as text with controls dropped in. */
.wps-chip {
  display: inline-flex; align-items: center; height: 15px; flex: 0 0 auto;
  padding: 0 5px; border-radius: 3px; box-sizing: border-box;
  border: 1px solid var(--border-color, #3a3a3a); background: none;
  font: inherit; line-height: 1; white-space: nowrap; color: inherit;
}
.wps-weight { color: #4ec8e8; font-family: ui-monospace, Consolas, monospace; }
/* The trigger words go last, where clipping them costs the least: they are a
   convenience, and the same words are one Tab away. */
.wps-words { display: flex; align-items: center; gap: 4px; margin-left: auto;
  min-width: 0; overflow: hidden; }
.wps-word { color: #9ad9a4; cursor: pointer; max-width: 11em;
  overflow: hidden; text-overflow: ellipsis; display: inline-block; }
.wps-word:hover { border-color: #9ad9a4; }
.wps-key { flex: 0 0 auto; opacity: 0.4; font-size: 11px; }
/* The word the caret is in, when that is what brought the LoRA up. */
.wps-via { flex: 0 1 auto; min-width: 2em; max-width: 9em; color: #9ad9a4;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.wps-via.is-off { color: #6c8f73; }
.wps-from { flex: 0 0 auto; opacity: 0.45; }
.wps-state { flex: 0 0 auto; opacity: 0.6; }
.wps-link {
  flex: 0 0 auto; text-decoration: none; color: #4ec8e8; opacity: 0.75;
  font-size: 12px; line-height: 1;
}
.wps-link:hover { opacity: 1; }
.wps-do { cursor: pointer; }
.wps-do:hover { border-color: #4ec8e8; color: #4ec8e8; }
/* The whole line does it, not just the chip. The chip is 15px tall before the
   canvas is scaled, so on a node zoomed out to fit it is a few pixels of
   target - and the words beside it look like part of the same control. */
.wps-offer { cursor: pointer; }
.wps-offer:hover .wps-do { border-color: #4ec8e8; color: #4ec8e8; }

/* A band along the bottom of each box, to set its height by hand. Quiet, since
   a list sizes itself to what it holds and most of the time there is nothing
   to do here - but never invisible. Hidden until hovered, nobody found it: a
   seven-pixel strip with nothing on it is not something anyone points at. */
.wps-grip { position: absolute; left: 0; right: 0; bottom: 0; height: 7px; z-index: 3; cursor: ns-resize; }
.wps-grip::after {
  content: ""; position: absolute; left: 50%; bottom: 2px; width: 28px; height: 2px;
  transform: translateX(-50%); border-radius: 1px; opacity: 0.22;
  background: var(--input-text, #dcdcdc);
}
.wps-grip:hover::after, .wps-grip.is-held::after { opacity: 0.6; }
.wps-open { cursor: pointer; }
.wps-open:hover { color: #4ec8e8; }

/* The details of one LoRA, at a size where the preview is worth looking at.
   The strip can only ever be a line; this is where the whole picture, every
   trigger word and the link live. */
.wpd-backdrop {
  position: fixed; inset: 0; z-index: 1500; background: rgba(0,0,0,0.62);
  display: flex; align-items: center; justify-content: center;
}
.wpd-modal {
  --wpd-warp: #4ec8e8;
  --wpd-rule: var(--border-color, #3a3a3a);
  width: min(860px, 92vw); max-height: 88vh;
  display: grid; grid-template-columns: minmax(0, 1fr) 300px;
  background: var(--comfy-menu-bg, #202020); color: var(--input-text, #dcdcdc);
  border: 1px solid var(--wpd-rule); border-radius: 6px; overflow: hidden;
  box-shadow: 0 24px 70px rgba(0,0,0,0.55); font-size: 12px;
}
.wpd-modal.is-bare { grid-template-columns: 1fr; width: min(420px, 92vw); }
.wpd-shot {
  display: flex; align-items: center; justify-content: center;
  background: #0d0d0d; min-height: 240px; overflow: hidden;
}
.wpd-shot img { max-width: 100%; max-height: 84vh; display: block; object-fit: contain; }
.wpd-side { display: flex; flex-direction: column; min-width: 0; overflow-y: auto; padding: 14px; gap: 10px; }
.wpd-title { font-size: 14px; font-weight: 600; overflow-wrap: break-word; }
.wpd-meta { opacity: 0.6; overflow-wrap: break-word; }
.wpd-file {
  font-family: ui-monospace, Consolas, monospace; font-size: 10px; opacity: 0.45;
  overflow-wrap: anywhere;
}
.wpd-label { font-size: 10px; opacity: 0.5; text-transform: uppercase; letter-spacing: 0.05em; }
.wpd-words { display: flex; flex-wrap: wrap; gap: 4px; }
.wpd-word {
  background: none; border: 1px solid var(--wpd-rule); color: #9ad9a4;
  border-radius: 3px; font: inherit; padding: 2px 6px; cursor: pointer;
  text-align: left; overflow-wrap: anywhere;
}
.wpd-word:hover { border-color: #9ad9a4; }
.wpd-word.is-in { opacity: 0.4; }
.wpd-foot { margin-top: auto; display: flex; gap: 6px; padding-top: 8px; }
.wpd-btn {
  background: none; border: 1px solid var(--wpd-rule); color: inherit;
  border-radius: 4px; font: inherit; padding: 4px 10px; cursor: pointer;
  text-decoration: none; display: inline-flex; align-items: center;
}
.wpd-btn:hover { border-color: var(--wpd-warp); color: var(--wpd-warp); }
`;
