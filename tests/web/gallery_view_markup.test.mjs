import assert from "node:assert/strict";
import { test } from "node:test";

import { cardModel } from "../../web/gallery_core.js";
import {
  COPY,
  addButtonHtml,
  bandHtml,
  cardHtml,
  destinationHtml,
  destinationMenuHtml,
  onlyBaseHtml,
  safeUrl,
  targetHtml,
  typeSwitchHtml,
  versionMenuHtml,
} from "../../web/gallery_view.js";

// The panel's escapeHtml, as it is.
const escapeHtml = (text) =>
  String(text)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");

const ui = (fields) => ({ mark: null, versions: 1, versionLabel: "v1", ...fields });

const model = (fields) => ({
  key: "pony/maker - glow - v1 (pony).safetensors",
  card: "loras:pony/maker - glow - v1 (pony).safetensors",
  title: "Glow",
  creator: "maker",
  detail: "v1 · Pony",
  triggers: 0,
  url: null,
  thumbnail: null,
  stem: "maker - glow - v1 (pony)",
  missing: false,
  ...fields,
});

test("cardHtml escapes an HTML title", () => {
  const html = cardHtml(model({ title: "<img src=x onerror=1>" }), ui(), escapeHtml);
  assert.ok(html.includes("&lt;img src=x onerror=1&gt;"));
  assert.ok(!html.includes("<img"));
});

test("cardHtml blurs only when asked to", () => {
  const blurred = (options) =>
    cardHtml(model(), ui(options), escapeHtml).includes('data-mature="blur"');
  assert.equal(blurred({ blur: true }), true);
  assert.equal(blurred({ blur: false }), false);
  assert.equal(blurred({}), false);
});

test("cardHtml escapes every other field too", () => {
  const evil = '"><script>x</script>';
  const html = cardHtml(
    model({
      card: evil,
      creator: evil,
      detail: evil,
      stem: evil,
      triggers: 2,
      url: `https://example.test/${evil}`,
      thumbnail: `/t?${evil}`,
    }),
    ui(),
    escapeHtml
  );
  assert.ok(!html.includes("<script>"));
  assert.ok(!html.includes(evil));
  // key, stem (the tooltip), thumbnail, creator and url: five escaped copies.
  assert.equal(html.split("&quot;&gt;&lt;script&gt;").length - 1, 5);
});

test("cardHtml keeps an empty creator row, so heights match", () => {
  const html = cardHtml(model({ creator: "" }), ui(), escapeHtml);
  assert.ok(html.includes('<span class="cu-g-creator"></span>'));
});

test("cardHtml keeps every row from cardModel's gaps", () => {
  const html = cardHtml(
    cardModel({ id: "misc/amber.safetensors", folder: "misc", name: "Amber" }),
    ui(),
    escapeHtml
  );
  assert.ok(html.includes('<span class="cu-g-creator"></span>'));
  assert.ok(html.includes('<span class="cu-g-title">Amber</span>'));
});

test("cardHtml shows a lazy thumbnail, or the stem without one", () => {
  const withImage = cardHtml(model({ thumbnail: "/t?a&b" }), ui(), escapeHtml);
  assert.ok(withImage.includes('<img src="/t?a&amp;b" alt="" loading="lazy"'));
  assert.ok(!withImage.includes("cu-g-noimg"));
  const without = cardHtml(model(), ui(), escapeHtml);
  assert.ok(without.includes('<span class="cu-g-noimg">maker - glow - v1 (pony)</span>'));
});

test("cardHtml: the face holds no button, and the link sits beside it", () => {
  const html = cardHtml(model({ url: "https://example.test/models/1" }), ui(), escapeHtml);
  // Add and the actions are painted into their slots later; the card itself has none.
  assert.equal((html.match(/<button/g) || []).length, 0);
  assert.ok(html.indexOf('<div class="cu-g-pick"') < html.indexOf("<a "));
  assert.ok(html.includes('href="https://example.test/models/1"'));
  assert.ok(html.includes('target="_blank" rel="noopener noreferrer"'));
});

test("cardHtml shows the badge only with trigger words", () => {
  assert.ok(!cardHtml(model(), ui(), escapeHtml).includes("cu-g-badge"));
  const html = cardHtml(model({ triggers: 3 }), ui(), escapeHtml);
  assert.ok(html.includes('title="3 trigger words"'));
  assert.ok(html.includes("⊕ 3</span>"));
});

test("cardHtml links only to a web page", () => {
  assert.ok(!cardHtml(model(), ui(), escapeHtml).includes("<a "));
  assert.ok(!cardHtml(model({ url: "javascript:alert(1)" }), ui(), escapeHtml).includes("<a "));
  assert.equal(safeUrl("HTTPS://example.test"), "HTTPS://example.test");
  assert.equal(safeUrl("data:text/html,x"), null);
  assert.equal(safeUrl(null), null);
});

test("bandHtml escapes the base and counts the cards", () => {
  const band = { base: "<b>Pony</b>", fits: true, entries: [{}, {}] };
  const html = bandHtml(band, { fits: true, fitTitle: "Made for <b>Pony</b>" }, escapeHtml);
  assert.ok(!html.includes("<b>"));
  assert.ok(html.includes('data-g-band="&lt;b&gt;Pony&lt;/b&gt;"'));
  assert.ok(html.includes('data-workflow="true"'));
  assert.ok(html.includes("2 LoRAs"));
  assert.ok(bandHtml({ base: "x", entries: [{}] }, {}, escapeHtml).includes("1 LoRA<"));
  assert.ok(
    bandHtml({ base: "x", entries: [{}] }, { noun: "model" }, escapeHtml).includes("1 model<")
  );
});

test("bandHtml says for this workflow, never fits, and always keeps the marker", () => {
  const html = bandHtml({ base: "SDXL", entries: [] }, { fits: true }, escapeHtml);
  assert.ok(html.includes("for this workflow"));
  assert.ok(!html.includes("fits"));
  const quiet = bandHtml({ base: "SDXL", entries: [] }, { fits: false, quiet: true }, escapeHtml);
  assert.ok(quiet.includes('class="cu-g-fit"'));
  assert.ok(quiet.includes('data-workflow="false" data-quiet'));
});

test("bandHtml folds: data-folded, a button head, and a grid that stays empty", () => {
  const open = bandHtml({ base: "SDXL", entries: [{}] }, {}, escapeHtml);
  assert.ok(!open.includes("data-folded"));
  assert.ok(open.includes('aria-expanded="true"'));
  const folded = bandHtml({ base: "SDXL", entries: [{}] }, { folded: true }, escapeHtml);
  assert.ok(folded.includes(" data-folded"));
  assert.ok(folded.includes('aria-expanded="false"'));
  assert.ok(/<button[^>]*data-g-fold/.test(folded));
  assert.ok(folded.endsWith('<div class="cu-g-grid"></div></section>'));
});

test("bandHtml with no base is one flat grid with no head", () => {
  const html = bandHtml({ base: null, entries: [{}, {}] }, {}, escapeHtml);
  assert.ok(!html.includes("cu-group-head"));
  assert.ok(html.includes('class="cu-g-grid"'));
});

test("cardHtml marks the card, and its Add slot is there either way", () => {
  const on = cardHtml(model(), ui({ mark: "on" }), escapeHtml);
  assert.ok(
    on.includes(
      'class="cu-g-card" data-g-key="loras:pony/maker - glow - v1 (pony).safetensors" data-mark="on"'
    )
  );
  const none = cardHtml(model(), ui(), escapeHtml);
  assert.ok(!none.includes("data-mark"));
  // The state shows on the Add button now; no second mark over the picture.
  assert.ok(!none.includes("data-g-mark"));
  assert.ok(none.includes('<span class="cu-g-add" data-g-add></span>'));
});

test("cardHtml: the picture is not a button, so pressing it changes nothing", () => {
  const html = cardHtml(model(), ui(), escapeHtml);
  assert.match(html, /<div class="cu-g-pick" title="maker - glow - v1 \(pony\)">/);
  assert.doesNotMatch(html, /<button[^>]*class="cu-g-pick"/);
});

test("addButtonHtml: Add, then the LoRA's state, named after the node", () => {
  const add = addButtonHtml({ type: "loras", mark: null, node: "Girl" }, escapeHtml);
  assert.match(
    add,
    /data-g-add-btn[^>]*title="Add to Girl" aria-label="Add to Girl"><i class="pi pi-plus"/
  );
  const on = addButtonHtml({ type: "loras", mark: "on", node: "Girl" }, escapeHtml);
  assert.match(on, /data-on[^>]*title="Park in Girl"[^>]*><i class="pi pi-check"/);
  const parked = addButtonHtml({ type: "loras", mark: "parked", node: "Girl" }, escapeHtml);
  assert.match(parked, /data-parked[^>]*title="Turn on in Girl"[^>]*><i class="pi pi-pause"/);
  assert.doesNotMatch(add + on + parked, /disabled/);
});

test("addButtonHtml: an embedding or a model in already can't be added twice", () => {
  const emb = addButtonHtml({ type: "embeddings", mark: "on", node: "Girl" }, escapeHtml);
  assert.match(emb, /data-on disabled[^>]*title="In Girl"/);
  const model = addButtonHtml({ type: "models", mark: null, node: "Load Checkpoint" }, escapeHtml);
  assert.match(model, /title="Load in Load Checkpoint"/);
  const loaded = addButtonHtml({ type: "models", mark: "on", node: "Load Checkpoint" }, escapeHtml);
  assert.match(loaded, /disabled[^>]*title="Loaded in Load Checkpoint"/);
});

test("addButtonHtml: without a node it says why, disabled; escapes the name", () => {
  const none = addButtonHtml(
    { type: "loras", mark: null, node: "", why: COPY.noPrompt },
    escapeHtml
  );
  assert.match(none, /disabled[^>]*title="No Prompt \+ LoRAs node in this workflow"/);
  const odd = addButtonHtml({ type: "loras", mark: null, node: '<b>"x"</b>' }, escapeHtml);
  assert.doesNotMatch(odd, /<b>/);
});

test("onlyBaseHtml: a toggle that names the workflow's base", () => {
  const on = onlyBaseHtml("Krea 2", true, escapeHtml);
  assert.match(on, /<button type="button" class="cu-g-only" data-g-only aria-pressed="true"/);
  assert.match(on, />Only Krea 2</);
  assert.match(onlyBaseHtml("<i>", false, escapeHtml), /aria-pressed="false"[^]*&lt;i&gt;/);
});

test("cardHtml draws a version chip only for a stack, beside the face", () => {
  const stacked = cardHtml(model(), ui({ versions: 3, versionLabel: "v<2>" }), escapeHtml);
  // A small pill like the type pill: a stack icon and the number, no words, no caret.
  const chip = stacked.match(/<button[^>]*data-g-vers[^>]*>([\s\S]*?)<\/button>/);
  assert.ok(chip, stacked);
  assert.ok(chip[1].includes("pi-clone") && chip[1].includes(">3<"), chip[1]);
  assert.ok(!stacked.includes("versions ▾"));
  assert.ok(stacked.includes("data-g-vers"));
  assert.ok(stacked.includes("v&lt;2&gt;"));
  assert.ok(!stacked.includes("v<2>"));
  const face = stacked.slice(stacked.indexOf('<div class="cu-g-pick"'), stacked.indexOf("</div>"));
  assert.ok(!face.includes("data-g-vers"));
  assert.ok(!cardHtml(model(), ui({ versions: 1 }), escapeHtml).includes("data-g-vers"));
});

test("versionMenuHtml lists the versions with their dates and marks the shown one", () => {
  const html = versionMenuHtml(
    [
      { id: "a/<x>.safetensors", label: "v<2>", date: "2026-02-01", current: true },
      { id: "a/y.safetensors", label: "v1", date: "", current: false },
    ],
    escapeHtml
  );
  assert.equal(html.match(/<button/g).length, 2);
  assert.ok(html.includes('data-g-ver="a/&lt;x&gt;.safetensors"'));
  assert.ok(html.includes("v&lt;2&gt;"));
  assert.ok(html.includes("2026-02-01"));
  assert.equal(html.match(/aria-current="true"/g).length, 1);
});

test("typeSwitchHtml offers the types that have files, with the current one selected", () => {
  const html = typeSwitchHtml(["loras", "embeddings"], "loras", escapeHtml);
  assert.equal(html.match(/<button/g).length, 2);
  assert.ok(/data-g-type="loras"[^>]*aria-pressed="true"[^>]*>LoRAs</.test(html));
  assert.ok(/data-g-type="embeddings"[^>]*aria-pressed="false"[^>]*>Embeddings</.test(html));
  assert.ok(!html.includes("Models"));
  assert.equal(typeSwitchHtml([], "loras", escapeHtml), "");
  // In their own order whatever order they come in.
  const all = typeSwitchHtml(["embeddings", "models", "loras"], "models", escapeHtml);
  assert.ok(all.indexOf("LoRAs") < all.indexOf("Models"));
  assert.ok(all.indexOf("Models") < all.indexOf("Embeddings"));
});

test("targetHtml is only a note, and only when no node can take a click", () => {
  // Several Prompt + LoRAs nodes get the picker instead, which always names one.
  assert.equal(targetHtml("loras", true, 1, escapeHtml), "");
  assert.equal(targetHtml("embeddings", true, 2, escapeHtml), "");
  assert.equal(targetHtml("loras", false, 2, escapeHtml), "");
  assert.equal(COPY.pickPrompt, undefined);
  assert.equal(
    targetHtml("loras", false, 0, escapeHtml),
    "No Prompt + LoRAs node in this workflow"
  );
  assert.equal(
    targetHtml("models", false, 3, escapeHtml),
    "Select a Load Diffusion Model or Load Checkpoint node"
  );
  assert.equal(targetHtml("models", false, 0, escapeHtml), "No model loader in this workflow");
  assert.equal(targetHtml("models", true, 1, escapeHtml), "");
  assert.equal(COPY.noPrompt, "No Prompt + LoRAs node in this workflow");
});

test("destinationHtml names the node a click goes to, as a button that opens the list", () => {
  const targets = [{ label: "Girl" }, { label: 'Style <b>"x"</b>' }];
  const html = destinationHtml(targets, 1, escapeHtml);
  assert.match(html, /<button type="button" class="cu-g-dest" data-g-dest-open/);
  assert.match(html, /aria-haspopup="true" aria-expanded="false"/);
  assert.match(html, /class="cu-g-dest-lead">Adds to</);
  assert.match(html, /class="cu-g-dest-name">Style &lt;b&gt;&quot;x&quot;&lt;\/b&gt;</);
  assert.match(html, /title="Adds to Style &lt;b&gt;/);
  assert.doesNotMatch(html, /Girl/);
});

test("destinationMenuHtml lists every Prompt + LoRAs node, the target checked", () => {
  const html = destinationMenuHtml([{ label: "Girl" }, { label: "<i>Style" }], 1, escapeHtml);
  assert.equal((html.match(/data-g-dest="/g) || []).length, 2);
  assert.match(html, /class="cu-g-vitem" data-g-dest="0">[^]*?Girl</);
  assert.match(html, /data-g-dest="1" aria-current="true">[^]*?&lt;i&gt;Style</);
  assert.equal((html.match(/aria-current/g) || []).length, 1);
});

test("cardHtml dims a card that is not on this drive", () => {
  const html = cardHtml(model({ missing: true }), ui(), escapeHtml);
  assert.ok(html.includes('class="cu-g-card" data-g-key'));
  assert.ok(html.includes(" data-missing"));
  assert.ok(html.includes('class="cu-g-pick"'));
  const onDisk = cardHtml(model(), ui(), escapeHtml);
  assert.ok(!onDisk.includes("data-missing"));
});

test("cardHtml always has the action slot and the state overlay, so heights match", () => {
  for (const missing of [false, true]) {
    const html = cardHtml(model({ missing }), ui(), escapeHtml);
    assert.ok(html.includes('<span class="cu-g-act" data-g-act></span>'));
    assert.ok(
      html.includes('<span class="cu-g-over"><span class="cu-g-state" role="status"></span></span>')
    );
    // Siblings of the face: never inside the button.
    const face = html.slice(html.indexOf("<button"), html.indexOf("</button>"));
    assert.ok(!face.includes("data-g-act"));
    assert.ok(!face.includes("cu-g-over"));
  }
});

const statsOf = (fields) => ({
  downloads: 674,
  likes: 809,
  comments: 719,
  tipped: 266600,
  ...fields,
});

test("cardHtml draws the pill with the type, the base and the other bases", () => {
  const html = cardHtml(
    model({ typeLabel: "Checkpoint", base: "Pony", moreBases: 3, stats: statsOf() }),
    ui(),
    escapeHtml
  );
  assert.match(html, /<span class="cu-g-pill"><span class="cu-g-ptype">Checkpoint \| <\/span>Pony \+3<\/span>/);
  const plain = cardHtml(
    model({ typeLabel: "LoRA", base: "Pony", moreBases: 0 }),
    ui(),
    escapeHtml
  );
  assert.match(plain, /<span class="cu-g-pill"><span class="cu-g-ptype">LoRA \| <\/span>Pony<\/span>/);
  const none = cardHtml(
    model({ typeLabel: "LoRA", base: "Pony", moreBases: null }),
    ui(),
    escapeHtml
  );
  assert.match(none, /<span class="cu-g-pill"><span class="cu-g-ptype">LoRA \| <\/span>Pony<\/span>/);
});

test("cardHtml draws the creator's picture, or a disc with the initial", () => {
  const withImage = cardHtml(
    model({ creatorImage: "https://image.civitai.com/a&b.jpeg" }),
    ui(),
    escapeHtml
  );
  assert.ok(
    withImage.includes('<img class="cu-g-avatar" src="https://image.civitai.com/a&amp;b.jpeg"')
  );
  const without = cardHtml(model({ creator: "maker" }), ui(), escapeHtml);
  assert.ok(without.includes('<span class="cu-g-avatar">M</span>'));
  assert.ok(!without.includes('<img class="cu-g-avatar"'));
  // Only an https picture is drawn.
  const unsafe = cardHtml(model({ creatorImage: "javascript:alert(1)" }), ui(), escapeHtml);
  assert.ok(!unsafe.includes("javascript:"));
  assert.ok(unsafe.includes('<span class="cu-g-avatar">'));
  // No creator: the disc is there and empty.
  assert.ok(
    cardHtml(model({ creator: "" }), ui(), escapeHtml).includes('<span class="cu-g-avatar"></span>')
  );
});

test("cardHtml draws the title, with the local version as a muted suffix", () => {
  const html = cardHtml(model({ title: "Glow", versionSuffix: "v1" }), ui(), escapeHtml);
  assert.ok(
    html.includes('<span class="cu-g-title">Glow<span class="cu-g-ver"> · v1</span></span>')
  );
  const bare = cardHtml(model({ title: "Glow", versionSuffix: "" }), ui(), escapeHtml);
  assert.ok(bare.includes('<span class="cu-g-title">Glow</span>'));
});

test("cardHtml draws downloads, comments, Buzz and likes with counts", () => {
  const html = cardHtml(model({ stats: statsOf() }), ui(), escapeHtml);
  assert.match(html, /pi-download[^>]*><\/i>674</);
  assert.match(html, /pi-comment[^>]*><\/i>719</);
  assert.match(html, /pi-bolt[^>]*><\/i>266\.6k</);
  assert.match(
    html,
    /<span class="cu-g-likes"[^>]*><i class="pi pi-thumbs-up"[^>]*><\/i>809<\/span>/
  );
  assert.ok(html.includes('title="674 downloads"'));
});

test("cardHtml without stats still has every slot, empty", () => {
  const html = cardHtml(model({ stats: null }), ui(), escapeHtml);
  assert.ok(html.includes('<span class="cu-g-stats"></span>'));
  assert.ok(html.includes('<span class="cu-g-likes"></span>'));
  assert.ok(html.includes('class="cu-g-pill"'));
  assert.ok(html.includes('class="cu-g-avatar"'));
  assert.ok(html.includes('class="cu-g-title"'));
  assert.ok(!html.includes("pi-download"));
});

test("cardHtml draws the sorted stat brighter", () => {
  for (const [sort, icon] of [
    ["downloads", "pi-download"],
    ["comments", "pi-comment"],
    ["likes", "pi-thumbs-up"],
  ]) {
    const html = cardHtml(model({ stats: statsOf() }), ui({ sort }), escapeHtml);
    assert.equal(html.split("cu-g-hot").length - 1, 1, sort);
    assert.match(html, new RegExp(`cu-g-hot[^>]*><i class="pi ${icon}`), sort);
  }
  const quiet = cardHtml(model({ stats: statsOf() }), ui({ sort: "name" }), escapeHtml);
  assert.ok(!quiet.includes("cu-g-hot"));
});

test("cardHtml's pill row has a class of its own, not the Gallery head's", () => {
  // The head (type switch and target line) is .cu-g-top; the card's row is placed absolutely.
  const html = cardHtml(model(), ui(), escapeHtml);
  assert.ok(html.includes('<span class="cu-g-pills">'));
  assert.ok(!html.includes("cu-g-top"));
});

test("cardHtml keeps the trigger badge on the creator line, clear of the pill", () => {
  const html = cardHtml(model({ triggers: 2 }), ui(), escapeHtml);
  const top = html.slice(
    html.indexOf('<span class="cu-g-pills">'),
    html.indexOf('<span class="cu-g-info">')
  );
  assert.ok(top.includes("cu-g-pill"));
  assert.ok(!top.includes("cu-g-badge"));
  const by = html.slice(
    html.indexOf('<span class="cu-g-by">'),
    html.indexOf('<span class="cu-g-title">')
  );
  assert.ok(by.includes("cu-g-badge"));
  assert.ok(!cardHtml(model(), ui(), escapeHtml).includes("cu-g-badge"));
  assert.ok(!html.includes("cu-g-metric"));
});

test("cardHtml draws the whole card as the image with the info overlaid", () => {
  const html = cardHtml(model(), ui(), escapeHtml);
  const face = html.slice(html.indexOf('<div class="cu-g-pick"'), html.indexOf("</div>"));
  assert.ok(face.indexOf("cu-g-thumb") < face.indexOf("cu-g-info"));
  // Only the picture is the thumb: what a blur would hit holds no text.
  const thumb = face.slice(
    face.indexOf('<span class="cu-g-thumb">'),
    face.indexOf('<span class="cu-g-pills">')
  );
  assert.ok(!thumb.includes("cu-g-info"));
  assert.ok(!thumb.includes("cu-g-pill"));
});

test("cardHtml escapes the pill, the suffix and the stats", () => {
  const evil = "<b>x</b>";
  const html = cardHtml(
    model({ typeLabel: evil, base: evil, moreBases: 1, versionSuffix: evil, stats: statsOf() }),
    ui({ sort: evil }),
    escapeHtml
  );
  assert.ok(!html.includes("<b>"));
});

test("cardHtml has no role=img mark any more: Add carries the state", () => {
  for (const mark of [null, "on", "parked"]) {
    assert.ok(!cardHtml(model(), ui({ mark }), escapeHtml).includes('role="img"'), mark);
  }
});
