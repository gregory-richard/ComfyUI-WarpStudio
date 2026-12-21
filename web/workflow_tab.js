// Which workflow tab is on screen, for what this page keeps per tab: the last
// results of a node, a prompt that is being written for one.

import { app } from "../../scripts/app.js";
import { nodeKey, workflowKeyOf } from "./warp_route.js";

// While a workflow loads, the canvas already holds the new tab's nodes but the
// frontend only makes that tab the active one at the end of the load, so the
// key would still name the old tab: nothing is matched until the load is over.
let loads = 0;
const watchers = new Set();

export function rootGraph() {
  return app.rootGraph ?? app.graph ?? null;
}

export function tabLoading() {
  return loads > 0;
}

/** The key of the workflow tab on screen; see workflowKeyOf. */
export function workflowKey() {
  const workflow =
    app.extensionManager?.workflow?.activeWorkflow ?? app.workflowManager?.activeWorkflow;
  return workflowKeyOf(workflow, rootGraph());
}

/**
 * A key that finds this node again after an undo or a reload built it anew.
 * Null when that is not certain: during a load, for a node of a tab that is not
 * on screen, and on a frontend without tab ids, where a path or a graph id can
 * come back in another workflow.
 */
export function nodeKeyOf(node) {
  const root = rootGraph();
  const graph = node?.graph;
  if (loads > 0 || !graph || (graph.rootGraph ?? root) !== root) return null;
  const workflow = workflowKey();
  return workflow.startsWith("tab:") ? nodeKey(workflow, root, node) : null;
}

/** Call `fn` each time a workflow is loaded or its tab comes back. */
export function onTabShown(fn) {
  watchers.add(fn);
}

function tellShown() {
  if (loads > 0) return;
  for (const fn of watchers) fn();
}

app.registerExtension({
  name: "warpstudio.workflowTab",

  setup() {
    const original = app.loadGraphData;
    if (typeof original !== "function") return;
    app.loadGraphData = async function (...args) {
      loads++;
      try {
        return await original.apply(this, args);
      } finally {
        loads--;
        tellShown();
      }
    };
  },

  // A newer frontend keeps a tab's graph and shows it again without a load.
  afterLoadGraph() {
    tellShown();
  },
});
