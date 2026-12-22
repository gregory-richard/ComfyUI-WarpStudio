import assert from "node:assert/strict";
import { test } from "node:test";

import { baseCodeEntries, canEditName, cardIdOf, flagInfo, folderMoveText, folderMoves, foundLink, isFound, keepUnticked, listsFlags, modelCards, perFileUnticked, reasonText, sectionOf, tagChoiceText, tagPayload } from "../../web/rename_core.js";
import { namingModelChoices, recoverMarkup } from "../../web/rename_view.js";

const row = (key, folder, oldStem, newStem) => ({
  key,
  folder,
  oldStem,
  newStem,
  status: "change",
});

// Two rows whose new names differ only in case, and one that is the same name exactly.
const mine = row("a", "/models/loras", "old a", "Maker - Title");
const caseTwin = row("b", "/models/Loras", "old b", "maker - title");
const exactTwin = row("c", "/models/loras", "old c", "Maker - Title");

test("a collision on a case-sensitive disk names only the rows with exactly the same name", () => {
  const info = flagInfo("collision", mine, [mine, caseTwin, exactTwin], true);
  assert.equal(info.level, "block");
  assert.equal(info.text, 'Another file in this folder, "old c", would get the same new name.');
});

test("a collision on a case-sensitive disk with only a case twin names no other row", () => {
  const info = flagInfo("collision", mine, [mine, caseTwin], true);
  assert.equal(info.text, "Another file in this folder would get the same name");
});

test("a collision on a disk that ignores case names the rows whose names differ only in case", () => {
  const info = flagInfo("collision", mine, [mine, caseTwin, exactTwin], false);
  assert.equal(
    info.text,
    'Other files in this folder, "old b", "old c", would get the same new name.'
  );
});

test("a collision without the case setting compares names ignoring case", () => {
  const info = flagInfo("collision", mine, [mine, caseTwin]);
  assert.equal(info.text, 'Another file in this folder, "old b", would get the same new name.');
});

const mover = (key, folder, newFolder, extra = {}) => ({
  key,
  folder,
  newFolder,
  oldStem: key,
  newStem: key,
  status: "change",
  ...extra,
});

test("folderMoves groups rows by folder pair and counts them, most files first", () => {
  const moves = folderMoves([
    mover("a", "L\\zit", "L\\z-image-turbo"),
    mover("b", "L\\zit", "L\\z-image-turbo"),
    mover("c", "L\\pony", "L\\pony-v6"),
    mover("d", "L\\zit", "L\\z-image-turbo"),
  ]);
  assert.deepEqual(moves, [
    { from: "L\\zit", to: "L\\z-image-turbo", files: 3, moving: 3 },
    { from: "L\\pony", to: "L\\pony-v6", files: 1, moving: 1 },
  ]);
});

test("folderMoves counts the files Apply moves: the ticked ones", () => {
  const rows = [
    mover("a", "L\\zit", "L\\z-image-turbo"),
    mover("b", "L\\zit", "L\\z-image-turbo"),
    mover("c", "L\\zit", "L\\z-image-turbo", { flags: ["exists"] }),
    mover("d", "L\\pony", "L\\pony-v6"),
  ];
  // Apply's selection: "b" unticked, "c" blocked (selectedKeys leaves both out).
  const moves = folderMoves(rows, new Set(["a", "d"]));
  assert.deepEqual(moves, [
    { from: "L\\zit", to: "L\\z-image-turbo", files: 3, moving: 1 },
    { from: "L\\pony", to: "L\\pony-v6", files: 1, moving: 1 },
  ]);
  assert.equal(folderMoveText(moves[0]), "zit \u2192 z-image-turbo \u00b7 1 of 3 files");
  assert.equal(folderMoveText(moves[1]), "pony \u2192 pony-v6 \u00b7 1 file");
  assert.equal(folderMoveText({ from: "x", to: "y", files: 137, moving: 120 }), "x \u2192 y \u00b7 120 of 137 files");
  assert.equal(folderMoveText({ from: "x", to: "y", files: 2, moving: 0 }), "x \u2192 y \u00b7 0 of 2 files");
});

test("folderMoveText names only the folders that differ, at least one of each path", () => {
  const text = (from, to) => folderMoveText({ from, to, files: 1, moving: 1 });
  assert.equal(text("E:\\models\\loras\\zit\\style", "E:\\models\\loras\\z-image\\style"), "zit\\style \u2192 z-image\\style \u00b7 1 file");
  assert.equal(text("/models/loras", "/models/loras/pony"), "loras \u2192 loras/pony \u00b7 1 file");
  assert.equal(text("D:\\loras\\zit", "E:\\loras\\zit"), "D:\\loras\\zit \u2192 E:\\loras\\zit \u00b7 1 file");
});

test("a base without a tag has an empty code, not the word null", () => {
  const entries = baseCodeEntries({ "Brand New 1": null, Pony: "pony" }, []);
  assert.deepEqual(entries.map((entry) => entry.code), ["", "pony"]);
});

test("folderMoves breaks a tie by keeping the first-seen pair first", () => {
  const moves = folderMoves([mover("a", "x", "y"), mover("b", "p", "q")]);
  assert.deepEqual(
    moves.map((m) => m.from),
    ["x", "p"],
  );
});

test("folderMoves ignores rows without a newFolder or not marked change", () => {
  const moves = folderMoves([
    mover("a", "x", ""),
    mover("b", "x", undefined),
    mover("c", "x", "y", { status: "unchanged" }),
    mover("d", "x", "y", { status: "duplicate" }),
  ]);
  assert.deepEqual(moves, []);
});

test("canEditName is false for a row that only moves with its folder", () => {
  assert.equal(canEditName({ status: "change" }), true);
  assert.equal(canEditName({ status: "change", beforeMove: { newStem: "a" } }), false);
});

test("reasonText names a file listed only because its folder moves", () => {
  assert.equal(reasonText({ status: "kept", reason: "no-civitai-info" }), "No Civitai info");
});

test("a found file whose applied name stays is unchanged and still labelled Found", () => {
  const found = { key: "f", oldStem: "a - b (krea-2)", newStem: "a - b (krea-2)", status: "unchanged" };
  const judged = { ...found, flags: [], foundUrl: "https://huggingface.co/a/b" };
  assert.equal(sectionOf(judged), "unchanged");
  assert.equal(isFound(judged), true);
  const fresh = { ...found, status: "change", newStem: "a - b - v1 (krea-2)", flags: ["found:huggingface"], foundUrl: "" };
  assert.equal(sectionOf(fresh), "look");
  assert.equal(isFound(fresh), true);
  assert.equal(isFound({ ...found, flags: [] }), false);
});

test("the tag of a file whose info names no base is only a hint", () => {
  const tagged = { parts: { base: "qwen-2.1" }, status: "change", flags: ["base-from-folder"] };
  assert.deepEqual(flagInfo("base-from-folder", tagged), {
    level: "info",
    text: 'Its info names no base model: the tag "qwen-2.1" is its folder\'s',
  });
  assert.equal(flagInfo("base-from-name", tagged).level, "info");
  assert.equal(flagInfo("base-from-name", tagged).text, 'Its info names no base model: the tag "qwen-2.1" is the one its name ends in');
  assert.deepEqual(flagInfo("base-from-new-folder", tagged), {
    level: "info",
    text: 'Its info names no base model: the tag "qwen-2.1" is the one of the folder it moves to',
  });
});

test("a file whose old code was two types' and whose own info does not say which needs a look", () => {
  const unsure = { status: "kept", reason: "not-on-civitai", oldStem: "me - k (flux2k9b)", newStem: "me - k (flux2k9b)", flags: ["base-unsure:flux2k9b"] };
  assert.equal(sectionOf(unsure), "look");
  assert.equal(sectionOf({ ...unsure, flags: [] }), "kept");
  assert.equal(listsFlags(unsure), true); // its line says why, under the reason it is kept
  assert.equal(listsFlags({ status: "duplicate", flags: [] }), false);
  const info = flagInfo("base-unsure:flux2k9b", unsure);
  assert.equal(info.level, "warn");
  assert.match(info.text, /"flux2k9b"/);
  // Held wherever it is, whatever its folder holds: the hint names no folder as the reason.
  assert.doesNotMatch(info.text, /its folder holds/);
  assert.match(info.text, /Pick its tag, or keep it as it is/);
  assert.equal(info.action, "pick-tag"); // the line offers the code's tags (row.baseTags) and a keep
});

test("your choice for a held file goes for the file alone, and its line says what you chose", () => {
  const held = {
    status: "kept", reason: "no-civitai-info", key: "path:k", fileKey: "path:k", modelId: "", oldStem: "me - k (flux2k9b)",
    newStem: "me - k (flux2k9b)", flags: ["base-unsure:flux2k9b"], baseTags: ["flux.2-klein-9b", "flux.2-klein-9b-base"],
  };
  // Never its model's decision: a file without Civitai info has none.
  assert.deepEqual(tagPayload("j", held, "flux.2-klein-9b-base"), { jobId: "j", fileKey: "path:k", tag: "flux.2-klein-9b-base" });
  assert.deepEqual(tagPayload("j", held, ""), { jobId: "j", fileKey: "path:k", tag: "" });
  assert.deepEqual(tagPayload("j", held, null), { jobId: "j", fileKey: "path:k", askAgain: true });
  assert.equal(tagChoiceText(held), ""); // still held: its flag says so
  const picked = { ...held, status: "change", newStem: "me - k (flux.2-klein-9b-base)", flags: [], tagChoice: "flux.2-klein-9b-base" };
  assert.equal(sectionOf(picked), "change");
  assert.match(tagChoiceText(picked), /You picked its tag: flux\.2-klein-9b-base/);
  const kept = { ...held, flags: [], tagChoice: "" };
  assert.equal(sectionOf(kept), "kept");
  assert.match(tagChoiceText(kept), /You keep it as it is/);
  assert.equal(tagChoiceText({ ...held, flags: [], tagChoice: undefined }), "");
});

test("a file without a model is a card of its own, drawn again by that card's id", () => {
  assert.equal(cardIdOf({ modelId: "602", key: "a" }), "m:602");
  assert.equal(cardIdOf({ modelId: "", key: "path:x" }), "r:path:x");
  assert.deepEqual(modelCards([{ modelId: "", key: "path:x", status: "kept", flags: [] }]).map((card) => card.id), ["r:path:x"]);
});

test("a found file listed without its found flag still opens its source from the Found label", () => {
  const url = "https://huggingface.co/quillmoth/krea2/blob/main/mira.safetensors";
  const kept = { status: "unchanged", foundUrl: url, flags: [] };
  assert.equal(sectionOf(kept), "unchanged");
  assert.equal(foundLink(kept), url);
  // With the flag listed, its hint has the link already.
  assert.equal(foundLink({ ...kept, status: "change", flags: ["found:huggingface"] }), "");
  assert.equal(foundLink({ ...kept, foundUrl: "javascript:alert(1)" }), "");
  assert.equal(foundLink({ status: "unchanged", flags: [] }), "");
});

test("the naming model list offers the local AIs, marks weak files and keeps the current choice", () => {
  const texts = (value, names = ["a.safetensors", "b.safetensors"]) =>
    namingModelChoices(names, ["a.safetensors"], value).map((choice) => choice.text);
  assert.deepEqual(texts(""), [
    "None",
    "Local AI server (LM Studio, Ollama, …)",
    "llama.cpp, started by Warp Studio",
    "b.safetensors",
    "a.safetensors (weak for names)",
  ]);
  // A choice of the local AI is never listed a second time as a file; a file that is gone is kept.
  assert.equal(texts("@server", ["@server", "b.safetensors"]).length, 4);
  assert.ok(texts("gone.safetensors").includes("gone.safetensors"));
});

const clashing = (key, modelId, liveTitle, version, extra = {}) => ({
  key,
  modelId,
  liveTitle,
  oldStem: key,
  status: "change",
  modelType: "lora",
  parts: { creator: "z", title: "smooth mix", version, precision: "", base: "pony" },
  ...extra,
});

test("a title clash names only the models that would get the same whole name", () => {
  const first = clashing("a", "1", "Smooth Mix", "v1");
  const rows = [
    first,
    clashing("b", "2", "Smooth Mix!!", "v1"),
    clashing("c", "3", "SmoothMix Checkpoint", "v1", { modelType: "checkpoint" }),
    clashing("d", "4", "Smooth Mix Four", "v4"),
  ];
  const { text } = flagInfo("title-clash", first, rows);
  assert.match(text, /"Smooth Mix!!"/);
  assert.doesNotMatch(text, /Checkpoint|Four/);
});

test("a title clash joins version and precision as the file name does", () => {
  const first = clashing("a", "1", "One", "v1 fp8");
  const other = clashing("b", "2", "Two", "v1");
  other.parts = { ...other.parts, precision: "fp8" };
  assert.match(flagInfo("title-clash", first, [first, other]).text, /"Two"/);
});

test("an unticked file leaves its copy in another folder ticked", () => {
  const rows = [
    { key: "l:/pony/a.safetensors", fileKey: "file:5" },
    { key: "l:/ill/a.safetensors", fileKey: "file:5" },
  ];
  const unticked = keepUnticked(new Set(), [rows[0]], false);
  assert.deepEqual([...unticked], ["l:/pony/a.safetensors"]);
  assert.deepEqual([...keepUnticked(unticked, [rows[0]], true)], []);
});

test("files unticked before the keys were per file stay unticked, and can be ticked again", () => {
  const rows = [
    { key: "l:/pony/a.safetensors", fileKey: "file:5" },
    { key: "l:/ill/a.safetensors", fileKey: "file:5" },
    { key: "l:/ill/b.safetensors", fileKey: "file:6" },
  ];
  const unticked = perFileUnticked(new Set(["file:5", "file:9"]), rows);
  assert.deepEqual([...unticked].sort(), ["file:9", "l:/ill/a.safetensors", "l:/pony/a.safetensors"]);
  keepUnticked(unticked, [rows[0]], true);
  assert.deepEqual([...unticked].sort(), ["file:9", "l:/ill/a.safetensors"]);
});

test("the result of a Finish lists what could not be remembered", () => {
  const esc = (text) => String(text).replace(/</g, "&lt;");
  const html = recoverMarkup({ action: "finish", done: ["a"], skipped: [], warnings: ["The names were not remembered: <disk full>"] }, esc);
  assert.match(html, /Finished 1 entry\./);
  assert.match(html, /Warnings<\/div>.*The names were not remembered: &lt;disk full>/s);
  assert.doesNotMatch(recoverMarkup({ action: "undo", done: [], skipped: [], warnings: [] }, esc), /Warnings/);
});
