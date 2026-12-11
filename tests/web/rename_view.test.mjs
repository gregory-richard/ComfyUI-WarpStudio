import assert from "node:assert/strict";
import { test } from "node:test";

import { flagInfo } from "../../web/rename_view.js";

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
