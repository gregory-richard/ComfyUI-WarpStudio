import assert from "node:assert/strict";
import { test } from "node:test";

import { issueMessage } from "../../web/check_results.js";
import {
  CARD_COPY,
  PICTURE_WIDTH,
  THUMB_WIDTH,
  UPDATES_CARD_CSS,
  archiveDriveLabel,
  cardRows,
  civitaiVersionUrl,
  defaultRowKey,
  fileMenuHtml,
  fileSize,
  infoLine,
  openMenuHtml,
  paidChip,
  pickRowKey,
  rowActionsHtml,
  shownAsking,
  sizedImage,
  typeLabel,
  updatesCardHtml,
} from "../../web/updates_card.js";

const escapeHtml = (text) =>
  String(text)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");

const reEsc = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

const fmt = (iso) => iso.slice(0, 10);
const NOW = Date.parse("2026-03-10T00:00:00Z");

const saved = "D:\\L\\moss - glow - v1 (ill).safetensors";
const archivedPath = "Z:\\L\\moss - glow - v0 (ill).safetensors";

function makeItem(extra = {}) {
  return {
    modelId: "55",
    modelType: "lora",
    title: "glow lite",
    creator: "moss",
    modelName: "MiniMax H3 Image",
    modelUrl: "https://civitai.red/models/55",
    modelStats: {
      downloads: 1200,
      comments: 3,
      tipped: 40,
      likes: 15,
      creatorImage: "https://image.civitai.com/a/b/width=96/me.jpeg",
    },
    previewUrl: "https://image.civitai.com/x/abc/original=true/9.jpeg",
    previewType: "image",
    newVersions: [
      {
        versionId: "202",
        versionName: "h3",
        rowName: "h3 multi char swap (mmh3i)",
        fileStem: "glow-h3",
        baseModel: "MiniMax H3 Image",
        versionDate: "2026-03-01T10:00:00Z",
        previewUrl: "https://image.civitai.com/x/abc/original=true/1.jpeg",
        previewType: "image",
      },
      {
        versionId: "203",
        versionName: "v4",
        rowName: "v4",
        baseModel: "Illustrious",
        versionDate: "2026-02-01T10:00:00Z",
        previewUrl: "https://image.civitai.com/x/abc/original=true/2.mp4",
        previewType: "video",
      },
    ],
    hiddenNewVersions: [
      {
        versionId: "204",
        versionName: "v5",
        rowName: "v5",
        baseModel: "Illustrious",
        versionDate: "2026-01-15T10:00:00Z",
      },
    ],
    localVersions: [
      {
        versionId: "101",
        versionName: "v1",
        rowName: "xxl (moss)",
        fileName: "moss - glow - v1 (ill).safetensors",
        filePath: saved,
        modelPath: saved,
        moveKey: "move:0123456789abcdef",
        baseModel: "Illustrious",
        publishedAt: "2026-01-01T10:00:00Z",
        hasLocalPreview: true,
        status: "ok",
      },
      {
        versionId: "100",
        versionName: "v0",
        rowName: "v1 (ill)",
        fileName: "moss - glow - v0 (ill).safetensors",
        filePath: archivedPath,
        modelPath: archivedPath,
        moveKey: "move:fedcba9876543210",
        baseModel: "Illustrious",
        publishedAt: "2025-06-01T10:00:00Z",
        archived: true,
        metadataOnly: true,
        hasLocalPreview: true,
        status: "ok",
      },
    ],
    versionOrder: [
      ["new", 0],
      ["new", 1],
      ["hidden", 0],
      ["saved", 0],
      ["saved", 1],
    ],
    ...extra,
  };
}

const rowsOf = (item = makeItem(), opts = {}) =>
  cardRows(item, { mode: "updates", showHidden: false, ...opts });

const ui = { mode: "updates", drive: "Z:", formatDate: fmt, now: NOW };

test("sizedImage asks Civitai for a smaller picture and leaves others alone", () => {
  assert.equal(
    sizedImage("https://image.civitai.com/x/abc/original=true/1.jpeg", 450),
    "https://image.civitai.com/x/abc/width=450/1.jpeg"
  );
  assert.equal(
    sizedImage("https://image.civitai.com/x/abc/width=1024/1.jpeg", 64),
    "https://image.civitai.com/x/abc/width=64/1.jpeg"
  );
  assert.equal(sizedImage("https://example.com/a.png", 64), "https://example.com/a.png");
  assert.equal(sizedImage("javascript:alert(1)", 64), "");
  assert.equal(sizedImage("", 64), "");
  assert.equal(PICTURE_WIDTH, 450);
  assert.equal(THUMB_WIDTH, 64);
});

test("archiveDriveLabel names the drive, never the path", () => {
  assert.equal(archiveDriveLabel("Z:\\models"), "Z:");
  assert.equal(archiveDriveLabel("\\\\nas\\share\\models"), "nas");
  assert.equal(archiveDriveLabel("/mnt/archive"), "archive");
  assert.equal(archiveDriveLabel(""), "");
});

test("typeLabel names the model types", () => {
  assert.equal(typeLabel("checkpoint"), "Checkpoint");
  assert.equal(typeLabel("lora"), "LoRA");
  assert.equal(typeLabel("vae"), "VAE");
  assert.equal(typeLabel("unet"), "UNet");
  assert.equal(typeLabel("embedding"), "Embedding");
  assert.equal(typeLabel("controlnet"), "Controlnet");
  assert.equal(typeLabel(""), "");
});

test("paidChip says what a Buzz release costs and until when", () => {
  const opts = { now: NOW, formatDate: fmt };
  assert.equal(paidChip({ paid: "permanent" }, opts).short, "Buzz · always");
  assert.equal(paidChip({ paid: "permanent" }, opts).kind, "permanent");
  assert.equal(paidChip({ paid: "early" }, opts).short, "Buzz · early");
  const dated = paidChip({ paid: "early", paidUntil: "2026-03-15T00:00:00Z" }, opts);
  assert.equal(dated.short, "Buzz · 5d left");
  assert.equal(
    dated.title,
    "Early access: costs Buzz to download until 2026-03-15, free after that."
  );
  assert.equal(paidChip({ paid: "" }, opts), null);
});

test("cardRows follows versionOrder and names each row", () => {
  const rows = rowsOf();
  assert.deepEqual(
    rows.map((r) => [r.kind, r.name]),
    [
      ["new", "h3 multi char swap (mmh3i)"],
      ["new", "v4"],
      ["drive", "xxl (moss)"],
      ["archive", "v1 (ill)"],
    ]
  );
  assert.deepEqual(
    rows.map((r) => r.key),
    ["v:202", "v:203", "f:" + saved.toLowerCase(), "f:" + archivedPath.toLowerCase()]
  );
  assert.equal(rows[0].nameTitle, "glow-h3");
  assert.equal(rows[1].nameTitle, "v4");
  assert.equal(rows[2].nameTitle, "moss - glow - v1 (ill).safetensors");
  assert.deepEqual(
    [rows[0].role, rows[0].label, rows[2].role, rows[3].role],
    ["new", "New", "saved", "archived"]
  );
  assert.equal(rows[0].date, "2026-03-01T10:00:00Z");
  assert.equal(rows[2].date, "2026-01-01T10:00:00Z");
  assert.deepEqual(rows[0].picture, {
    url: "https://image.civitai.com/x/abc/original=true/1.jpeg",
    type: "image",
  });
  assert.equal(rows[2].localPath, saved);
  assert.equal(rows[3].localPath, "");
  assert.equal(rows[0].issue, false);
});

test("cardRows falls back when the server sends no card fields", () => {
  const item = makeItem();
  for (const v of [...item.newVersions, ...item.localVersions]) {
    delete v.rowName;
    delete v.fileName;
    delete v.fileStem;
  }
  const rows = rowsOf(item);
  assert.deepEqual(
    rows.map((r) => r.name),
    ["h3", "v4", "v1", "v0"]
  );
  assert.equal(rows[2].nameTitle, "v1");
  const bare = makeItem({ versionOrder: undefined });
  assert.equal(rowsOf(bare).length, 4);
  assert.equal(rowsOf(bare, { showHidden: true }).length, 5);
  const nameless = makeItem();
  nameless.localVersions[0] = { modelPath: saved, filePath: saved };
  assert.equal(rowsOf(nameless)[2].name, "moss - glow - v1 (ill)");
  nameless.localVersions[0] = {};
  assert.equal(rowsOf(nameless)[2].name, "?");
});

test("cardRows: Issues has no releases; Show hidden adds them as Not interested", () => {
  assert.deepEqual(
    rowsOf(makeItem(), { mode: "issues", showHidden: true }).map((r) => r.kind),
    ["drive", "archive"]
  );
  assert.deepEqual(
    rowsOf(makeItem(), { showHidden: true }).map((r) => r.kind),
    ["new", "new", "hidden", "drive", "archive"]
  );
  const hidden = rowsOf(makeItem(), { showHidden: true })[2];
  assert.deepEqual([hidden.role, hidden.label, hidden.key], ["hidden", "Not interested", "v:204"]);
  assert.equal(hidden.slot.hidden, true);
});

test("cardRows marks an issue row", () => {
  const item = makeItem();
  item.localVersions[0].status = "not_found";
  const rows = rowsOf(item);
  assert.equal(rows[2].issue, true);
  assert.equal(rows[2].label, "No match");
});

test("cardRows: a release's slot downloads beside the drive file; a file's slot is its move key", () => {
  const rows = rowsOf();
  assert.deepEqual(
    [rows[0].slot.kind, rows[0].slot.dlKey, rows[0].slot.path],
    ["release", "version:202", saved]
  );
  assert.deepEqual([rows[0].slot.modelId, rows[0].slot.versionId], ["55", "202"]);
  assert.equal(rows[2].slot.kind, "file");
  assert.equal(rows[2].slot.dlKey, "move:0123456789abcdef");
  assert.equal(rows[2].slot.path, saved);
  assert.deepEqual(
    [rows[2].slot.place, rows[2].slot.canDelete, rows[2].slot.canMove],
    ["drive", true, true]
  );
  assert.deepEqual(
    [rows[3].slot.place, rows[3].slot.canDelete, rows[3].slot.canMove],
    ["archive", true, true]
  );
});

test("cardRows: deleted and info-only drive rows have no slot; a drive file with no version cannot move", () => {
  const item = makeItem();
  item.localVersions[0].deleted = true;
  assert.equal(rowsOf(item)[2].slot.kind, "none");
  assert.equal(rowsOf(item)[2].kind, "deleted");
  const info = makeItem();
  info.localVersions[0].metadataOnly = true;
  assert.equal(rowsOf(info)[2].slot.kind, "none");
  const unknown = makeItem();
  delete unknown.localVersions[0].versionId;
  const slot = rowsOf(unknown)[2].slot;
  assert.deepEqual([slot.canDelete, slot.canMove], [true, false]);
});

test("cardRows: a drive copy of an archived release offers Delete, not a second Archive", () => {
  const item = makeItem();
  item.localVersions[0].alsoArchived = "moss - glow - v1 (ill) copy.safetensors";
  const slot = rowsOf(item)[2].slot;
  assert.deepEqual([slot.canDelete, slot.canMove], [true, false]);
  const out = rowActionsHtml(slot, undefined, slotUi(), escapeHtml);
  assert.match(out, /data-row-action="delete"/);
  assert.doesNotMatch(out, /data-row-action="archive"|pi-box/);
  // The archived copy itself can still come back.
  assert.equal(rowsOf(item)[3].slot.canMove, true);
});

test("cardRows: a paid release says so in its slot", () => {
  const item = makeItem();
  item.newVersions[0].paid = "early";
  item.newVersions[0].paidUntil = "2026-03-15T00:00:00Z";
  const slot = rowsOf(item)[0].slot;
  assert.equal(slot.paid, true);
  assert.equal(slot.paidUntil, "2026-03-15T00:00:00Z");
  assert.equal(rowsOf(item)[1].slot.paid, false);
});

test("defaultRowKey: newest new in Updates, first issue in Issues, else the first row", () => {
  const rows = rowsOf();
  assert.equal(defaultRowKey(rows, "updates"), "v:202");
  assert.equal(defaultRowKey(rows.slice(2), "updates"), rows[2].key);
  const item = makeItem();
  item.localVersions.push({
    ...item.localVersions[0],
    modelPath: "D:\L\b.safetensors",
    status: "error",
  });
  item.versionOrder.push(["saved", 2]);
  const issueRows = rowsOf(item, { mode: "issues" });
  assert.equal(issueRows[2].issue, true);
  assert.equal(defaultRowKey(issueRows, "issues"), issueRows[2].key);
  assert.equal(defaultRowKey(rowsOf(), "issues"), "v:202");
  assert.equal(defaultRowKey([], "updates"), "");
});

test("pickRowKey: a remembered row that is gone falls back to the default", () => {
  const rows = rowsOf();
  assert.equal(pickRowKey(rows, "f:d:\\gone.safetensors", "updates"), "v:202");
  assert.equal(pickRowKey(rows, "f:" + saved.toLowerCase(), "updates"), "f:" + saved.toLowerCase());
  assert.equal(pickRowKey(rows, "", "updates"), "v:202");
});

test("infoLine says where each version is", () => {
  const rows = rowsOf(makeItem(), { showHidden: true });
  const [newRow, , hiddenRow, savedRow, archivedRow] = rows;
  assert.equal(infoLine(newRow, ui), "New · 2026-03-01 · not downloaded");
  assert.equal(infoLine(hiddenRow, ui), "Not interested · 2026-01-15 · not downloaded");
  assert.equal(infoLine(savedRow, ui), "Saved · 2026-01-01 · moss - glow - v1 (ill).safetensors");
  assert.equal(infoLine(archivedRow, ui), "Archived · 2025-06-01 · on Z:");
  assert.equal(infoLine({ ...newRow, date: "" }, ui), "New · not downloaded");
  assert.equal(infoLine(archivedRow, { ...ui, drive: "" }), "Archived · 2025-06-01");
});

const GONE = "404 Not Found. The model may have been removed from Civitai.";
const rowLine = (out, key) =>
  out.match(new RegExp(`<div class="cu-u-row"[^>]*data-u-row="${reEsc(escapeHtml(key))}"[\\s\\S]*?</div>`))[0];
const rowCardUi = (fields) => ({
  ...ui,
  records: new Map(),
  canTrash: true,
  archiveSet: true,
  ...fields,
});

test("an archived file Civitai no longer has says Error, and that it is archived", () => {
  const item = makeItem();
  Object.assign(item.localVersions[1], { status: "error", error: GONE });
  const rows = rowsOf(item);
  const archived = rows[3];
  assert.deepEqual([archived.role, archived.label, archived.issue], ["error", "Error", false]);
  assert.equal(infoLine(archived, ui), `Error · 2025-06-01 · archived on Z: · ${GONE}`);
  for (const mode of ["updates", "issues"]) {
    const line = rowLine(updatesCardHtml(item, rows, rowCardUi({ mode }), escapeHtml), archived.key);
    assert.match(line, /<span class="cu-u-lb" data-role="error">Error<\/span>/, mode);
    assert.match(line, /<span class="cu-u-more"> · archived<\/span>/, mode);
  }
  // An archived file Civitai still has says Archived, as before.
  assert.doesNotMatch(rowLine(updatesCardHtml(makeItem(), rowsOf(), rowCardUi(), escapeHtml), archived.key), /cu-u-more/);
});

test("with the archive drive offline, an archived row says so", () => {
  const archived = rowsOf()[3];
  const offline = rowCardUi({ archiveOffline: true });
  assert.equal(infoLine(archived, offline), "Archived · 2025-06-01 · on Z: · Z: isn't connected");
  const line = rowLine(updatesCardHtml(makeItem(), rowsOf(), offline, escapeHtml), archived.key);
  // Short enough to fit the row: the tooltip says the whole sentence.
  assert.match(line, /<span class="cu-u-more"> · Z: offline<\/span>/);
  // A drive row is not about the archive.
  assert.equal(infoLine(rowsOf()[2], offline), "Saved · 2026-01-01 · moss - glow - v1 (ill).safetensors");
});

test("an archived row's Delete question goes when the drive does", () => {
  const item = makeItem();
  const rows = rowsOf(item);
  const asking = new Map([
    [archivedPath, "confirming"],
    [saved, "confirming"],
  ]);
  const out = updatesCardHtml(item, rows, rowCardUi({ asking, archiveOffline: true }), escapeHtml);
  // The bin can't be pressed, so nothing asks to press it again.
  assert.match(rowLine(out, rows[3].key), /data-asking=""/);
  // A file on the drive is still asked about.
  assert.match(rowLine(out, rows[2].key), /data-asking="confirming"/);
  assert.equal(shownAsking(rows[3].slot, "confirming", { archiveOffline: true }), "");
  assert.equal(shownAsking(rows[3].slot, "deleting", { archiveOffline: true }), "deleting");
  assert.equal(shownAsking(rows[3].slot, "confirming", { archiveOffline: false }), "confirming");
});

test("a row asking about Delete says so in words, in place of its status line", () => {
  const item = makeItem();
  const rows = rowsOf(item);
  const out = updatesCardHtml(item, rows, rowCardUi({ asking: new Map([[saved, "confirming"]]) }), escapeHtml);
  const asked = rowLine(out, rows[2].key);
  assert.match(asked, /data-asking="confirming"/);
  assert.match(asked, /<span class="cu-u-ask">Click again to delete<\/span>/);
  assert.match(rowLine(out, rows[3].key), /data-asking=""/);
  assert.equal(CARD_COPY.deleteAsk, "Click again to delete");
  assert.match(UPDATES_CARD_CSS, /\.cu-u-row\[data-asking="confirming"\] \.cu-u-sub \{\s*display: none;/);
  assert.match(UPDATES_CARD_CSS, /\.cu-u-row\[data-asking="confirming"\] \.cu-u-ask \{\s*display: block;/);
});

test("infoLine in Issues is the issue message; a paid release shows its chip", () => {
  const item = makeItem();
  item.localVersions[0].status = "not_found";
  const issueRow = rowsOf(item)[2];
  assert.equal(infoLine(issueRow, { ...ui, mode: "issues" }), issueMessage(issueRow.version));
  assert.match(infoLine(issueRow, ui), /^No match · 2026-01-01 · /);
  const paid = makeItem();
  paid.newVersions[0].paid = "permanent";
  assert.equal(infoLine(rowsOf(paid)[0], ui), "New · 2026-03-01 · Buzz · always");
  const gone = makeItem();
  gone.localVersions[0].deleted = true;
  assert.equal(
    infoLine(rowsOf(gone)[2], ui),
    "Deleted · 2026-01-01 · moss - glow - v1 (ill).safetensors"
  );
});

// --- the slot -------------------------------------------------------------------------

const rec = (fields) => ({ id: "r1", key: "x", state: "waiting", written: 0, total: 0, ...fields });
const cells = (html) =>
  html.match(/<span class="cu-u-cell[^"]*">.*?<\/span>(?=<span class="cu-u-cell|$)/gs);
const slotUi = (fields) => ({
  canTrash: true,
  archiveSet: true,
  asking: "",
  now: NOW,
  formatDate: fmt,
  ...fields,
});
const release = (fields) => ({
  kind: "release",
  dlKey: "version:202",
  modelId: "55",
  versionId: "202",
  path: saved,
  hidden: false,
  paid: false,
  paidKind: "",
  paidUntil: "",
  place: "drive",
  canDelete: false,
  canMove: false,
  ...fields,
});
const file = (fields) => ({
  kind: "file",
  dlKey: "move:0123456789abcdef",
  modelId: "55",
  versionId: "101",
  path: saved,
  hidden: false,
  paid: false,
  paidKind: "",
  paidUntil: "",
  place: "drive",
  canDelete: true,
  canMove: true,
  ...fields,
});
const html = (slot, record, fields) => rowActionsHtml(slot, record, slotUi(fields), escapeHtml);

test("rowActionsHtml: a new release offers Download and Not interested; a hidden one Show again", () => {
  const out = html(release(), undefined);
  assert.match(out, /pi-download/);
  assert.match(out, /data-dl-action="download"/);
  assert.match(out, /data-hide-action="hide"/);
  assert.match(out, /pi-eye-slash/);
  assert.match(out, /title="Not interested"/);
  assert.doesNotMatch(out, /data-archive-action/);
  const hidden = html(release({ hidden: true }), undefined);
  assert.match(hidden, /data-hide-action="show"/);
  assert.match(hidden, /pi-eye"/);
  assert.match(hidden, /title="Show again"/);
});

test("rowActionsHtml: a paid release shows its Buzz chip where Download goes", () => {
  const out = html(
    release({ paid: true, paidKind: "early", paidUntil: "2026-03-15T00:00:00Z" }),
    undefined
  );
  assert.match(out, /class="cu-u-buzz"/);
  assert.match(out, /pi-bolt/);
  assert.match(out, /data-paid="early"/);
  assert.match(
    out,
    /title="Early access: costs Buzz to download until 2026-03-15, free after that\."/
  );
  assert.doesNotMatch(out, /data-dl-action="download"/);
  assert.match(out, /data-hide-action="hide"/);
  const forever = html(release({ paid: true, paidKind: "permanent" }), undefined);
  assert.match(forever, /data-paid="permanent"/);
});

test("rowActionsHtml: waiting, downloading, done and error keep two cells", () => {
  const waiting = html(release(), rec({ state: "waiting", waitingFor: "scan" }));
  assert.match(waiting, /pi-clock/);
  assert.match(waiting, /title="Waiting for the metadata fetch"/);
  assert.match(waiting, /data-dl-action="stop" data-request-id="r1"/);
  assert.match(waiting, /pi-times/);
  const running = html(file(), rec({ state: "downloading", written: 50, total: 100 }));
  assert.match(running, /role="progressbar"/);
  assert.match(running, /aria-valuenow="50"/);
  assert.match(running, /pi-stop-circle/);
  const done = html(release(), rec({ state: "done" }));
  assert.match(done, /pi-check/);
  const warned = html(release(), rec({ state: "done", warnings: ["the old file stayed"] }));
  assert.match(warned, /pi-exclamation-triangle/);
  assert.match(warned, /title="the old file stayed"/);
  const failed = html(release(), rec({ state: "error", error: "boom" }));
  assert.match(failed, /pi-refresh/);
  assert.match(failed, /data-dl-action="download"/);
  assert.match(failed, /title="Retry"/);
  assert.match(failed, /data-hide-action="hide"/);
});

test("rowActionsHtml: a file's failed move retries in the second cell", () => {
  const failed = html(file(), rec({ state: "error", error: "boom", to: "archive" }));
  const [first, second] = cells(failed);
  assert.match(first, /data-row-action="delete"/);
  assert.match(second, /pi-refresh/);
  assert.match(second, /data-row-action="archive"/);
  assert.match(second, /title="Retry"/);
  const back = html(file({ place: "archive" }), rec({ state: "error", to: "drive" }));
  assert.match(cells(back)[1], /data-row-action="unarchive"/);
});

test("rowActionsHtml: a file on the drive offers Delete and Archive; on the archive Delete and Unarchive", () => {
  const [del, move] = cells(html(file(), undefined));
  assert.match(del, /pi-trash/);
  assert.match(del, /data-row-action="delete"/);
  assert.match(del, new RegExp(`data-path="${reEsc(escapeHtml(saved))}"`));
  assert.match(move, /pi-box/);
  assert.match(move, /data-row-action="archive"/);
  assert.match(move, new RegExp(`title="${CARD_COPY.archiveTitle}"`));
  const onArchive = html(file({ place: "archive", path: archivedPath }), undefined);
  const [adel, aback] = cells(onArchive);
  assert.match(adel, new RegExp(`title="${CARD_COPY.deleteArchivedTitle.replace("'", "&#039;")}"`));
  assert.match(aback, /pi-undo/);
  assert.match(aback, /data-row-action="unarchive"/);
  assert.match(aback, new RegExp(`title="${CARD_COPY.unarchiveTitle}"`));
});

test("rowActionsHtml: no Archive without an archive folder; no Delete without the Recycle Bin", () => {
  const noArchive = html(file(), undefined, { archiveSet: false });
  assert.doesNotMatch(noArchive, /pi-box/);
  assert.match(noArchive, /data-row-action="delete"/);
  const noTrash = html(file(), undefined, { canTrash: false });
  assert.doesNotMatch(noTrash, /data-row-action/);
  const noMove = html(file({ canMove: false }), undefined);
  assert.doesNotMatch(noMove, /pi-box/);
  const noDelete = html(file({ canDelete: false }), undefined);
  assert.doesNotMatch(noDelete, /pi-trash/);
});

test("rowActionsHtml: Delete asks, then deletes", () => {
  const asking = html(file(), undefined, { asking: "confirming" });
  assert.match(asking, /data-row-action="delete"[^>]*data-confirm/);
  const deleting = html(file(), undefined, { asking: "deleting" });
  assert.match(deleting, /pi-spin pi-spinner/);
  assert.match(deleting, /data-deleting disabled/);
});

test("rowActionsHtml: Delete's question says where the file goes", () => {
  const here = html(file(), undefined, { asking: "confirming" });
  assert.match(here, /title="Click again to send it to the Recycle Bin"/);
  const there = html(file({ place: "archive", path: archivedPath }), undefined, {
    asking: "confirming",
  });
  assert.match(there, /title="Click again to send it to the archive drive&#039;s recycle bin"/);
  assert.match(there, /aria-label="Click again to send it to the archive drive&#039;s recycle bin"/);
});

test("rowActionsHtml: with the archive drive offline, nothing that needs it can be pressed", () => {
  const offline = { archiveOffline: true, drive: "Z:" };
  const [adel, aback] = cells(html(file({ place: "archive", path: archivedPath }), undefined, offline));
  assert.match(adel, /pi-trash/);
  assert.match(aback, /pi-undo/);
  for (const cell of [adel, aback]) {
    assert.match(cell, /aria-disabled="true"/);
    assert.doesNotMatch(cell, /data-row-action/);
    assert.match(cell, /title="Z: isn&#039;t connected"/);
  }
  // On the drive, Delete still works; Archive waits for the drive.
  const [del, move] = cells(html(file(), undefined, offline));
  assert.match(del, /data-row-action="delete"/);
  assert.doesNotMatch(del, /disabled/);
  assert.match(move, /pi-box/);
  assert.match(move, /aria-disabled="true"/);
  assert.doesNotMatch(move, /data-row-action/);
  // A failed move offers its retry only once the drive is back.
  const [, retry] = cells(html(file(), rec({ state: "error", error: "e", to: "archive" }), offline));
  assert.match(retry, /aria-disabled="true"/);
  assert.doesNotMatch(retry, /data-row-action/);
  // Downloads go to this drive: a release is not held back.
  assert.match(html(release(), undefined, offline), /data-dl-action="download"/);
  // Each keeps its own name for a screen reader; only the tooltip says why it waits.
  assert.match(adel, /aria-label="Delete"/);
  assert.match(aback, /aria-label="Unarchive"/);
  assert.match(move, /aria-label="Archive"/);
  assert.match(retry, /aria-label="Retry"/);
  // Without a drive name the message still reads.
  const [nameless] = cells(html(file({ place: "archive" }), undefined, { archiveOffline: true, drive: "" }));
  assert.match(nameless, /title="The archive drive isn&#039;t connected"/);
});

test("rowActionsHtml: while a release's file list is asked for, Download spins and waits", () => {
  const listing = new Set(["version:202"]);
  const [first, second] = cells(html(release(), undefined, { listing }));
  assert.match(first, /pi-spin pi-spinner/);
  assert.match(first, /aria-busy="true"/);
  assert.match(first, / disabled/);
  assert.match(first, /title="Asking Civitai for the files…"/);
  assert.match(second, /data-hide-action="hide"/);
  // Another release, or the same one once the list is in, offers Download.
  assert.match(html(release({ dlKey: "version:203" }), undefined, { listing }), /data-dl-action="download"/);
  assert.match(html(release(), undefined, { listing: new Set() }), /data-dl-action="download"/);
  // A paid release never asks.
  assert.doesNotMatch(html(release({ paid: true, paidKind: "early" }), undefined, { listing }), /pi-spinner/);
  // Retry after a failed download asks too, and spins the same way.
  const [retry] = cells(html(release(), rec({ state: "error", error: "e" }), { listing }));
  assert.match(retry, /pi-spin pi-spinner/);
  assert.doesNotMatch(retry, /data-dl-action/);
});

test("rowActionsHtml: a deleted file has two empty cells", () => {
  const out = html({ kind: "none" }, undefined);
  assert.equal((out.match(/class="cu-u-cell/g) || []).length, 2);
  assert.doesNotMatch(out, /<button|<i /);
});

test("every slot state is exactly two cells", () => {
  const records = [
    undefined,
    rec({ state: "waiting" }),
    rec({ state: "downloading", total: 10, written: 1 }),
    rec({ state: "done" }),
    rec({ state: "done", warnings: ["w"] }),
    rec({ state: "error", error: "e" }),
  ];
  const slots = [
    release(),
    release({ hidden: true }),
    release({ paid: true, paidKind: "early" }),
    file(),
    file({ place: "archive" }),
    { kind: "none" },
  ];
  for (const slot of slots) {
    for (const record of records) {
      for (const fields of [
        {},
        { archiveSet: false },
        { canTrash: false },
        { asking: "deleting" },
        { archiveOffline: true, drive: "Z:" },
        { listing: new Set(["version:202"]) },
      ]) {
        const out = html(slot, record, fields);
        assert.equal(
          (out.match(/class="cu-u-cell/g) || []).length,
          2,
          JSON.stringify([slot, record, fields])
        );
      }
    }
  }
});

// --- the card -------------------------------------------------------------------------

const cardUi = (fields) => ({
  mode: "updates",
  selectedKey: "v:202",
  drive: "Z:",
  formatDate: fmt,
  copyTitle: (path) => `Copy ${path}`,
  records: new Map(),
  asking: new Map(),
  canTrash: true,
  archiveSet: true,
  now: NOW,
  ...fields,
});
const card = (item = makeItem(), fields, opts) => {
  const rows = rowsOf(item, opts);
  return updatesCardHtml(item, rows, cardUi(fields), escapeHtml);
};

test("updatesCardHtml: the pill, the N new tag and the names, with no line above the rows", () => {
  const out = card();
  assert.match(out, /data-u-pill[^>]*><span class="cu-g-ptype">LoRA \| <\/span>MiniMax H3 Image</);
  assert.match(out, /class="cu-u-new"[^>]*>2 new</);
  assert.match(out, /class="cu-g-title" title="glow lite">glow lite</);
  assert.match(out, /class="cu-g-creator" title="moss">moss</);
  // Each row says its own status, so nothing sits above the rows.
  assert.doesNotMatch(out, /data-u-info|cu-u-info|data-info=/);
  assert.match(out, /<img [^>]*src="https:\/\/image\.civitai\.com\/x\/abc\/width=450\/1\.jpeg"/);
  assert.match(
    out,
    /class="cu-g-avatar" src="https:\/\/image\.civitai\.com\/a\/b\/width=96\/me\.jpeg"/
  );
  assert.match(out, /class="cu-u-pic" data-u-pic/);
  assert.match(out, /aria-label="Open the preview of glow lite"/);
  assert.match(out, /1\.2k/);
});

test("updatesCardHtml: a row's status line adds the price of a paid release, and in Issues the issue", () => {
  const paid = makeItem();
  paid.newVersions[0].paid = "permanent";
  assert.match(
    card(paid),
    /class="cu-u-date"> · 2026-03-01<\/span><span class="cu-u-more"> · Buzz · always<\/span>/
  );
  // A free release and a saved file add nothing: the status word says it.
  assert.doesNotMatch(card(), /cu-u-more/);
  const item = makeItem();
  item.localVersions[0].status = "not_found";
  const out = card(item, { mode: "issues" }, { mode: "issues" });
  const message = escapeHtml(issueMessage(item.localVersions[0]));
  assert.ok(out.includes(`<span class="cu-u-more"> · ${message}</span>`), out);
});

test("updatesCardHtml: a card redrawn while Delete asks keeps the question on that row", () => {
  const out = card(makeItem(), { asking: new Map([[saved, "confirming"]]) });
  assert.match(out, /data-row-action="delete"[^>]*data-path="[^"]*v1 \(ill\)\.safetensors"[^>]*data-confirm/);
  assert.equal((out.match(/data-confirm/g) || []).length, 1);
});

test("rowActionsHtml: a finished move says Moved, a finished download Downloaded", () => {
  const moved = html(file(), rec({ state: "done", kind: "move" }));
  assert.match(moved, /pi-check[^]*title="Moved"|title="Moved"[^]*pi-check/);
  const downloaded = html(release(), rec({ state: "done", kind: "download" }));
  assert.match(downloaded, /title="Downloaded"/);
});

test("rowActionsHtml: a move that kept both copies gives the file its buttons back", () => {
  const warned = rec({ state: "done", kind: "move", warnings: ["Both copies are kept: …"] });
  const [del, move] = cells(html(file(), warned));
  assert.match(del, /data-row-action="delete"/);
  assert.match(move, /data-row-action="archive"/);
  const [adel, aback] = cells(html(file({ place: "archive", path: archivedPath }), warned));
  assert.match(adel, /data-row-action="delete"/);
  assert.match(aback, /data-row-action="unarchive"/);
  assert.doesNotMatch(html(file(), warned), /pi-exclamation-triangle|pi-check/);
  // The warning itself shows in place of the row's name.
  const item = makeItem();
  const records = new Map([["move:0123456789abcdef", { ...warned, key: "move:0123456789abcdef" }]]);
  const out = card(item, { records });
  assert.match(out, /data-dl-state="done" data-dl-warn="1"/);
  assert.match(out, /class="cu-u-fail" title="Both copies are kept: …">Both copies are kept: …</);
});

test("updatesCardHtml: one row per version, marked, with the selected one current", () => {
  const out = card();
  assert.equal((out.match(/data-u-row="/g) || []).length, 4);
  assert.equal((out.match(/aria-current="true"/g) || []).length, 1);
  assert.match(out, /data-u-row="v:202"[^>]*aria-current="true"/);
  assert.match(out, /data-pic="https:\/\/image\.civitai\.com\/x\/abc\/original=true\/1\.jpeg"/);
  assert.match(out, /data-pic-type="video"/);
  assert.match(out, new RegExp(`data-local-path="${reEsc(escapeHtml(saved))}"`));
  assert.match(out, /data-pill="LoRA \| Illustrious"/);
  assert.match(out, /class="cu-u-sub" title="Archived · 2025-06-01 · on Z:"/);
  assert.match(out, /role="list"/);
  assert.match(out, /role="listitem" tabindex="0"/);
  assert.match(out, /class="cu-u-tn"[^>]*><img [^>]*width=64\/1\.jpeg/);
  // Every row says its status in words, with its date, under its name.
  assert.match(out, /class="cu-u-lb" data-role="new">New<\/span><span class="cu-u-date"> · 2026-03-01</);
  assert.match(out, /class="cu-u-lb" data-role="saved">Saved</);
  assert.match(out, /class="cu-u-lb" data-role="archived">Archived</);
  assert.match(out, /class="cu-u-fail"/);
});

test("updatesCardHtml: saved rows copy their path; releases do not", () => {
  const out = card();
  assert.match(out, /class="cu-u-name cu-copy-path" data-path="[^"]*v1 \(ill\)\.safetensors"/);
  assert.match(out, /title="Copy D:\\L\\moss - glow - v1 \(ill\)\.safetensors"/);
  assert.match(out, /class="cu-u-name" title="glow-h3">h3 multi char swap \(mmh3i\)</);
});

test("updatesCardHtml: a row's slot carries its key and its JSON", () => {
  const out = card();
  assert.match(out, /class="cu-dl cu-u-acts" data-dl-key="version:202" data-slot="/);
  const attr = out.match(/data-dl-key="version:202" data-slot="([^"]*)"/)[1];
  const slot = JSON.parse(attr.replaceAll("&quot;", '"').replaceAll("&amp;", "&"));
  assert.equal(slot.dlKey, "version:202");
  assert.equal(slot.kind, "release");
});

test("updatesCardHtml: a running download shows in its row", () => {
  const records = new Map([
    ["version:202", rec({ key: "version:202", state: "error", error: "boom" })],
  ]);
  const out = card(makeItem(), { records });
  assert.match(out, /data-dl-state="error"/);
  assert.match(out, /class="cu-u-fail" title="boom">boom</);
});

test("updatesCardHtml: no N new tag for one release, no ↗ without an https link", () => {
  const item = makeItem({ modelUrl: "javascript:alert(1)" });
  item.newVersions.pop();
  item.versionOrder = [
    ["new", 0],
    ["saved", 0],
    ["saved", 1],
  ];
  const out = card(item);
  assert.doesNotMatch(out, /cu-u-new/);
});

test("updatesCardHtml: the picture's open button is an icon that opens a menu", () => {
  const out = card();
  const open = out.match(/<button [^>]*data-u-open[^>]*>.*?<\/button>/)[0];
  assert.match(open, /class="cu-g-open"/);
  assert.match(open, /aria-haspopup="true"/);
  assert.match(open, /aria-expanded="false"/);
  assert.match(open, /title="Open in Explorer or on Civitai"/);
  // Each card's button says which model it opens.
  assert.match(open, /aria-label="Open glow lite in Explorer or on Civitai"/);
  assert.match(open, />↗<\/button>$/);
  // The model's page, for the menu; a link that isn't https is never offered.
  assert.match(open, /data-model-url="https:\/\/civitai\.red\/models\/55"/);
  assert.match(card(makeItem({ modelUrl: "javascript:alert(1)" })), /data-u-open[^>]*data-model-url=""/);
  // It opens a menu now, never Civitai straight away.
  assert.doesNotMatch(out, /<a class="cu-g-open"/);
  // Each row says which version it is, for the menu's Civitai link.
  assert.match(out, /data-u-row="v:202"[^>]*data-version-id="202"/);
  assert.match(out, /data-u-row="f:d:[^"]*"[^>]*data-version-id="101"/);
});

const LISTING = {
  like: "beta7",
  files: [
    {
      id: "4",
      name: "10Eros_Max_8stepTurbo_v1.0_hybrid-int8_HQ.safetensors",
      short: "hybrid-int8_HQ",
      fp: "int8",
      sizeKB: 22356639,
      primary: false,
      checked: true,
      reason: "",
      guess: true,
    },
    {
      id: "3",
      name: "10Eros_Max_8stepTurbo_v1.0_ref2va_orthfix.safetensors",
      short: "ref2va_orthfix",
      fp: "bf16",
      sizeKB: 39280209,
      primary: true,
      checked: false,
      reason: "Civitai hasn't checked this file yet.",
      guess: false,
    },
    {
      id: "2",
      name: "<b>x</b>.safetensors",
      short: "<b>x</b>",
      fp: "",
      sizeKB: 900000,
      primary: false,
      checked: true,
      reason: "",
      guess: false,
    },
  ],
};

test("fileSize says a file's size the way Explorer does", () => {
  assert.equal(fileSize(22356639), "21.3 GB");
  assert.equal(fileSize(39280209), "37.5 GB");
  assert.equal(fileSize(900000), "879 MB");
  assert.equal(fileSize(0), "");
  assert.equal(fileSize(undefined), "");
});

test("fileMenuHtml lists each file with its precision and size, your variant marked", () => {
  const out = fileMenuHtml(LISTING, escapeHtml);
  const items = out.match(/<button [^>]*data-u-file[^>]*>.*?<\/button>/g);
  assert.equal(items.length, 3);
  const [guess, unchecked, plain] = items;
  assert.match(guess, /data-u-file="4"/);
  assert.match(guess, /title="10Eros_Max_8stepTurbo_v1\.0_hybrid-int8_HQ\.safetensors"/);
  assert.match(guess, /<span class="cu-u-ffp">int8<\/span>/);
  assert.match(guess, /<span class="cu-u-fsize">21\.3 GB<\/span>/);
  assert.match(guess, /<span class="cu-g-vname">hybrid-int8_HQ<\/span>/);
  assert.match(guess, /<span class="cu-u-flike">like beta7<\/span>/);
  assert.doesNotMatch(guess, /aria-disabled/);
  // A file Civitai hasn't checked can't be picked, and says why.
  assert.match(unchecked, /aria-disabled="true"/);
  assert.match(unchecked, /title="Civitai hasn&#039;t checked this file yet\."/);
  assert.doesNotMatch(unchecked, /cu-u-flike/);
  // Names are escaped; a file without a precision says so with a dash.
  assert.match(plain, /&lt;b&gt;x&lt;\/b&gt;/);
  assert.doesNotMatch(plain, /<b>/);
  assert.match(plain, /<span class="cu-u-ffp">–<\/span>/);
});

test("the file list hangs over the card, in the panel's colours", () => {
  assert.match(UPDATES_CARD_CSS, /\.cu-u-fpop \{[^}]*position: fixed;/);
  assert.match(UPDATES_CARD_CSS, /\.cu-u-fpop \{[^}]*--cu-bone: #eceae4;/);
  assert.match(UPDATES_CARD_CSS, /\.cu-u-fpop \.cu-g-vitem\[aria-disabled="true"\] \{[^}]*cursor: not-allowed/);
});

test("civitaiVersionUrl opens the model on the version the card shows", () => {
  assert.equal(
    civitaiVersionUrl("https://civitai.red/models/55", "202"),
    "https://civitai.red/models/55?modelVersionId=202"
  );
  assert.equal(
    civitaiVersionUrl("https://civitai.red/models/55?modelVersionId=1", "202"),
    "https://civitai.red/models/55?modelVersionId=202"
  );
  assert.equal(civitaiVersionUrl("https://civitai.red/models/55", ""), "https://civitai.red/models/55");
  assert.equal(civitaiVersionUrl("javascript:alert(1)", "202"), "");
  assert.equal(civitaiVersionUrl("", "202"), "");
});

test("openMenuHtml offers Explorer for a file and Civitai for a known model", () => {
  const path = 'D:\\L\\"q".safetensors';
  const both = openMenuHtml(
    { filePath: path, civitaiUrl: "https://civitai.red/models/55?modelVersionId=101" },
    escapeHtml
  );
  const reveal = both.match(/<button [^>]*data-u-reveal[^>]*>.*?<\/button>/)[0];
  assert.match(reveal, /pi-folder-open/);
  assert.match(reveal, />Open in Explorer</);
  assert.match(reveal, new RegExp(`data-path="${reEsc(escapeHtml(path))}"`));
  assert.doesNotMatch(reveal, /aria-disabled/);
  const link = both.match(/<a [^>]*data-u-civitai[^>]*>.*?<\/a>/)[0];
  assert.match(link, /href="https:\/\/civitai\.red\/models\/55\?modelVersionId=101"/);
  assert.match(link, /target="_blank"/);
  assert.match(link, /rel="noopener noreferrer"/);
  assert.match(link, /pi-external-link/);
  // The link names the site it goes to.
  assert.match(link, />Open on civitai\.red</);
  // A release not downloaded has no file: Explorer stays, greyed, and says why.
  const noFile = openMenuHtml({ filePath: "", civitaiUrl: "https://civitai.red/models/55" }, escapeHtml);
  assert.match(noFile, /data-u-reveal[^>]*aria-disabled="true"/);
  assert.match(noFile, /title="This version isn&#039;t on your drives"/);
  assert.doesNotMatch(noFile, /data-path=/);
  // With another version on the drive, Explorer shows that file and says which;
  // Choose source stays with the version the card shows.
  const own = openMenuHtml({ filePath: "", ownPath: "D:\\L\\maker - v1.safetensors" }, escapeHtml);
  assert.match(own, /data-u-reveal data-path="D:\\L\\maker - v1\.safetensors"/);
  assert.match(own, /title="This version isn&#039;t on your drives\. Shows your maker - v1\.safetensors"/);
  assert.doesNotMatch(own, /aria-disabled|data-u-source/);
  // The shown version's own file comes first.
  assert.match(openMenuHtml({ filePath: path, ownPath: "D:\\other" }, escapeHtml), new RegExp(`data-u-reveal data-path="${reEsc(escapeHtml(path))}">`));
  // A model Civitai doesn't know has no link.
  const noLink = openMenuHtml({ filePath: path, civitaiUrl: "" }, escapeHtml);
  assert.doesNotMatch(noLink, /data-u-civitai|<a /);
});

test("updatesCardHtml: a row without a picture says No preview", () => {
  const item = makeItem({ previewUrl: "" });
  delete item.newVersions[0].previewUrl;
  assert.match(card(item), /class="cu-g-noimg"[^>]*>No preview</);
  const video = card(makeItem(), { selectedKey: "v:203" });
  assert.match(
    video,
    /<video [^>]*src="https:\/\/image\.civitai\.com\/x\/abc\/original=true\/2\.mp4/
  );
});

test("updatesCardHtml: falls back to the old fields and keeps the stats row without numbers", () => {
  const item = makeItem({ title: undefined, creator: undefined, modelStats: undefined });
  const out = card(item);
  assert.match(out, /class="cu-g-title" title="MiniMax H3 Image">/);
  assert.match(out, /class="cu-g-foot"/);
  assert.match(out, /class="cu-g-likes"><\/span>/);
});

test("updatesCardHtml: a model without Civitai's numbers shows no stats", () => {
  // The server sends {} for a card none of whose files has them (most Issues cards).
  const avatarOnly = { creatorImage: "https://image.civitai.com/a/b/width=96/me.jpeg" };
  for (const modelStats of [{}, avatarOnly, { downloads: null }]) {
    const out = card(makeItem({ modelStats }));
    assert.doesNotMatch(out, /undefined|class="cu-g-stat"/, JSON.stringify(modelStats));
    assert.match(out, /class="cu-g-likes"><\/span>/);
  }
  const some = card(makeItem({ modelStats: { downloads: 5 } }));
  assert.match(some, /title="5 downloads"/);
  assert.match(some, /title="0 likes"/);
  assert.doesNotMatch(some, /undefined/);
});

test("updatesCardHtml: every text carries its full text in its title", () => {
  const out = card();
  for (const cls of [
    "cu-g-pill",
    "cu-g-creator",
    "cu-g-title",
    "cu-u-sub",
    "cu-u-name",
    "cu-u-new",
  ]) {
    const tags = out.match(new RegExp(`<span class="${cls}(?: [^"]*)?"[^>]*>`, "g")) || [];
    assert.ok(tags.length, cls);
    for (const tag of tags) assert.match(tag, /title="/, tag);
  }
});

test("updatesCardHtml escapes names, paths and the slot JSON", () => {
  const item = makeItem({ title: '<b>"x"</b>', creator: "a&b" });
  item.localVersions[0].rowName = "<script>";
  item.localVersions[0].filePath = 'D:\\L\\"q".safetensors';
  const out = card(item);
  assert.doesNotMatch(out, /<script>|<b>/);
  assert.match(out, /&lt;script&gt;/);
  assert.match(out, /a&amp;b/);
  assert.match(out, /data-path="D:\\L\\&quot;q&quot;\.safetensors"/);
  assert.doesNotMatch(out, /data-slot="[^"]*"[^ >]*"/);
});

test("the card CSS keeps the layout still", () => {
  assert.match(UPDATES_CARD_CSS, /\.cu-item\.cu-u-card \{[^}]*height: 224px/);
  // The picture stands 3:4 at the card's inner height: (224 - 2 * 1 border - 2 * 6 padding) * 3 / 4.
  assert.match(UPDATES_CARD_CSS, /grid-template-columns: min\(158px, 42%\) minmax\(0, 1fr\)/);
  assert.match(UPDATES_CARD_CSS, /minmax\(min\(380px, 100%\), 1fr\)/);
  // Rows scroll inside the card, so a model with many versions is no taller than the next.
  assert.match(UPDATES_CARD_CSS, /\.cu-u-rows \{[^}]*overflow-y: auto/);
  assert.match(UPDATES_CARD_CSS, /18px minmax\(0, 1fr\) 52px/);
  assert.match(UPDATES_CARD_CSS, /\.cu-u-row \{[^}]*height: 34px/);
  assert.match(UPDATES_CARD_CSS, /text-overflow: ellipsis/);
  assert.match(UPDATES_CARD_CSS, /data-mature="blur"/);
});
