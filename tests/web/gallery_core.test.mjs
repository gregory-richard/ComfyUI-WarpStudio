import assert from "node:assert/strict";
import { test } from "node:test";

import {
  CATEGORY_LABELS,
  NO_CATEGORY,
  arrange,
  cardModel,
  categoryOf,
  versionLabel,
  filterEntries,
  formatCount,
  galleryFacets,
  matureNotice,
  matureTest,
  foldedIn,
  toggleFolded,
  galleryOnlyBases,
  stackEntries,
} from "../../web/gallery_core.js";

const a = {
  id: "pony/maker - glow - v1 (pony).safetensors",
  folder: "pony",
  creator: "maker",
  name: "glow",
  version: "v1",
  base_model: "Pony",
  structured: true,
  title: "Glow",
  triggers: ["glow"],
  has_preview: true,
  thumbnail: "/t?a",
};
const b = {
  id: "sdxl/other - Beam - v2 (sdxl).safetensors",
  folder: "sdxl",
  creator: "other",
  name: "beam",
  version: "v2",
  base_model: "sdxl",
  structured: true,
  title: "beam",
  triggers: [],
  has_preview: false,
  thumbnail: "/t?b",
};
const c = {
  id: "pony/zed.safetensors",
  folder: "pony",
  name: "zed",
  base_model: "Pony",
  structured: false,
};
const d = {
  id: "misc/amber.safetensors",
  folder: "misc",
  name: "Amber",
  base_model: null,
  structured: false,
};
const all = [a, b, c, d];

test("filterEntries matches every term", () => {
  assert.deepEqual(filterEntries(all, { query: "maker glow" }), [a]);
  assert.deepEqual(filterEntries(all, { query: "maker nope" }), []);
});

test("filterEntries ignores missing fields", () => {
  assert.deepEqual(filterEntries(all, { query: "undefined" }), []);
  assert.deepEqual(filterEntries(all, { query: "und" }), []);
});

test("filterEntries with an empty selection matches nothing", () => {
  assert.deepEqual(filterEntries(all, { bases: [] }), []);
  assert.deepEqual(filterEntries(all, { types: [] }), []);
});

test("filterEntries with null selections keeps all", () => {
  assert.deepEqual(filterEntries(all, {}), all);
  assert.deepEqual(filterEntries(all, { types: ["lora"], bases: ["Pony"] }), [a, c]);
});

test("galleryFacets lists types and sorted bases", () => {
  assert.deepEqual(galleryFacets(all), {
    modelTypes: ["lora"],
    baseModels: ["misc", "Pony", "sdxl"],
    baseSpellings: { Pony: ["Pony"], sdxl: ["sdxl"], misc: [""] },
    categories: [""],
  });
  assert.deepEqual(galleryFacets([]), { modelTypes: [], baseModels: [], baseSpellings: {}, categories: [] });
});

const stacksOf = (entries) => entries.map((e) => ({ key: "file:" + e.id, members: [e] }));

test("arrange puts fitting bands first, then by size", () => {
  const groups = arrange(stacksOf(all), {
    groupBy: "base",
    sort: "name",
    fitting: new Set(["sdxl"]),
  });
  assert.deepEqual(
    groups.map((g) => [g.base, g.fits]),
    [
      ["sdxl", true],
      ["Pony", false],
      ["misc", false],
    ]
  );
  assert.deepEqual(
    groups[1].stacks.map((s) => s.members[0].id),
    [a.id, c.id]
  );
});

test("arrange with groupBy none gives one band", () => {
  const groups = arrange(stacksOf(all), { groupBy: "none", sort: "name" });
  assert.equal(groups.length, 1);
  assert.equal(groups[0].base, null);
  assert.deepEqual(
    groups[0].stacks.map((s) => s.members[0].id),
    [d.id, b.id, a.id, c.id]
  );
});

test("arrange sorts newest by the date added", () => {
  const dated = [
    { ...a, added: "2026-01-02T00:00:00Z" },
    { ...b, added: "2026-03-01T00:00:00Z" },
    { ...c, added: null },
    { ...d, added: "2026-02-01T00:00:00Z" },
  ];
  const [band] = arrange(stacksOf(dated), { groupBy: "none", sort: "newest" });
  assert.deepEqual(
    band.stacks.map((s) => s.members[0].id),
    [b.id, d.id, a.id, c.id]
  );
});

const v = (id, version_id, published, extra = {}) => ({
  id,
  folder: "pony",
  name: "glow",
  base_model: "Pony",
  structured: true,
  kind: "loras",
  model_id: 7,
  version_id,
  published,
  ...extra,
});
const v1 = v("pony/maker - glow - v1 (pony).safetensors", 11, "2026-01-01T00:00:00Z");
const v2 = v("pony/maker - glow - v2 (pony).safetensors", 12, "2026-02-01T00:00:00Z");
const v3 = v("pony/maker - glow - v3 (pony).safetensors", 13, "2026-03-01T00:00:00Z");

test("cardModel shows the parsed file name over Civitai's title", () => {
  const model = cardModel({ ...a, title: "Glow Of The Night", kind: "loras" });
  assert.equal(model.title, "glow");
  assert.equal(model.creator, "maker");
  assert.equal(model.detail, "v1 · Pony");
  assert.equal(model.kind, "loras");
  assert.equal(cardModel({ id: "x/y.safetensors", title: "Civ", name: "n" }).title, "Civ");
});

test("filterEntries finds an entry by a word only Civitai's title has", () => {
  const e = { ...a, title: "Glow Of The Night" };
  assert.deepEqual(filterEntries([e, b], { query: "night" }), [e]);
});

test("stackEntries stacks versions of one model and base, newest first", () => {
  const stacks = stackEntries([v1, v3, v2]);
  assert.equal(stacks.length, 1);
  assert.equal(stacks[0].key, "stack:loras:7:Pony");
  assert.deepEqual(stacks[0].members, [v3, v2, v1]);
});

test("stackEntries breaks a date tie by version id", () => {
  const x = v("pony/x.safetensors", 20, "2026-01-01T00:00:00Z");
  const y = v("pony/y.safetensors", 21, "2026-01-01T00:00:00Z");
  assert.deepEqual(stackEntries([x, y])[0].members, [y, x]);
});

test("stackEntries splits one model across two bases", () => {
  const sdxl = v("sdxl/maker - glow - v1 (sdxl).safetensors", 14, null, { base_model: "sdxl" });
  const stacks = stackEntries([v1, sdxl]);
  assert.deepEqual(
    stacks.map((s) => s.key),
    ["stack:loras:7:Pony", "stack:loras:7:sdxl"]
  );
});

test("stackEntries leaves an entry without a model id alone", () => {
  const stacks = stackEntries([v1, c]);
  assert.deepEqual(
    stacks.map((s) => [s.key, s.members.length]),
    [
      ["stack:loras:7:Pony", 1],
      [`file:loras:${c.id}`, 1],
    ]
  );
});

test("test_stack_after_a_member_is_removed", () => {
  const all3 = [v1, v2, v3];
  assert.equal(stackEntries(all3.filter((e) => e !== v3))[0].members[0], v2);
  assert.equal(stackEntries(all3.filter((e) => e !== v3))[0].members.length, 2);
  assert.deepEqual(stackEntries([]), []);
});

test("test_folded_bases_ignore_unknown", () => {
  assert.deepEqual([...foldedIn(["Pony", "Gone"], ["Pony", "sdxl"])], ["Pony"]);
  assert.equal(foldedIn(null, ["Pony"]).size, 0);
});

test("cardModel fills gaps", () => {
  assert.deepEqual(cardModel(d), {
    key: d.id,
    card: `loras:${d.id}`,
    title: "Amber",
    creator: "",
    detail: "misc",
    triggers: 0,
    url: null,
    thumbnail: null,
    stem: "amber",
    missing: false,
    kind: "loras",
    typeLabel: "LoRA",
    base: "misc",
    moreBases: null,
    creatorImage: "",
    versionSuffix: "",
    stats: null,
  });
  assert.equal(cardModel(a).detail, "v1 · Pony");
  assert.equal(cardModel(a).thumbnail, "/t?a");
  assert.equal(cardModel(a).triggers, 1);
  assert.equal(cardModel({ id: "x/y.safetensors", name: "<img src=x>" }).title, "<img src=x>");
});

test("matureTest counts every version of a model when one is marked", () => {
  const marked = { id: "m1", model_id: 7, nsfw: true };
  const sibling = { id: "m2", model_id: 7, nsfw: false };
  const other = { id: "o", model_id: 8, nsfw: false };
  const bare = { id: "b", model_id: null, nsfw: false };
  const loose = { id: "l", model_id: null, nsfw: true }; // must not drag every bare file along
  const mature = matureTest([marked, sibling, other, bare, loose]);
  assert.deepEqual([marked, sibling, other, bare, loose].filter(mature), [marked, sibling, loose]);
});

test("matureNotice says how many were left out, and nothing for none", () => {
  assert.equal(matureNotice(0), "");
  assert.match(matureNotice(1), /^1 mature model hidden — /);
  assert.match(matureNotice(12), /^12 mature models hidden — /);
});

test("cardModel marks an entry that is not on this drive", () => {
  assert.equal(cardModel({ ...a, missing: true }).missing, true);
  assert.equal(cardModel(a).missing, false);
});

// The panel's Bases menu also lists the check's raw Civitai spellings, which the
// server folds when it files a LoRA: "ZImageTurbo" is filed under "ZImage".
const z1 = { id: "z/one.safetensors", folder: "z", name: "one", base_model: "ZImage" };
const z2 = { id: "z/two.safetensors", folder: "z", name: "two", base_model: "ZImage" };
const k = { id: "k/kay.safetensors", folder: "k", name: "kay", base_model: "Krea 2" };
const f = { id: "sdxl-turbo/eff.safetensors", folder: "sdxl-turbo", name: "eff", base_model: null };
const folded = [z1, z2, k, f];

test("filterEntries: a selected Turbo or Base spelling shows the LoRAs filed under it", () => {
  assert.deepEqual(filterEntries(folded, { bases: ["ZImageTurbo"] }), [z1, z2]);
  assert.deepEqual(filterEntries(folded, { bases: ["ZImageBase"] }), [z1, z2]);
  assert.deepEqual(filterEntries(folded, { bases: ["Krea 2 Turbo"] }), [k]);
  // Spelling aside, like sameBase.
  assert.deepEqual(filterEntries(folded, { bases: ["zimage"] }), [z1, z2]);
  assert.deepEqual(filterEntries(folded, { bases: ["Krea 2 Turbo", "ZImage"] }), [z1, z2, k]);
});

test("filterEntries: a folder name is still matched as it is", () => {
  // A folder that happens to end in "turbo" is a folder, not a Turbo.
  assert.deepEqual(filterEntries(folded, { bases: ["sdxl-turbo"] }), [f]);
  assert.deepEqual(filterEntries(folded, { bases: ["Turbo"] }), []);
  assert.deepEqual(filterEntries(folded, { bases: ["Flux.1 D"] }), []);
});

test("galleryOnlyBases drops a gallery base another view already names", () => {
  assert.deepEqual(
    galleryOnlyBases(["misc", "Pony", "ZImage", "Krea 2"], ["ZImageTurbo", "Pony", "Krea 2 Turbo"]),
    ["misc"]
  );
  // Neighbouring names are different models and stay.
  assert.deepEqual(galleryOnlyBases(["Flux.2 Klein 9B"], ["Flux.2 Klein 4B"]), ["Flux.2 Klein 9B"]);
  assert.deepEqual(galleryOnlyBases(["ZImage"], []), ["ZImage"]);
  assert.deepEqual(galleryOnlyBases(["ZImage"], [null, "", "Turbo"]), ["ZImage"]);
});

test("foldedIn treats anything but an array as nothing folded", () => {
  assert.equal(foldedIn("Pony", ["Pony"]).size, 0);
  assert.equal(foldedIn({ Pony: true }, ["Pony"]).size, 0);
  assert.equal(foldedIn(7, ["Pony"]).size, 0);
});

test("stackEntries keeps one model id under two kinds as two stacks", () => {
  const model = { ...v1, kind: "checkpoints" };
  const stacks = stackEntries([v1, model]);
  assert.deepEqual(
    stacks.map((s) => s.key),
    ["stack:loras:7:Pony", "stack:checkpoints:7:Pony"]
  );
});

test("one file name in two folders is two stacks and two cards", () => {
  const one = { ...c, model_id: null, kind: "checkpoints" };
  const two = { ...one, kind: "diffusion_models" };
  const stacks = stackEntries([one, two]);
  assert.equal(stacks.length, 2);
  assert.deepEqual(
    stacks.map((s) => s.members),
    [[one], [two]]
  );
  assert.notEqual(cardModel(one).card, cardModel(two).card);
  // Actions still name the file as ComfyUI does.
  assert.equal(cardModel(one).key, cardModel(two).key);
});

test("stackEntries puts a member with no publish date after dated ones", () => {
  const undated = v("pony/undated.safetensors", 99, null);
  const [stack] = stackEntries([undated, v1, v2]);
  assert.deepEqual(stack.members, [v2, v1, undated]);
  assert.equal(stackEntries([undated, v("pony/also.safetensors", 100, null)])[0].members.length, 2);
});

test("arrange orders a stack by its newest member's title", () => {
  const old = v("pony/old.safetensors", 1, "2026-01-01T00:00:00Z", { name: "zzz" });
  const fresh = v("pony/fresh.safetensors", 2, "2026-02-01T00:00:00Z", { name: "aaa" });
  const mid = { ...b, base_model: "Pony", model_id: null, name: "mmm" };
  const stacks = [...stackEntries([old, fresh]), ...stackEntries([mid])];
  const [band] = arrange(stacks, { groupBy: "none", sort: "name" });
  // The stack shows "aaa", so it sorts before "mmm" although its older member is "zzz".
  assert.deepEqual(
    band.stacks.map((s) => s.members[0].name),
    ["aaa", "mmm"]
  );
});

test("removing every member of a list leaves no stack", () => {
  const list = [v1, v2];
  assert.deepEqual(stackEntries(list.filter((e) => !list.includes(e))), []);
});

test("toggleFolded keeps a folded base that is not listed right now", () => {
  // Folding another band leaves the unlisted "Gone" in storage.
  assert.deepEqual(toggleFolded(["Gone"], "Pony"), ["Gone", "Pony"]);
  // Unfolding one removes only that one.
  assert.deepEqual(toggleFolded(["Gone", "Pony"], "Pony"), ["Gone"]);
  assert.deepEqual(toggleFolded(null, "Pony"), ["Pony"]);
  assert.deepEqual(toggleFolded("Pony", "sdxl"), ["sdxl"]);
});

const withIds = [
  { ...a, model_id: 1 },
  { ...b, model_id: 2 },
  { ...c }, // no model: never has numbers
  { ...d, model_id: 3 },
];
const stats = new Map([
  ["1", { downloads: 100, likes: 9, comments: 2 }],
  ["2", { downloads: 500, likes: 3, comments: 0 }],
  ["3", { downloads: 100, likes: 3, comments: 0 }],
]);
const idsOf = (sort, extra = {}) =>
  arrange(stacksOf(withIds), { groupBy: "none", sort, stats, ...extra })[0].stacks.map(
    (s) => s.members[0].id
  );

test("arrange sorts by downloads, highest first, ties by name, unknown last", () => {
  assert.deepEqual(idsOf("downloads"), [b.id, d.id, a.id, c.id]);
});

test("arrange sorts by likes and by comments the same way", () => {
  assert.deepEqual(idsOf("likes"), [a.id, d.id, b.id, c.id]);
  // A zero is a number: it ranks above a stack with none.
  assert.deepEqual(idsOf("comments"), [a.id, d.id, b.id, c.id]);
});

test("a stat sort with no numbers falls back to name order", () => {
  assert.deepEqual(idsOf("downloads", { stats: new Map() }), [d.id, b.id, a.id, c.id]);
  assert.deepEqual(idsOf("likes", { stats: undefined }), [d.id, b.id, a.id, c.id]);
});

test("a stat sort applies inside each band", () => {
  const groups = arrange(stacksOf(withIds), { groupBy: "base", sort: "downloads", stats });
  const pony = groups.find((g) => g.base === "Pony");
  assert.deepEqual(
    pony.stacks.map((s) => s.members[0].id),
    [a.id, c.id]
  );
});

test("formatCount", () => {
  const cases = [
    [0, "0"],
    [950, "950"],
    [999, "999"],
    [1000, "1k"],
    [11570, "11.6k"],
    [1234567, "1.2M"],
    [999950, "1M"],
    [-1, ""],
    [NaN, ""],
    [Infinity, ""],
  ];
  for (const [input, expected] of cases) assert.equal(formatCount(input), expected, String(input));
});

// ---- categories ----------------------------------------------------------

const catStats = new Map([
  ["1", { downloads: 1, category: "style", bases: ["Pony", "SDXL 1.0", "ZImageTurbo"] }],
  ["2", { downloads: 2, category: "character", bases: [] }],
  ["3", { downloads: 3, category: "" }],
  ["4", { downloads: 4, category: "not a category" }],
]);
const catStack = (model_id) => ({
  key: `s${model_id}`,
  members: [{ id: `x${model_id}`, model_id }],
});

test("CATEGORY_LABELS names every category", () => {
  assert.equal(CATEGORY_LABELS.character, "Character");
  assert.equal(CATEGORY_LABELS["base model"], "Base model");
  assert.equal(CATEGORY_LABELS.vehicle, "Vehicles");
  assert.equal(CATEGORY_LABELS.animal, "Animals");
  assert.equal(Object.keys(CATEGORY_LABELS).length, 15);
});

test("categoryOf reads the stack's model, and says nothing without one", () => {
  assert.equal(categoryOf(catStack("1"), catStats), "style");
  assert.equal(categoryOf(catStack(2), catStats), "character");
  assert.equal(categoryOf(catStack("3"), catStats), "");
  assert.equal(categoryOf(catStack("4"), catStats), "");
  assert.equal(categoryOf(catStack("9"), catStats), "");
  assert.equal(categoryOf(catStack(undefined), catStats), "");
  assert.equal(categoryOf(catStack("1"), undefined), "");
  assert.equal(categoryOf(catStack("1"), new Map()), "");
});

test("categoryOf never files a LoRA as a base model; a checkpoint keeps it", () => {
  const stats = new Map([
    ["1", { category: "base model" }],
    ["2", { category: "base model" }],
  ]);
  const of = (entry) => categoryOf({ key: "s", members: [entry] }, stats);
  assert.equal(of({ id: "a.safetensors", model_id: 1, kind: "loras" }), "");
  assert.equal(of({ id: "a.safetensors", model_id: 1 }), "");
  assert.equal(of({ id: "c.safetensors", model_id: 2, kind: "checkpoints" }), "base model");
});

test("versionLabel: the version, else the card's own title", () => {
  const glow = { id: "x/moss - glow - v1 (ill).safetensors", structured: true, name: "glow" };
  assert.equal(versionLabel({ ...glow, version: "v1", title: "Glow" }), "v1");
  // Two files of one model without a version part: their own names tell them apart,
  // where Civitai's title is the same for both.
  const turbo = {
    id: "moss/tsolful - image turbo - 8 step dmd2 v2 (moss).safetensors",
    structured: true,
    name: "image turbo - 8 step dmd2 v2",
    version: "",
    title: "Moss Image Turbo LoRas",
  };
  assert.equal(versionLabel(turbo), "image turbo - 8 step dmd2 v2");
  assert.equal(versionLabel({ id: "x/odd.safetensors", name: "odd", title: "Odd one" }), "Odd one");
  assert.equal(versionLabel({ id: "x/bare.safetensors" }), "bare");
});

test("arrange by category: bands in alphabetical order, No category last", () => {
  const stacks = ["1", "2", "3", "9"].map(catStack);
  const bands = arrange(stacks, { groupBy: "category", stats: catStats });
  assert.deepEqual(
    bands.map((band) => band.base),
    ["Character", "Style", NO_CATEGORY]
  );
  assert.equal(NO_CATEGORY, "No category");
  assert.equal(bands[2].stacks.length, 2);
  assert.ok(bands.every((band) => band.fits === false));
});

test("arrange by category with no numbers is one No category band", () => {
  const bands = arrange([catStack("1")], { groupBy: "category" });
  assert.deepEqual(
    bands.map((band) => band.base),
    [NO_CATEGORY]
  );
});

test("filterEntries by category: null is all, and an empty string is No category", () => {
  const entries = ["1", "2", "3", "9"].map((id) => ({
    id: `x${id}`,
    model_id: id,
    base_model: "A",
  }));
  const ids = (categories) =>
    filterEntries(entries, { categories, stats: catStats }).map((entry) => entry.model_id);
  assert.deepEqual(ids(null), ["1", "2", "3", "9"]);
  assert.deepEqual(ids(["style"]), ["1"]);
  assert.deepEqual(ids(["", "character"]), ["2", "3", "9"]);
  assert.deepEqual(ids([]), []);
});

test("galleryFacets lists the categories present, by label, and No category when needed", () => {
  const entries = ["1", "2", "3"].map((id) => ({ id: `x${id}`, model_id: id, base_model: "A" }));
  assert.deepEqual(galleryFacets(entries, catStats).categories, ["character", "style", ""]);
  assert.deepEqual(galleryFacets(entries.slice(0, 2), catStats).categories, ["character", "style"]);
  assert.deepEqual(galleryFacets(entries.slice(0, 1)).categories, [""]);
  assert.deepEqual(galleryFacets([]).categories, []);
});

test("cardModel carries the card's pill, creator picture and numbers", () => {
  const entry = { ...a, kind: "loras", model_id: "1" };
  const card = cardModel(entry, {
    downloads: 674,
    likes: 809,
    comments: 719,
    tipped: 266,
    creatorImage: "https://image.civitai.com/x.jpeg",
    bases: ["Pony", "SDXL 1.0", "ZImageTurbo", "Pony", "PONY"],
  });
  assert.equal(card.typeLabel, "LoRA");
  assert.equal(card.base, "Pony");
  // The card's own base is not counted; the others are, spelled as we file them.
  assert.equal(card.moreBases, 2);
  assert.equal(card.creatorImage, "https://image.civitai.com/x.jpeg");
  assert.deepEqual(card.stats, { downloads: 674, likes: 809, comments: 719, tipped: 266 });
  assert.equal(card.versionSuffix, "v1");
});

test("cardModel without numbers has no stats and no +N", () => {
  const card = cardModel(a);
  assert.equal(card.stats, null);
  assert.equal(card.moreBases, null);
  assert.equal(card.creatorImage, "");
  assert.equal(card.base, "Pony");
  assert.equal(cardModel({ ...c, kind: "checkpoints" }).typeLabel, "Checkpoint");
  assert.equal(cardModel({ ...c, kind: "diffusion_models" }).typeLabel, "Diffusion model");
  assert.equal(cardModel({ ...c, kind: "embeddings" }).typeLabel, "Embedding");
  assert.equal(cardModel(c).versionSuffix, "");
});

test("cardModel: a model whose only base is its own has no more bases", () => {
  const card = cardModel(a, { downloads: 1, bases: ["Pony"] });
  assert.equal(card.moreBases, 0);
});

test("filterEntries: a type's label groups its spellings, and the check's spelling finds it", () => {
  const zit = {
    id: "a.safetensors",
    folder: "",
    name: "a",
    base_model: "ZImageTurbo",
    base_label: "Z-Image Turbo",
  };
  assert.equal(galleryFacets([zit]).baseModels[0], "Z-Image Turbo");
  assert.deepEqual(filterEntries([zit], { bases: ["Z-Image Turbo"] }), [zit]);
  assert.deepEqual(filterEntries([zit], { bases: ["ZImageTurbo"] }), [zit]);
});

// The check and the dry run list Civitai's spelling; the gallery groups by the type's label.
const fluxD = { id: "f.safetensors", folder: "", name: "f", base_model: "Flux.1 D", base_label: "Flux.1" };
const sdxl10 = { id: "s.safetensors", folder: "", name: "s", base_model: "SDXL 1.0", base_label: "SDXL" };
const sdxlFast = { id: "l.safetensors", folder: "", name: "l", base_model: "SDXL Lightning", base_label: "SDXL" };
const wanT2v = { id: "w.safetensors", folder: "", name: "w", base_model: "Wan Video 14B t2v", base_label: "Wan 2.1 T2V 14B" };
const zTurbo = { id: "zt.safetensors", folder: "", name: "zt", base_model: "ZImageTurbo", base_label: "Z-Image Turbo" };
const zBase = { id: "zb.safetensors", folder: "", name: "zb", base_model: "ZImageBase", base_label: "Z-Image Base" };
const typed = [fluxD, sdxl10, sdxlFast, wanT2v, zTurbo, zBase];

test("filterEntries: Civitai's spelling finds the LoRAs its type's label groups", () => {
  assert.deepEqual(filterEntries(typed, { bases: ["Flux.1 D"] }), [fluxD]);
  assert.deepEqual(filterEntries(typed, { bases: ["SDXL 1.0"] }), [sdxl10]);
  assert.deepEqual(filterEntries(typed, { bases: ["Wan Video 14B t2v"] }), [wanT2v]);
  // The label still finds them all.
  assert.deepEqual(filterEntries(typed, { bases: ["SDXL"] }), [sdxl10, sdxlFast]);
  // Turbo and Base are two types: one spelling does not bring in the other.
  assert.deepEqual(filterEntries(typed, { bases: ["ZImageTurbo"] }), [zTurbo]);
});

test("filterEntries: a selection saved before the gallery grouped by type still finds its LoRAs", () => {
  // The gallery used to list "ZImage" for both, and Civitai's own spellings for the rest.
  assert.deepEqual(filterEntries(typed, { bases: ["ZImage"] }), [zTurbo, zBase]);
  assert.deepEqual(filterEntries(typed, { bases: ["Flux.1 D", "SDXL 1.0"] }), [fluxD, sdxl10]);
});

test("galleryFacets tells each label's Civitai spellings", () => {
  const facets = galleryFacets([...typed, { id: "x.safetensors", folder: "misc", name: "x", base_model: null }]);
  assert.deepEqual(facets.baseSpellings, {
    "Flux.1": ["Flux.1 D"],
    SDXL: ["SDXL 1.0", "SDXL Lightning"],
    "Wan 2.1 T2V 14B": ["Wan Video 14B t2v"],
    "Z-Image Turbo": ["ZImageTurbo"],
    "Z-Image Base": ["ZImageBase"],
    misc: [""],
  });
});

test("galleryOnlyBases drops a label whose every spelling another view lists", () => {
  const { baseModels, baseSpellings } = galleryFacets(typed);
  const listed = ["Flux.1 D", "SDXL 1.0", "Wan Video 14B t2v", "ZImageTurbo"];
  // SDXL stays: no other view lists SDXL Lightning, so ticking one of theirs would miss it.
  assert.deepEqual(galleryOnlyBases(baseModels, listed, baseSpellings), ["SDXL", "Z-Image Base"]);
  // A label without a base model of its own (a folder name) never goes this way.
  assert.deepEqual(galleryOnlyBases(["misc"], ["misc x"], { misc: [""] }), ["misc"]);
});
