import assert from "node:assert/strict";
import { test } from "node:test";

import {
  activate,
  collectSends,
  remember,
  resultKey,
  settleActive,
  SHARED_WORKFLOW,
  sortedNames,
  validateRoute,
  workflowKeyOf,
} from "../../web/warp_route.js";

function send(name, index, opts = {}) {
  return {
    type: "Warp Send",
    widgets: [
      { name: "name", value: name },
      { name: "index", value: index },
    ],
    properties: { active: !!opts.active },
    mode: opts.mode ?? 0,
    inputs: [{ name: "warp", link: "link" in opts ? opts.link : 5 }],
  };
}

function infos(...nodes) {
  return collectSends({ _nodes: nodes });
}

test("collectSends finds sends in nested subgraphs", () => {
  const deep = { type: "Group", subgraph: { _nodes: [send("Deep", 3)] } };
  const inner = {
    type: "Group",
    subgraph: { _nodes: [send("Inner", 2), deep] },
  };
  const root = { _nodes: [send("Krea 2", 7, { active: true }), { type: "Other" }, inner] };
  const found = collectSends(root);
  assert.equal(found.length, 3);
  const krea = found.find((s) => s.name === "Krea 2");
  assert.equal(krea.graph, root);
  assert.equal(krea.index, 7);
  assert.equal(krea.active, true);
  assert.equal(krea.muted, false);
  assert.equal(krea.hasWarp, true);
  assert.equal(found.find((s) => s.name === "Inner").graph, inner.subgraph);

  const two = collectSends({
    _nodes: [send("A", 1), { type: "Group", subgraph: { _nodes: [send("B", 2)] } }],
  });
  assert.equal(two.length, 2);
});

test("validateRoute: no sends", () => {
  assert.deepEqual(validateRoute([]), {
    ok: false,
    error: "Warp Select: this workflow has no Warp Send.",
  });
});

test("validateRoute: duplicate name", () => {
  const r = validateRoute(infos(send("A", 1, { active: true }), send("A", 2)));
  assert.equal(r.error, 'Warp Select: two Warp Sends are named "A".');
  assert.equal(r.ok, false);
});

test("validateRoute: duplicate index", () => {
  const r = validateRoute(infos(send("A", 1, { active: true }), send("B", 1)));
  assert.equal(r.error, "Warp Select: two Warp Sends use index 1.");
});

test("validateRoute: none active", () => {
  const r = validateRoute(infos(send("A", 1), send("B", 2)));
  assert.equal(r.error, "Warp Select: no Warp Send is active.");
});

test("validateRoute: deleted active send", () => {
  // The previously active Send is gone; the rest are inactive.
  const r = validateRoute(infos(send("B", 2)));
  assert.equal(r.error, "Warp Select: no Warp Send is active.");
});

test("validateRoute: muted or bypassed", () => {
  for (const mode of [2, 4]) {
    const r = validateRoute(infos(send("A", 1, { active: true, mode })));
    assert.equal(r.error, 'Warp Select: the active Warp Send "A" is muted or bypassed.');
  }
});

test("validateRoute: active send inside a muted or bypassed subgraph", () => {
  for (const mode of [2, 4]) {
    const host = { type: "Group", mode, subgraph: { _nodes: [send("A", 1, { active: true })] } };
    const sends = collectSends({ _nodes: [send("B", 2), host] });
    assert.equal(sends.find((s) => s.name === "A").muted, true);
    assert.equal(sends.find((s) => s.name === "B").muted, false);
    const r = validateRoute(sends);
    assert.equal(r.error, 'Warp Select: the active Warp Send "A" is muted or bypassed.');
  }
  // Deeper still: a bypassed host two levels up mutes the Send too.
  const inner = { type: "Group", mode: 0, subgraph: { _nodes: [send("C", 3, { active: true })] } };
  const outer = { type: "Group", mode: 4, subgraph: { _nodes: [inner] } };
  const r = validateRoute(collectSends({ _nodes: [outer] }));
  assert.equal(r.error, 'Warp Select: the active Warp Send "C" is muted or bypassed.');
});

test("validateRoute: no warp link", () => {
  for (const link of [null, undefined]) {
    const r = validateRoute(infos(send("A", 1, { active: true, link })));
    assert.equal(r.error, 'Warp Select: the active Warp Send "A" has no warp input.');
  }
});

test("validateRoute ok", () => {
  const sends = infos(send("A", 1), send("B", 2, { active: true }));
  const r = validateRoute(sends);
  assert.equal(r.ok, true);
  assert.equal(r.send.name, "B");
});

test("activate clears others", () => {
  const nodes = [send("A", 1, { active: true }), send("B", 2), send("C", 3, { active: true })];
  const sends = infos(...nodes);
  activate(sends, nodes[1]);
  assert.deepEqual(
    nodes.map((n) => n.properties.active === true),
    [false, true, false]
  );
});

test("sortedNames orders by index", () => {
  const sends = infos(send("Krea 2", 7), send("Flux 2", 1));
  assert.deepEqual(sortedNames(sends), ["Flux 2", "Krea 2"]);
});

// --- Which workflow tab a run belongs to ---------------------------------------

const GRAPH_ID = "6f1c2d3e-0000-4000-8000-000000000001";

test("workflowKeyOf: the tab's instance id comes first", () => {
  const tab = { instanceId: "abc", path: "workflows/a.json" };
  assert.equal(workflowKeyOf(tab, { id: GRAPH_ID }), "tab:abc");
});

test("workflowKeyOf: two tabs with the same content still differ", () => {
  const a = { instanceId: "one", path: "workflows/a.json" };
  const b = { instanceId: "two", path: "workflows/a (2).json" };
  const graph = { id: GRAPH_ID };
  assert.notEqual(workflowKeyOf(a, graph), workflowKeyOf(b, graph));
});

test("workflowKeyOf: a renamed tab keeps its key when it has an instance id", () => {
  const tab = { instanceId: "abc", path: "workflows/a.json" };
  const before = workflowKeyOf(tab, null);
  tab.path = "workflows/b.json";
  assert.equal(workflowKeyOf(tab, null), before);
});

test("workflowKeyOf: falls back to the path, then the graph id, then one shared key", () => {
  assert.equal(
    workflowKeyOf({ path: "workflows/a.json" }, { id: GRAPH_ID }),
    "path:workflows/a.json"
  );
  assert.equal(workflowKeyOf(null, { id: GRAPH_ID }), `graph:${GRAPH_ID}`);
  assert.equal(workflowKeyOf({}, { id: GRAPH_ID }), `graph:${GRAPH_ID}`);
  assert.equal(workflowKeyOf(undefined, undefined), SHARED_WORKFLOW);
  assert.equal(workflowKeyOf(null, {}), SHARED_WORKFLOW);
});

test("workflowKeyOf: the all-zero graph id is no id", () => {
  const zero = { id: "00000000-0000-0000-0000-000000000000" };
  assert.equal(workflowKeyOf(null, zero), SHARED_WORKFLOW);
});

test("resultKey: same name in two workflows, two keys; no clash through the separator", () => {
  assert.notEqual(resultKey("tab:a", "Flux"), resultKey("tab:b", "Flux"));
  assert.equal(resultKey("tab:a", "Flux"), resultKey("tab:a", "Flux"));
  assert.notEqual(resultKey("a", "b|c"), resultKey("a|b", "c"));
  assert.notEqual(resultKey("a", null), resultKey("a", "null"));
});

test("remember keeps the newest entries up to the bound", () => {
  const map = new Map();
  for (const key of ["a", "b", "c"]) remember(map, key, key.toUpperCase(), 2);
  assert.deepEqual(
    [...map.entries()],
    [
      ["b", "B"],
      ["c", "C"],
    ]
  );
});

test("remember: writing a key again makes it the newest", () => {
  const map = new Map();
  remember(map, "a", 1, 2);
  remember(map, "b", 2, 2);
  remember(map, "a", 3, 2);
  remember(map, "c", 4, 2);
  assert.deepEqual(
    [...map.entries()],
    [
      ["a", 3],
      ["c", 4],
    ]
  );
});

const activeNames = (sends) => sends.filter((s) => s.active).map((s) => s.name);

test("a pasted copy of the active Send leaves the original active", () => {
  const original = send("Krea 2", 7, { active: true });
  // A copy that sorts first is not the active one because of it.
  const copy = send("Krea 2 copy", 2, { active: true });
  const sends = infos(copy, original);
  settleActive(sends, new Set([copy]));
  assert.deepEqual(activeNames(sends), ["Krea 2"]);
  assert.equal(copy.properties.active, false);
  assert.equal(original.properties.active, true);
});

test("a copy whose original is gone is the active Send", () => {
  const copy = send("Krea 2", 7, { active: true });
  const sends = infos(send("SDXL", 1), copy);
  settleActive(sends, new Set([copy]));
  assert.deepEqual(activeNames(sends), ["Krea 2"]);
});

test("of several active Sends the first by index stays", () => {
  const sends = infos(send("B", 5, { active: true }), send("A", 3, { active: true }), send("C", 1));
  settleActive(sends);
  assert.deepEqual(activeNames(sends), ["A"]);
});
