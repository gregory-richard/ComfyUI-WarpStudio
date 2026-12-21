import assert from "node:assert/strict";
import test from "node:test";

import {
  NEW_MODEL_COPY,
  choiceFor,
  downloadPayload,
  hintsHtml,
  nameHints,
  nameProblem,
  newModelBodyHtml,
  newModelDialogHtml,
  requestsHtml,
  situation,
  wholeName,
  withDraft,
  withFile,
  withName,
  withTyped,
} from "../../web/new_model.js";

const escapeHtml = (text) =>
  String(text)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");

const KREA = { path: "C:\\m\\loras\\krea-2", label: "loras\\krea-2", modelType: "lora" };
const PONY = { path: "C:\\m\\loras\\pony", label: "loras\\pony", modelType: "lora" };

const file = (extra = {}) => ({
  id: "5020",
  name: "swl_v2.safetensors",
  short: "swl",
  fp: "fp16",
  sizeKB: 223232,
  primary: true,
  checked: true,
  reason: "",
  guess: false,
  precision: "",
  place: { ...KREA, new: false },
  owned: null,
  ...extra,
});

const version = (extra = {}) => ({
  versionId: "502",
  name: "v2.0",
  baseModel: "Krea 2",
  tag: "krea-2",
  newTag: false,
  url: "https://civitai.red/models/500?modelVersionId=502",
  previewUrl: "https://image.civitai.com/x/original=true/1.jpeg",
  previewType: "image",
  paid: "",
  paidUntil: "",
  files: [file()],
  fileId: "5020",
  ...extra,
});

const model = (extra = {}) => ({
  modelId: "500",
  name: "Soft Window Light",
  creator: "DemoMaker",
  type: "LORA",
  nsfw: false,
  url: "https://civitai.red/models/500",
  refused: "",
  versionId: "502",
  versions: [version()],
  folders: [KREA, PONY],
  owned: [],
  own: null,
  ...extra,
});

const NAME = {
  creator: "demomaker",
  title: "soft window light",
  version: "v2",
  tag: "krea-2",
  baseModel: "Krea 2",
  uploader: "DemoMaker",
  flags: [],
  note: "",
  source: "ai",
};

const named = (found = model(), name = NAME) => withName(found, choiceFor(found, "502"), name);

test("a suggested name fills the fields and gives the whole file name", () => {
  const found = model();
  const choice = named(found);
  assert.equal(
    wholeName(found, choice),
    "demomaker - soft window light - v2 (krea-2).safetensors"
  );
  assert.equal(nameProblem(choice), "");
  assert.deepEqual(downloadPayload(found, choice), {
    source: "new",
    modelId: "500",
    versionId: "502",
    fileId: "5020",
    modelType: "lora",
    folder: KREA.path,
    tag: "krea-2",
    precision: "",
    label: "Soft Window Light · v2.0",
    baseModel: "Krea 2",
    newName: { creator: "demomaker", title: "soft window light", version: "v2" },
  });
});

test("a name that arrives late leaves what was typed alone", () => {
  const found = model();
  const choice = withName(found, withTyped(choiceFor(found, "502"), "title", "Window Glow"), NAME);
  assert.equal(choice.title, "Window Glow");
  assert.equal(choice.creator, "demomaker");
  assert.equal(wholeName(found, choice), "demomaker - window glow - v2 (krea-2).safetensors");
});

const DRAFT = { ...NAME, title: "soft window light lora", source: "plain" };

test("a first name fills the fields while the naming model works, and is not sent as a choice", () => {
  const found = model();
  const choice = withDraft(found, choiceFor(found, "502"), DRAFT);
  assert.equal(choice.title, "soft window light lora");
  assert.equal(
    wholeName(found, choice),
    "demomaker - soft window light lora - v2 (krea-2).safetensors"
  );
  assert.equal(nameProblem(choice), "");
  // Nothing was changed: the naming model still gets to name the file on the way.
  assert.equal("newName" in downloadPayload(found, choice), false);
  const after = withName(found, choice, NAME);
  assert.equal(after.title, "soft window light");
  assert.equal(downloadPayload(found, after).newName.title, "soft window light");
});

test("a first name with a part changed is downloaded as shown", () => {
  const found = model();
  const choice = withTyped(withDraft(found, choiceFor(found, "502"), DRAFT), "title", "Window Glow");
  assert.equal(nameProblem(choice), "");
  assert.deepEqual(downloadPayload(found, choice).newName, {
    creator: "demomaker",
    title: "Window Glow",
    version: "v2",
  });
  assert.equal(withName(found, choice, NAME).title, "Window Glow");
  // With the fields filled in, an emptied one is a mistake and not a name still to come.
  const emptied = hintsHtml(found, withTyped(choice, "title", ""), {}, escapeHtml);
  assert.match(emptied, /Type a title/);
});

test("an empty field can't be typed into while its name is on the way", () => {
  const found = model();
  const fields = (choice) =>
    [...newModelBodyHtml(found, choice, {}, escapeHtml).matchAll(/<input[^>]*data-nm="(\w+)"[^>]*>/g)]
      .filter(([tag]) => /readonly/.test(tag))
      .map(([, name]) => name);
  const empty = choiceFor(found, "502");
  assert.deepEqual(fields(empty), ["creator", "title", "version"]);
  assert.deepEqual(fields(withTyped(empty, "title", "glow")), ["creator", "version"]);
  assert.deepEqual(fields(withDraft(found, empty, DRAFT)), []);
  assert.deepEqual(fields(named(found)), []);
});

test("a list with one entry is greyed out, one with a choice is not", () => {
  const greyed = (found) =>
    [...newModelBodyHtml(found, named(found), {}, escapeHtml).matchAll(/<select data-nm="([\w-]+)"( disabled)?/g)]
      .filter(([, , off]) => off)
      .map(([, name]) => name);
  assert.deepEqual(greyed(model()), ["version-pick", "file-pick"]);
  assert.deepEqual(greyed(model({ folders: [KREA] })), ["version-pick", "file-pick", "folder"]);
  const two = version({ files: [file(), file({ id: "2" })] });
  assert.deepEqual(greyed(model({ versions: [two, version({ versionId: "501" })] })), []);
});

test("the box says when the naming model waits for a running workflow", () => {
  const found = model();
  const draft = withDraft(found, choiceFor(found, "502"), DRAFT);
  const said = (choice, waits) => hintsHtml(found, choice, { waits }, escapeHtml);
  assert.match(said(draft, true), /workflow is done.*You can download now/);
  assert.doesNotMatch(said(draft, false), /workflow/);
  assert.match(said(draft, false), /You can download now/);
  // A changed name is downloaded as shown, so it doesn't promise the naming model's.
  assert.doesNotMatch(said(withTyped(draft, "title", "x"), true), /on the way/);
  assert.doesNotMatch(said(named(found), true), /workflow/);
});

test("another version starts over with its own file, folder and tag", () => {
  const older = version({ versionId: "501", tag: "pony", fileId: "1", files: [file({ id: "1", place: PONY })] });
  const choice = choiceFor(model({ versions: [version(), older] }), "501");
  assert.deepEqual([choice.fileId, choice.folder, choice.tag, choice.title], ["1", PONY.path, "pony", ""]);
});

test("another file of the version keeps what was typed", () => {
  const files = [file(), file({ id: "2", precision: "fp8" }), file({ id: "3", place: { ...PONY, modelType: "unet" } })];
  const found = model({ versions: [version({ files })] });
  const typed = withTyped(withTyped(named(found), "title", "window glow"), "folder", PONY.path);
  const other = withFile(found, typed, "2");
  assert.deepEqual([other.fileId, other.title, other.folder, other.creator], ["2", "window glow", PONY.path, ""]);
  // A folder for another kind of file is not kept.
  assert.equal(withFile(found, withTyped(typed, "folder", KREA.path), "3").folder, PONY.path);
});

test("Download before the name is there lets the server name it", () => {
  const found = model({ own: { creator: "me", title: "glow" } });
  const choice = choiceFor(found, "502");
  assert.equal(nameProblem(choice), "");
  const payload = downloadPayload(found, choice);
  assert.equal("newName" in payload, false);
  assert.deepEqual(payload.own, { creator: "me", title: "glow" });
  // Half a name typed meanwhile is not sent as if it were whole.
  assert.equal(nameProblem(withTyped(choice, "title", "glow")), "Type a creator.");
  // A tag that can't be one is told at once: the folder is named after it.
  assert.equal(nameProblem(withTyped(choice, "tag", "")), "Type a tag.");
  assert.match(nameProblem(withTyped(choice, "tag", "a/b")), /does not allow/);
  assert.equal(nameProblem(withTyped(choice, "tag", "demo9")), "");
});

test("a name that can't be a file's is told before it is sent", () => {
  const choice = named();
  assert.match(nameProblem(withTyped(choice, "title", " ")), /Type a title/);
  assert.match(nameProblem(withTyped(choice, "title", "a/b")), /does not allow/);
  assert.match(nameProblem(withTyped(choice, "version", "v2 - final")), /too many/);
  assert.match(nameProblem(withTyped(choice, "creator", "demo -")), /too many/);
  assert.equal(nameProblem(withTyped(choice, "version", "")), "");
  assert.equal(nameProblem(withTyped(choice, "title", "half-light")), "");
});

test("a checkpoint's precision stands behind its version, once", () => {
  const found = model({ versions: [version({ files: [file({ precision: "int8" })] })] });
  const choice = named(found);
  assert.match(wholeName(found, choice), / - v2 int8 \(krea-2\)\.safetensors$/);
  assert.match(
    wholeName(found, withTyped(choice, "version", "V2 int8")),
    / - v2 int8 \(krea-2\)\.safetensors$/
  );
});

test("a new base's folder follows its tag as it is typed, a picked folder does not", () => {
  const made = { path: "C:\\m\\loras\\demo-base-9", label: "loras\\demo-base-9", modelType: "lora", new: true };
  const found = model({
    versions: [version({ baseModel: "Demo Base 9", tag: "demo-base-9", newTag: true, files: [file({ place: made })] })],
  });
  const choice = named(found, { ...NAME, tag: "demo-base-9" });
  const retagged = withTyped(choice, "tag", "Demo9");
  assert.equal(retagged.folder, "C:\\m\\loras\\demo9");
  assert.equal(downloadPayload(found, retagged).modelType, "lora");
  assert.match(newModelBodyHtml(found, retagged, {}, escapeHtml), /loras\\demo9 \(new folder\)/);
  assert.equal(withTyped(withTyped(choice, "folder", PONY.path), "tag", "demo9").folder, PONY.path);
  // Typed key by key, with a slash or nothing in between, it stays below the same folder.
  let typing = choice;
  for (const text of ["demo", "demo/", "demo/9", "", "demo9"]) typing = withTyped(typing, "tag", text);
  assert.equal(typing.folder, "C:\\m\\loras\\demo9");
});

test("the base a tag stands for goes along: the listing's, or the one the version's name says", () => {
  const found = model({ versions: [version({ baseModel: "Demo Base 9", tag: "demo-base-9", newTag: true })] });
  const other = named(found, { ...NAME, baseModel: "Krea 2" });
  assert.equal(downloadPayload(found, other).baseModel, "Krea 2");
  assert.equal(downloadPayload(found, withTyped(other, "tag", "demo9")).baseModel, "Demo Base 9");
});

test("a version that names another base than Civitai lists goes to that base's folder", () => {
  const choice = named(model(), { ...NAME, tag: "pony" });
  assert.equal(choice.folder, PONY.path);
});

test("what can't be had is said and leaves nothing to fill in", () => {
  const at = (found) => situation(found, choiceFor(found, "502"));
  assert.equal(at(model()).kind, "ready");
  const own = { name: "my glow.safetensors", label: "loras\\krea-2", path: "x", infoOnly: false };
  assert.deepEqual(
    at(model({ versions: [version({ files: [file({ owned: own })] })] })).text,
    NEW_MODEL_COPY.owned(own)
  );
  const paid = version({ paid: "permanent" });
  assert.equal(at(model({ versions: [paid] })).kind, "blocked");
  assert.match(at(model({ versions: [paid, version({ versionId: "501" })] })).text, /Another version is free/);
  // A file the user has is named even when the version has since gone paid.
  assert.equal(at(model({ versions: [version({ paid: "permanent", files: [file({ owned: own })] })] })).kind, "owned");
  const flagged = file({ checked: false, reason: "Civitai's scan flagged this file." });
  assert.equal(at(model({ versions: [version({ files: [flagged] })] })).text, flagged.reason);
  assert.equal(at(model({ versions: [version({ files: [], fileId: "" })] })).text, NEW_MODEL_COPY.noFile);
  assert.equal(at(model({ versions: [] })).text, NEW_MODEL_COPY.noVersion);
  const html = newModelBodyHtml(model({ versions: [paid] }), choiceFor(model({ versions: [paid] }), "502"), {}, escapeHtml);
  assert.doesNotMatch(html, /data-nm="title"/);
});

test("an info file whose model is gone gets it back under its own name", () => {
  const own = { name: "glow.civitai.info", label: "loras", path: "C:\\m\\loras\\glow.civitai.info", infoOnly: true, modelType: "dora" };
  const found = model({ versions: [version({ files: [file({ owned: own })] })] });
  const choice = choiceFor(found, "502");
  assert.equal(situation(found, choice).kind, "restore");
  const payload = downloadPayload(found, choice);
  assert.equal(payload.infoPath, own.path);
  assert.equal(payload.modelType, "dora"); // the kind of folder the info file is in
  assert.equal("newName" in payload, false);
});

test("a type that keeps its file name has one field for it", () => {
  const found = model({ type: "VAE" });
  const choice = named(found, { tag: "krea-2", fileName: "demo_vae", source: "civitai", flags: [], note: "" });
  assert.equal(wholeName(found, choice), "demo_vae.safetensors");
  assert.deepEqual(downloadPayload(found, choice).newName, { fileName: "demo_vae" });
  const html = newModelBodyHtml(found, choice, {}, escapeHtml);
  assert.match(html, /data-nm="fileName"/);
  assert.doesNotMatch(html, /data-nm="creator"/);
  assert.match(nameProblem(withTyped(choice, "fileName", "")), /Type a file name/);
});

test("the naming model's doubts are said until the name is changed", () => {
  const found = model();
  const choice = named(found, { ...NAME, flags: ["invented:golden", "type-word:lora"] });
  assert.equal(nameHints(found, choice).length, 2);
  assert.match(nameHints(found, choice)[0], /golden/);
  assert.doesNotMatch(nameHints(found, choice).join(" "), /ticked/);
  const slipped = named(found, { ...NAME, flags: ["other-version:dusk"] });
  assert.deepEqual(nameHints(found, slipped), ['"dusk" belongs to another version of this model. Please check it.']);
  assert.deepEqual(nameHints(found, withTyped(choice, "title", "x")), []);
  assert.match(hintsHtml(found, choiceFor(found, "502"), {}, escapeHtml), /You can download now/);
  const half = hintsHtml(found, withTyped(choiceFor(found, "502"), "title", "x"), {}, escapeHtml);
  assert.match(half, /rest of the name/);
  assert.doesNotMatch(half, /Type a creator/);
  const tagless = hintsHtml(found, withTyped(choiceFor(found, "502"), "tag", ""), {}, escapeHtml);
  assert.match(tagless, /Type a tag/);
  assert.match(hintsHtml(found, named(found), { hasKey: false }, escapeHtml), /API key/);
});

test("the body shows the model and escapes what Civitai says", () => {
  const found = model({
    name: '<img src=x onerror="1">',
    versions: [version(), version({ versionId: "501", name: "v1", paid: "early" })],
    owned: [{ versionId: "501", name: "old <b>.safetensors", label: "loras", infoOnly: false, archived: true }],
  });
  const html = newModelBodyHtml(found, named(found), {}, escapeHtml);
  assert.doesNotMatch(html, /<img src=x|<b>/);
  assert.match(html, /LoRA · Krea 2 · by DemoMaker/);
  assert.match(html, /v1 · Krea 2 · paid/);
  assert.match(html, /in your archive/);
  assert.match(html, /width=320/);
  const box = newModelDialogHtml(escapeHtml);
  assert.match(box, /data-nm="link"/);
  // The browser must not refuse a link without https://, which the server takes.
  assert.match(box, /<form [^>]*novalidate/);
});

test("a mature picture is blurred or left out, as the panel is set", () => {
  const found = model({ nsfw: true });
  const html = (mature) => newModelBodyHtml(found, named(found), { mature }, escapeHtml);
  assert.match(html("blur"), /data-mature="blur"/);
  assert.doesNotMatch(html("hide"), /<img/);
  assert.doesNotMatch(html("show"), /data-mature/);
});

test("a model that can't be filed shows why and no Download fields", () => {
  const found = model({ refused: "Civitai lists this as Workflows.", versions: [], versionId: "" });
  const html = newModelBodyHtml(found, choiceFor(found, ""), {}, escapeHtml);
  assert.match(html, /lists this as Workflows/);
  assert.doesNotMatch(html, /<select/);
});

test("the downloads of new models are listed, the latest first", () => {
  const record = (id, state, extra = {}) => ({ id, source: "new", state, name: `model ${id}`, warnings: [], ...extra });
  const html = requestsHtml(
    [
      record("1", "done", { fileName: "a.safetensors" }),
      { ...record("2", "done"), source: "updates" },
      record("3", "error", { error: "Civitai needs a <key>" }),
      record("4", "downloading", { written: 30, total: 100 }),
      record("5", "waiting", { waitingFor: "check-updates" }),
      record("6", "stopped"),
    ],
    escapeHtml
  );
  assert.deepEqual([...html.matchAll(/data-nm-stop="(\d)"/g)].map((m) => m[1]), ["5", "4"]);
  assert.match(html, /Waiting for the check/);
  assert.match(html, /30%/);
  assert.match(html, /a\.safetensors/);
  assert.match(html, /needs a &lt;key&gt;/);
  assert.doesNotMatch(html, /model 2|model 6/);
});

test("a finished download names the other versions and leads to their card", () => {
  const record = (alsoHere, extra = {}) => ({
    id: "1",
    source: "new",
    state: "done",
    modelId: "500",
    fileName: "a.safetensors",
    warnings: [],
    alsoHere,
    ...extra,
  });
  const html = (...args) => requestsHtml([record(...args)], escapeHtml);
  assert.match(html(["v1 <b>"]), /Downloaded\. You also have v1 &lt;b&gt;\./);
  assert.match(html(["v1"]), /<button[^>]*data-nm-show="500"[^>]*>Show in Updates<\/button>/);
  assert.match(html(["v2", "v1"]), /You also have v2 and v1\./);
  assert.match(html(["v4", "v3", "v2", "v1"]), /You also have v4, v3 and 2 more\./);
  assert.match(html(["v1"], { warnings: ["No preview"] }), /Downloaded\. No preview\. You also have v1\./);
  for (const none of [[], undefined]) assert.doesNotMatch(html(none), /You also have|data-nm-show/);
  assert.doesNotMatch(html(["v1"], { state: "error" }), /You also have|data-nm-show/);
});
