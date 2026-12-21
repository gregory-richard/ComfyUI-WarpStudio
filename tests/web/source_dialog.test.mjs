import assert from "node:assert/strict";
import test from "node:test";

import { chosenSourceUrl, sourceDialogHtml, sourceRowsHtml } from "../../web/source_dialog.js";
import { openMenuHtml } from "../../web/updates_card.js";

const escapeHtml = (text) =>
  String(text)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");

test("the box leaves checking a pasted link to the server, which also takes one without https", () => {
  assert.match(sourceDialogHtml("a.safetensors", escapeHtml), /<form [^>]*\bnovalidate\b/);
});

test("sourceRowsHtml offers each listing and picks the current one", () => {
  const html = sourceRowsHtml(
    [
      {
        source: "civitai",
        url: "https://civitai.red/models/2?modelVersionId=20",
        title: "Qwen Image 2.1",
        version: "v2.1",
        creator: "CivitaiOfficial",
        current: false,
      },
      {
        source: "civitai",
        url: "https://civitai.red/models/1?modelVersionId=10",
        title: "Qwen Image 2.1",
        version: "2.1",
        creator: "8stepmafia",
        current: true,
      },
      {
        source: "huggingface",
        url: "https://huggingface.co/Comfy-Org/Q/blob/main/a.safetensors",
        title: "Q",
        creator: "Comfy-Org",
        file: "a.safetensors",
      },
    ],
    escapeHtml
  );
  assert.equal((html.match(/type="radio"/g) || []).length, 3);
  assert.match(html, /value="https:\/\/civitai\.red\/models\/1\?modelVersionId=10" checked/);
  assert.doesNotMatch(html, /modelVersionId=20" checked/);
  assert.match(html, />Hugging Face</);
  assert.match(html, />now</);
});

test("sourceDialogHtml has a paste field and Use and Cancel", () => {
  const html = sourceDialogHtml('a "b".safetensors', escapeHtml);
  assert.match(html, /data-src-url/);
  assert.match(html, /value="use"/);
  assert.match(html, /value="cancel"/);
  assert.match(html, /a &quot;b&quot;\.safetensors/);
});

test("chosenSourceUrl takes a pasted link over the picked row", () => {
  assert.equal(
    chosenSourceUrl(" https://hf.co/a/b ", "https://civitai.red/models/1"),
    "https://hf.co/a/b"
  );
  assert.equal(chosenSourceUrl("", "https://civitai.red/models/1"), "https://civitai.red/models/1");
  assert.equal(chosenSourceUrl("", undefined), "");
});

test("openMenuHtml offers Choose source for a file on the drive only", () => {
  assert.match(
    openMenuHtml({ filePath: "D:\\m.safetensors" }, escapeHtml),
    /data-u-source data-path="D:\\m\.safetensors"/
  );
  assert.doesNotMatch(openMenuHtml({ filePath: "" }, escapeHtml), /data-u-source/);
});
