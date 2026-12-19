import assert from "node:assert/strict";
import { test } from "node:test";

import { fieldStyles, listEntries, listField, listSetting, pathField } from "../../web/settings_fields.js";

/* The little of a textarea that listField uses. */
function fakeDocument() {
  return {
    createElement: () => {
      const handlers = [];
      return {
        value: "",
        setAttribute() {},
        addEventListener: (kind, handler) => handlers.push([kind, handler]),
        fire: (kind, event = {}) => handlers.forEach(([of, handler]) => of === kind && handler(event)),
        blur() {
          this.fire("change");
        },
      };
    },
  };
}

test("a list setting reads semicolons and lines, and is stored as one text", () => {
  assert.deepEqual(listEntries(" C:\\a b ;D:\\c\r\n\nE:\\d; "), ["C:\\a b", "D:\\c", "E:\\d"]);
  assert.deepEqual(listEntries(undefined), []);
  assert.equal(listSetting(["C:\\a", "D:\\c"]), "C:\\a; D:\\c");
  assert.equal(listSetting(undefined), "");
});

test("the list box shows one entry per line and saves when it is left, not on each key", () => {
  globalThis.document = fakeDocument();
  const saved = [];
  const box = listField("LoRA Paths", (value) => saved.push(value), "C:\\a; D:\\c");
  assert.equal(box.value, "C:\\a\nD:\\c");
  assert.equal(box.rows, 2);
  box.value += "\nE:\\d\n";
  box.fire("input");
  assert.equal(box.rows, 4);
  box.fire("keydown", { key: "a" });
  assert.deepEqual(saved, []);
  box.fire("change");
  box.fire("change"); // nothing new
  assert.deepEqual(saved, ["C:\\a; D:\\c; E:\\d"]);
  // Escape closes the settings: what was typed is kept.
  box.value = "";
  box.fire("keydown", { key: "Escape" });
  assert.deepEqual(saved.slice(1), [""]);
  delete globalThis.document;
});

test("a path box holds one line, and Enter saves it", () => {
  globalThis.document = fakeDocument();
  const saved = [];
  const box = pathField("Model file", (value) => saved.push(value), "C:\\a;b.gguf");
  assert.equal(box.value, "C:\\a;b.gguf"); // a path may hold a semicolon
  box.value = " D:\\q.gguf\n";
  let kept = true;
  box.fire("keydown", { key: "Enter", preventDefault: () => (kept = false) });
  assert.equal(kept, false);
  assert.deepEqual(saved, ["D:\\q.gguf"]);
  delete globalThis.document;
});

test("the styles name each setting", () => {
  const css = fieldStyles(["A.Path", "B.Path"], ["C.Text"]);
  assert.match(css, /\[data-setting-id="A\.Path"\] > div,\n\[data-setting-id="B\.Path"\] > div \{ flex-wrap: wrap/);
  assert.match(css, /\[data-setting-id="C\.Text"\] > div > :last-child \{ flex: 0 1 22rem/);
});
