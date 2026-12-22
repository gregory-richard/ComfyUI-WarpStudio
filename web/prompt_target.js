// Which Prompt + LoRAs node a LoRA goes to, when the request comes from the
// sidebar and there is no node under the cursor. Takes `app` as an argument so
// it imports nothing from ComfyUI.

import { addEmbedding, cycleLora, hasEmbedding, loraState } from "./prompt_marks.js";

export const PROMPT_NODE = "Warp Lora Prompt";

export const TEXT_WIDGET = "text";
export const LIST_WIDGET = "loras";
/** The text boxes of a Prompt + LoRAs, in the order they are drawn. */
export const BOX_WIDGETS = [TEXT_WIDGET, LIST_WIDGET, "loras_2"];

let lastUsedNode = null;

// The node object itself, not its id: ids are small integers that repeat from
// one workflow to the next, and a remembered 3 must not become another graph's 3.
export function noteUsed(node) {
  if (node) lastUsedNode = node;
}

export function lastUsed() {
  return lastUsedNode;
}

/** Selection first, then the last one used, then the only one there is.
 *
 * Every argument is node objects, matched by identity: a subgraph's node 3 is
 * not the root's node 3, and neither is the 3 of a workflow opened since.
 */
export function pickTarget(promptNodes, selectedNodes, lastUsedNode) {
  const nodes = promptNodes || [];
  const selected = new Set(selectedNodes || []);
  const picked = nodes.find((n) => selected.has(n));
  if (picked) return picked;
  if (lastUsedNode && nodes.includes(lastUsedNode)) return lastUsedNode;
  return nodes.length === 1 ? nodes[0] : null;
}

const isPrompt = (n) => n && (n.type === PROMPT_NODE || n.comfyClass === PROMPT_NODE);

/** The nodes of the graph on screen: an open subgraph's, else the workflow's. */
function nodesOnScreen(app) {
  const graph = app?.canvas?.graph ?? app?.graph;
  return Array.from(graph?._nodes ?? graph?.nodes ?? []);
}

/** The Prompt + LoRAs nodes of the graph on screen. A node in a graph that is
 *  not shown is out of reach. */
export function promptNodesOf(app) {
  return nodesOnScreen(app).filter(isPrompt);
}

/* The selected nodes themselves. selectedItems is the current API; the
   deprecated selected_nodes is read only on a frontend without it. */
function selectionOf(app) {
  const canvas = app?.canvas;
  if (!canvas) return [];
  if (canvas.selectedItems) return [...canvas.selectedItems];
  return Object.values(canvas.selected_nodes || {});
}

export function currentTarget(app) {
  return pickTarget(promptNodesOf(app), selectionOf(app), lastUsed());
}

/** The Prompt + LoRAs nodes a Gallery click can reach, in the picker's order.
 *
 * listed is listTargets of the root graph ({node, label}, named after their
 * groups); onScreen is promptNodesOf(app). A listed node in another graph is
 * out of reach; a node on screen that the list missed comes last, by title.
 */
export function reachableTargets(listed, onScreen) {
  const here = new Set(onScreen || []);
  const out = (listed || []).filter((target) => here.has(target.node));
  const have = new Set(out.map((target) => target.node));
  for (const node of here) {
    if (!have.has(node)) out.push({ node, label: targetLabel(node, onScreen) });
  }
  return out;
}

/** Where a Gallery click goes: the node currentTarget picks, else the first the
 *  picker lists, so a click always lands in the node the picker names. */
export function galleryTarget(app, ordered) {
  return currentTarget(app) ?? ordered?.[0]?.node ?? null;
}

/** The picker's choice. It is noted as used, which is all it takes unless
 *  another Prompt + LoRAs node is selected: a selection wins, so then the
 *  chosen node is selected in its place. Any other selection is left alone. */
export function chooseTarget(app, node) {
  if (!node) return;
  noteUsed(node);
  const rival = selectionOf(app).some((n) => isPrompt(n) && n !== node);
  if (rival) app?.canvas?.selectNode?.(node);
}

export const OPEN_GALLERY = "warpstudio:open-gallery";

/** The Browse LoRAs button: select its node, then ask the panel for the Gallery.
 *
 * A button click does not select its node on the canvas, so another prompt
 * node that was being typed in would stay selected and win the target. Selecting
 * it here also counts it as used (its onSelected) and moves the Gallery's line
 * (the canvas's onSelectionChange). The event carries the node itself.
 */
export function requestGallery(app, node, events = globalThis.window) {
  app?.canvas?.selectNode?.(node);
  events?.dispatchEvent(new CustomEvent(OPEN_GALLERY, { detail: { node, nodeId: node.id } }));
}

const widgetOf = (node, name) => (node?.widgets || []).find((w) => w.name === name);

/** The textarea showing one of those widgets under either node renderer, or null.
 *
 * With the canvas renderer ComfyUI overlays a plain textarea and hangs it off
 * the widget as inputEl, so the widget says which box is which. With Nodes 2.0
 * the widget is a Vue component with no element on it to ask: the node's own
 * subtree holds one textarea per shown box instead, in the order the widgets
 * are in, so the box is found by counting.
 */
export function textareaOf(app, node, widget) {
  if (!widget) return null;
  const overlaid = widget.inputEl ?? widget.element;
  if (overlaid?.tagName === "TEXTAREA" && overlaid.isConnected) return overlaid;
  // Ids repeat across subgraphs: a node that is not on screen must not get another's boxes.
  if (node.graph !== app.canvas?.graph) return null;
  const root = document.querySelector(`[data-node-id="${node.id}"]`);
  const shown = (node.widgets ?? []).filter((w) => BOX_WIDGETS.includes(w.name) && !w._wpeHidden);
  return root?.querySelectorAll("textarea")[shown.indexOf(widget)] ?? null;
}

/** The element something can float above a box in, given the box's holder.
 *
 * The canvas renderer's holder shows what sticks out of it. The one of Nodes
 * 2.0 clips it, so there it is the nearest positioned frame around that doesn't.
 */
export function floatFrame(holder, styleOf = getComputedStyle) {
  const shows = (frame) => styleOf(frame).overflow === "visible";
  if (shows(holder)) return holder;
  let frame = holder.parentElement;
  while (frame && !(shows(frame) && styleOf(frame).position !== "static")) {
    frame = frame.parentElement;
  }
  return frame ?? holder;
}

/** The text of the list a click lands in: the node's hook, else its first list. */
function listText(node) {
  if (typeof node?._warppipeListText === "function") return node._warppipeListText();
  return String(widgetOf(node, LIST_WIDGET)?.value ?? "");
}

function promptText(node) {
  if (typeof node?._warppipePromptText === "function") return node._warppipePromptText();
  return String(widgetOf(node, TEXT_WIDGET)?.value ?? "");
}

/** One click on a LoRA: absent -> on, on -> parked, parked -> on.
 *  Returns the new state, or null when the node has no list to change. */
export function cycleInNode(node, stem) {
  if (!node) return null;
  if (typeof node._warppipeCycleLora === "function") {
    const state = node._warppipeCycleLora(stem);
    if (state) node.setDirtyCanvas?.(true, true);
    return state ?? null;
  }
  const widget = widgetOf(node, LIST_WIDGET);
  if (!widget) return null;
  const got = cycleLora(String(widget.value ?? ""), stem);
  widget.value = got.text;
  node.setDirtyCanvas?.(true, true);
  return got.state;
}

/** "on", "parked" or null: how the node's list holds this LoRA right now. */
export function markIn(node, stem) {
  if (!node) return null;
  return loraState(listText(node), stem);
}

/** Add an embedding to the prose. True when it was added, false when it was
 *  already there or the node has no prose box. */
export function addEmbeddingToNode(node, stem) {
  if (!node) return false;
  if (typeof node._warppipeAddEmbedding === "function") {
    const added = node._warppipeAddEmbedding(stem) === true;
    if (added) node.setDirtyCanvas?.(true, true);
    return added;
  }
  const widget = widgetOf(node, TEXT_WIDGET);
  if (!widget) return false;
  const before = String(widget.value ?? "");
  const next = addEmbedding(before, stem);
  if (next === before) return false;
  widget.value = next;
  node.setDirtyCanvas?.(true, true);
  return true;
}

export function embeddingIn(node, stem) {
  return node ? hasEmbedding(promptText(node), stem) : false;
}

export const PROMPT_CHANGED = "warpstudio:prompt-changed";

/* Loaders: the checkpoint and diffusion-model loaders a card can load into. */
export const LOADERS = {
  CheckpointLoaderSimple: { widget: "ckpt_name", kind: "checkpoints" },
  UNETLoader: { widget: "unet_name", kind: "diffusion_models" },
};

const loaderTypeOf = (node) => {
  const type = node?.type ?? node?.comfyClass;
  return Object.hasOwn(LOADERS, type) ? type : null;
};

/** The widget a loader names its model in; null for any other node. */
const modelWidgetOf = (node) => {
  const type = loaderTypeOf(node);
  return type ? widgetOf(node, LOADERS[type].widget) : null;
};

let lastLoaderNode = null;

export function noteLoaderUsed(node) {
  if (node) lastLoaderNode = node;
}

/** The loaders of one kind in the graph on screen. */
export function loaderNodesOf(app, kind) {
  return nodesOnScreen(app).filter((n) => LOADERS[loaderTypeOf(n)]?.kind === kind);
}

/** Selection first, then the last one used, then the only one there is. */
export function currentLoader(app, kind) {
  return pickTarget(loaderNodesOf(app, kind), selectionOf(app), lastLoaderNode);
}

/** The server writes "a/b.safetensors"; a Windows ComfyUI lists "a\b.safetensors". */
export function sameModelName(a, b) {
  const slashed = (text) =>
    String(text ?? "")
      .replaceAll("\\", "/")
      .toLowerCase();
  return slashed(a) === slashed(b);
}

/** Put a model name in a loader's widget the way picking it from the list does.
 *  False when the node has no such widget or the name is not one of its options. */
export function setLoaderModel(node, name, canvas = node?.graph?.canvas) {
  const widget = modelWidgetOf(node);
  if (!widget) return false;
  const values = widget.options?.values;
  const list = typeof values === "function" ? values() : values;
  const option = Array.isArray(list)
    ? list.includes(name)
      ? name
      : list.find((item) => sameModelName(item, name))
    : undefined;
  if (option === undefined) return false;
  widget.value = option;
  try {
    widget.callback?.(option, canvas, node);
  } finally {
    node.setDirtyCanvas?.(true, true);
  }
  return true;
}

export function loadedModel(node) {
  return String(modelWidgetOf(node)?.value ?? "");
}

const titleOf = (node) => node?.title || "Prompt + LoRAs";

/** What the target line calls a node: its title, and its id as well when
 *  another of promptNodes has the same title, so the line tells them apart. */
export function targetLabel(node, promptNodes = []) {
  const title = titleOf(node);
  const twin = node && (promptNodes || []).some((n) => n !== node && titleOf(n) === title);
  return twin ? `${title} · #${node.id}` : title;
}
