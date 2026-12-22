import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { fieldStyles } from "./settings_fields.js";
import {
  HIDDEN_KEY,
  MEDIUM_SETTINGS,
  SETTINGS,
  WIDE_SETTINGS,
  configFromSettings,
  localAiText,
  settingDefinitions,
  settingsFromConfig,
} from "./panel_settings.js";
import { renderRenameView, createRenameStore, namingModelChoices, RENAME_JOB_TYPES } from "./rename_view.js";
import { renderGalleryView } from "./gallery_view.js";
import { statusRowView } from "./status_row.js";
import { checkButtonView, freshCheckDialogHtml } from "./check_button.js";
import {
  CONFIRM_FOR,
  MODEL_DOWNLOAD_JOB,
  finishedText,
  galleryKey,
  latestRecords,
  rowDownloadView,
} from "./model_actions.js";
import {
  archiveDriveLabel,
  cardRows,
  civitaiVersionUrl,
  openMenuHtml,
  pillHtml,
  rowActionsHtml,
  shownAsking,
  typeLabel,
  updatesCardHtml,
} from "./updates_card.js";
import { forgetDeadPictures, showCardPicture, showRowThumb } from "./card_picture.js";
import { closeFileMenu, openFileMenu } from "./file_menu.js";
import { openLightbox } from "./lightbox.js";
import { CATEGORY_LABELS, NO_CATEGORY, galleryOnlyBases, matureNotice } from "./gallery_core.js";
import { archiveResult, checkDoneStatus } from "./check_results.js";
import { infoHtml, menuHtml, moreMenuItems, savedArchiveFolder, toolbarHtml, updateToolbar, wireToolbar } from "./panel_toolbar.js";
import { noteUsed, promptNodesOf } from "./prompt_target.js";
import { createScrollMemory, findScroller } from "./scroll_memory.js";
// The server refuses requests without this header (see request_guard.js).
import { guardHeaders } from "./request_guard.js";
import { SOURCE_COPY, chosenSourceUrl, sourceDialogHtml, sourceRowsHtml } from "./source_dialog.js";
import { NEW_MODEL_COPY, openNewModelBox } from "./new_model.js";
import { PANEL_CSS, TAB_ICON_CLASS } from "./panel_styles.js";

const TAB_ID = "warp-studio-updater";
const EXTENSION_NAME = "warpstudio.updater";
const TAB_ICON = `pi pi-refresh ${TAB_ICON_CLASS}`;
const MODEL_TYPES = ["checkpoint", "lora", "vae", "unet", "embedding"];
const PAGE_SIZES = [25, 50, 100];
const POLL_MS = 800;
const QUIET_RELOAD_MS = 3000;
const RETRY_MS = 5000;
const ETA_SMOOTHING = 0.25;

const GROUP_OPTIONS = [
  { value: "none", label: "Nothing" },
  { value: "type", label: "Model type" },
  { value: "baseFamily", label: "Base model" },
];

// The pill's progress ring: a circle of radius 8, and how long a result stays out.
const RING_LENGTH = 2 * Math.PI * 8;
const STATUS_FLASH_MS = 4000;

const VIEW_ICONS = {
  gallery: "pi-images",
  updates: "pi-sync",
  issues: "pi-exclamation-triangle",
  rename: "pi-pencil",
};

const GALLERY_ARRANGE_KEY = "warpstudio.gallery.arrange";
const GALLERY_GROUPS = [
  { value: "base", label: "Base" },
  { value: "category", label: "Category" },
  { value: "none", label: "None" },
];
const GALLERY_SORTS = [
  { value: "name", label: "Name" },
  { value: "newest", label: "Newest on disk" },
  { value: "downloads", label: "Most downloaded" },
  { value: "likes", label: "Most liked" },
  { value: "comments", label: "Most comments" },
];

/* The Gallery's Group by and Sort, remembered across reloads. */
function readGalleryArrange() {
  const fallback = { groupBy: "base", sort: "name" };
  try {
    const saved = JSON.parse(globalThis.localStorage?.getItem(GALLERY_ARRANGE_KEY) ?? "null");
    return {
      groupBy: GALLERY_GROUPS.some((o) => o.value === saved?.groupBy) ? saved.groupBy : fallback.groupBy,
      sort: GALLERY_SORTS.some((o) => o.value === saved?.sort) ? saved.sort : fallback.sort,
    };
  } catch {
    return fallback;
  }
}

function writeGalleryArrange(value) {
  try {
    globalThis.localStorage?.setItem(GALLERY_ARRANGE_KEY, JSON.stringify(value));
  } catch {
    // not remembered; the Gallery works the same
  }
}

const SORT_OPTIONS = [
  { value: "name", label: "Name A\u2013Z" },
  { value: "name-desc", label: "Name Z\u2013A" },
  { value: "latest-date-desc", label: "Newest release" },
  { value: "latest-date", label: "Oldest release" },
  { value: "behind", label: "Furthest behind" },
];

const state = {
  roots: {},
  rootsExpanded: false,
  currentJobId: null,
  startingJob: false,
  currentJobType: null,
  currentJobStatus: null,
  currentSummary: null,
  currentProgress: 0,
  currentTotal: 0,
  currentItemCount: 0,
  etaSecPerItem: null,
  etaLastSample: null,
  pollTimer: null,
  lastStatus: "",
  lastItemCount: -1,
  forceNextRecheck: false,
  cachedJobId: null,
  cacheFilesChanged: null,
  sidecarWarnings: [],
  treatSidecarsAsInstalled: null,

  checkJobId: null,
  checkSummary: null,
  archiveInfo: null,
  archiveError: "",
  // The archive folder the server kept (not the setting as typed): the ⋯ menu offers it.
  savedArchiveFolder: "",
  // Whether that folder answered when last asked; until asked, it is taken to.
  archiveOnline: true,
  // The releases whose file list Download is asking for (their dlKeys).
  fileListing: new Set(),
  cachedAt: null,
  scanSummary: null,
  resultItems: [],
  resultTotal: 0,
  resultOffset: 0,
  resultRequestSeq: 0,
  pageSize: PAGE_SIZES[0],
  pageOffset: 0,
  filterTypes: null,
  filterBases: null,
  showHidden: false,
  sortOrder: "name",
  groupBy: "type",
  thenBy: "baseFamily",
  matureMode: "show",
  matureHidden: 0,
  groups: [],
  collapsed: new Set(),
  startsMidPrimary: false,
  startsMidSecondary: false,
  lastRenderSignature: "",
  lastPageKey: "",
  lastQuietReloadAt: 0,
  downloadWatch: null,
  renderedEntries: null,
  freshPaths: new Set(),
  // The options of the Types and Bases menus, and the ones each view brings to them.
  facets: { modelTypes: [], baseModels: [] },
  checkFacets: {},
  renameFacets: {},
  galleryFacets: { modelTypes: [], baseModels: [], categories: [] },
  scopeTypes: [...MODEL_TYPES],
  forceRehash: false,
  refetchMetadata: false,
  // Errors stay on screen under the job bar; routine text is the job bar's label while a job runs.
  errorText: "",
  jobText: "",
  // The type of the job that ran last: a finished check shows its result on its button.
  lastJobType: null,
  checkFlashText: "",
  checkFlashUntil: 0,
  resultMode: "gallery",
  modeCounts: { updates: 0, issues: 0 },
  stopRequested: false,

  // The panel's elements (rootEl and those of PANEL_ELEMENTS) join these when it is drawn.
  progressOn: false,
  flashUntil: 0,
  flashTimer: null,
  settingsOpen: false,
  // One toolbar per tab: its element and its wiring.
  toolbarEls: {},
  toolbarWiring: {},
  settingsSyncTimer: null,
  // ComfyUI calls every setting's onChange as it registers, before setup().
  // Syncing then would post this install's stored values over the backend's
  // config (a fresh ComfyUI folder would erase the API key and custom paths),
  // so syncing stays off until the backend's values have been loaded.
  suspendSettingsSync: true,
  recoveringJob: false,
  startupLoading: false,

  currentMessage: "",
  // The Rename view keeps its rows and choices here, so they survive ComfyUI
  // rebuilding the tab each time it is opened.
  renameStore: createRenameStore(),
  renameView: null,
  // The Gallery view and whether it has loaded.
  galleryView: null,
  filterCategories: null, // the Gallery's ticked categories ("" is No category); null for all
  galleryLoaded: false,
  // The Gallery's search lasts the session; "Include downloadable" too, the arrangement is stored.
  galleryQuery: "",
  includeDownloadable: false,
  galleryArrange: readGalleryArrange(),
  // Civitai downloads, likes and comments by model id, for the stat sorts.
  modelStats: new Map(),
  // An "open the gallery" request that arrived while the panel was not drawn.
  pendingGallery: null,
  // Scroll offset per view, and the view whose pane is showing.
  scrollMemory: createScrollMemory(),
  shownMode: null,
  // Text encoders the backend can run, from /rename/status: the naming-model setting's options.
  namingModels: [],
  weakNamingModels: [],
  syncedLocalAI: "",
  syncedNamingModel: null,
  // True only after the user picks a naming model in the settings: until then
  // the panel never posts one, so it cannot overwrite the backend's choice.
  namingModelDirty: false,
  // Object URLs of previews read from local files, and path -> request. Kept
  // across re-renders of the list; revoked when the results' job changes.
  localPreviewUrls: new Set(),
  localPreviewCache: new Map(),
  localPreviewJobId: null,
  // Downloads and moves: the newest record per key (version:ID, move:…), and
  // whether the server can send a file to the Recycle Bin.
  downloads: new Map(),
  canTrash: false,
  newModelBox: null, // the Download a new model box, while it is open
  newModelStates: new Map(), // request id -> its state when last drawn
  // The row each Updates or Issues card shows, by card key, for the check it was
  // picked in. A card redrawn by a refresh comes back on that row.
  cardSelection: new Map(),
  cardSelectionJobId: null,
  // The running check's phase: "naming" once its releases are being named, else "".
  currentPhase: "",
};

app.registerExtension({
  name: EXTENSION_NAME,
  settings: settingDefinitions({ onChange: onSettingChanged, namingModelOptions }),
  async setup() {
    injectStyles();
    if (await hydrateSettingsFromBackend()) scheduleSettingsSync(true);
    // The naming-model setting lists the text encoders the backend found.
    getJson("/warp-studio/updater/rename/status")
      .then((status) => setNamingModels(status.namingModels, status.weakNamingModels))
      .catch(() => {});
    app.extensionManager.registerSidebarTab({
      id: TAB_ID,
      icon: TAB_ICON,
      title: "Studio",
      tooltip: "Your models: gallery, updates and renaming",
      type: "custom",
      render: renderTab,
    });
    window.addEventListener("warpstudio:open-gallery", (ev) => openGallery(ev?.detail));
    // Back from plugging in or waking the archive drive: the cards follow.
    window.addEventListener("focus", () => checkArchiveDrive());
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) checkArchiveDrive();
    });
    // Refresh Node Definitions dropped the shared library: a Gallery on screen
    // reads it again, so a LoRA added since shows up without a page reload.
    window.addEventListener("warpstudio:library-changed", () => {
      if (state.galleryLoaded) state.galleryView?.refresh().catch(() => {});
    });
  },
});

// The parts of the panel that change, by their name in `state` and their id.
const PANEL_ELEMENTS = {
  gearEl: "cu-gear",
  settingsEl: "cu-settings",
  rootsSummaryEl: "cu-roots-summary",
  rootsDetailsEl: "cu-roots",
  viewSwitchEl: "cu-view-switch",
  loadingBarEl: "cu-loading-bar",
  statusEl: "cu-status",
  galleryTabEl: "cu-gallery-tab",
  galleryPaneEl: "cu-gallery-pane",
  renameTabEl: "cu-rename-tab",
  renamePaneEl: "cu-rename-pane",
  updatesPaneEl: "cu-updates-pane",
  checkEl: "cu-check",
  moreEl: "cu-more",
  sidecarWarningsEl: "cu-sidecar-warnings",
  scanReportEl: "cu-scan-report",
  resultsEl: "cu-results",
  prevEl: "cu-prev",
  pageInfoEl: "cu-page",
  nextEl: "cu-next",
  jobBarEl: "cu-job-bar",
  progressWrapEl: "cu-progress-wrap",
  progressFillEl: "cu-progress-fill",
  jobTextEl: "cu-job-text",
  progressTextEl: "cu-progress-text",
  progressEtaEl: "cu-progress-eta",
  jobControlsEl: "cu-job-controls",
  pauseEl: "cu-pause",
  stopEl: "cu-stop",
};

function panelHtml() {
  return `
    <header class="cu-hero">
      <div class="cu-hero-title">Warp Studio</div>
      <button type="button" id="cu-gear" class="cu-gear" title="Settings" aria-label="Settings" aria-controls="cu-settings" aria-expanded="${state.settingsOpen}">⚙︎</button>
    </header>

    <section id="cu-settings" class="cu-card cu-settings-card"${state.settingsOpen ? "" : " hidden"}>
      <div class="cu-settings-body">
        <div class="cu-label">Model Scope</div>
        <div class="cu-row">${MODEL_TYPES.map((t) => `<label class="cu-chip" title="Include ${t} in jobs"><input type="checkbox" data-type="${t}"${state.scopeTypes.includes(t) ? " checked" : ""}><span>${typeLabel(t)}</span></label>`).join("")}</div>
        <div class="cu-label">Options</div>
        <label class="cu-option">
          <input id="cu-rehash" type="checkbox"${state.forceRehash ? " checked" : ""}>
          <span>Force rehash</span>
          <span class="cu-info-trigger cu-tooltip" data-tooltip="Re-identify every model by recomputing its SHA256 hash. Use this after manually replacing model files — the cache won't know the file changed otherwise.">ⓘ</span>
        </label>
        <label class="cu-option">
          <input id="cu-refetch" type="checkbox"${state.refetchMetadata ? " checked" : ""}>
          <span>Refetch metadata that already exists</span>
          <span class="cu-info-trigger cu-tooltip" data-tooltip="Makes Fetch Missing Metadata re-pull info from Civitai for models that already have a .civitai.info file, instead of skipping them. Uses sidecar version IDs, so no re-hashing.">ⓘ</span>
        </label>
        <div class="cu-divider"></div>
        <div class="cu-head">
          <div class="cu-label">Model folders</div>
          <button id="cu-roots-toggle" class="cu-text-btn">Show</button>
        </div>
        <div id="cu-roots-summary" class="cu-roots-sum"></div>
        <div id="cu-roots" class="cu-roots" style="display:none"></div>
      </div>
    </section>

    <section class="cu-card">
      <div id="cu-view-switch" class="cu-view-switch" role="tablist" aria-label="Results view"></div>
      <div id="cu-loading-bar" class="cu-loading-bar" aria-hidden="true"></div>
      <div id="cu-status" class="cu-status" role="alert"></div>
      <div id="cu-gallery-tab">
        <div id="cu-tb-gallery" data-tb-tab="gallery"></div>
        <div id="cu-gallery-pane"></div>
      </div>
      <div id="cu-rename-tab" style="display:none">
        <div id="cu-tb-rename" data-tb-tab="rename"></div>
        <div id="cu-rename-pane"></div>
      </div>
      <div id="cu-updates-pane">
        <div id="cu-tb-updates" data-tb-tab="updates"></div>
        <div class="cu-action-bar">
          <button id="cu-check" class="cu-btn cu-btn-primary cu-tooltip cu-check-btn" data-tooltip="Scan local files and compare with Civitai to check for newer versions."><svg class="cu-check-ring" viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7"></circle></svg><span class="cu-check-label">Check for Updates</span></button>
          <div class="cu-more">
            <button id="cu-more" type="button" class="cu-btn cu-btn-ghost" aria-label="More" title="More" aria-haspopup="true" aria-expanded="false"><i class="pi pi-ellipsis-h" aria-hidden="true"></i></button>
            <div id="cu-more-menu" class="cu-tb-menu cu-more-menu" hidden></div>
          </div>
        </div>
        <div id="cu-sidecar-warnings" class="cu-sidecar-warnings"></div>
        <div id="cu-scan-report" class="cu-scan-report"></div>
        <div id="cu-results" class="cu-results"></div>
        <div class="cu-pagination">
          <button id="cu-prev" class="cu-page-btn" disabled title="Previous page">&lsaquo;</button>
          <span id="cu-page" class="cu-page-info">1 / 1</span>
          <button id="cu-next" class="cu-page-btn" disabled title="Next page">&rsaquo;</button>
        </div>
      </div>
    </section>
    <div class="cu-dock">
      <div id="cu-job-bar" class="cu-job-bar is-hidden" role="status">
        <svg id="cu-progress-wrap" class="cu-ring is-off" viewBox="0 0 20 20" aria-hidden="true">
          <circle class="cu-ring-track" cx="10" cy="10" r="8"></circle>
          <circle id="cu-progress-fill" class="cu-ring-fill" cx="10" cy="10" r="8"></circle>
        </svg>
        <span id="cu-job-text" class="cu-job-text"></span>
        <span id="cu-progress-text" class="cu-progress-pct"></span>
        <span id="cu-progress-eta" class="cu-progress-eta"></span>
        <div id="cu-job-controls" class="cu-job-controls is-off">
          <button id="cu-pause" type="button" class="cu-icon-btn" title="Pause" aria-label="Pause"><i class="pi pi-pause" aria-hidden="true"></i></button>
          <button id="cu-stop" type="button" class="cu-icon-btn cu-pill-stop" title="Stop the job" aria-label="Stop the job"><i class="pi pi-stop-circle" aria-hidden="true"></i></button>
        </div>
        <button id="cu-dismiss" type="button" class="cu-icon-btn is-off" title="Dismiss" aria-label="Dismiss"><i class="pi pi-times" aria-hidden="true"></i></button>
      </div>
    </div>
  `;
}

function renderTab(el) {
  el.innerHTML = "";
  const root = document.createElement("div");
  root.className = "cu-root";
  root.innerHTML = panelHtml();

  state.rootEl = root;
  for (const [name, id] of Object.entries(PANEL_ELEMENTS)) state[name] = root.querySelector(`#${id}`);
  state.renameView = renderRenameView(state.renamePaneEl, {
    store: state.renameStore,
    getJson,
    postJson,
    escapeHtml,
    startJob: startPanelJob,
    activeJob: () => (state.currentJobId ? { jobId: state.currentJobId, type: state.currentJobType, status: state.currentJobStatus } : null),
    setStatus,
    adoptNamingModel,
    setNamingModels,
    reloadResults: reloadCheckResults,
    matureMode: () => state.matureMode,
    openPreview,
    copyOrReveal,
    copyPathTitle,
    filter: sharedFilter,
    onFacets: onRenameFacets,
    onCount: renderViewSwitch,
    setLoading,
  });
  state.galleryLoaded = false;
  state.galleryView = renderGalleryView(state.galleryPaneEl, {
    escapeHtml,
    filter: sharedFilter,
    onFacets: onGalleryFacets,
    onCount: () => {
      renderViewSwitch();
      renderToolbars(); // "Filter · n" follows the downloadable count
    },
    app,
    query: () => state.galleryQuery,
    arrange: () => state.galleryArrange,
    stats: () => state.modelStats,
    categories: () => state.filterCategories,
    includeDownloadable: () => state.includeDownloadable,
    matureMode: () => state.matureMode,
    downloads: () => state.downloads,
    canTrash: () => state.canTrash,
    onDownload: (name) => startDownload({ source: "gallery", name }, galleryKey(name)),
    onStop: stopDownload,
    onDelete: deleteModel,
    onSource: (name, kind) => openSourceDialog({ name, kind }, name),
  });
  bindEvents(root);
  setupToolbars();
  paintStatus();
  renderRoots();
  renderSidecarWarnings();
  renderScanReport();
  renderFilters();
  renderResults();
  updateControlButtons();
  el.appendChild(root);
  // The panel is on screen: whether the archive drive answers decides what its cards offer.
  checkArchiveDrive();
  const pending = state.pendingGallery;
  state.pendingGallery = null;
  if (pending) state.resultMode = "gallery";
  applyResultMode();
  if (pending) openedGallery(pending);
  // The saved dry run loads in the background, so the Rename tab shows its count.
  if (state.resultMode !== "rename") state.renameView.refresh().catch(() => {});

  if (!state.currentJobId && !state.checkJobId) loadCachedResults();
  // A reloaded panel finds a running download job and paints every card's state.
  loadDownloads()
    .then((jobId) => {
      if (jobId && !state.currentJobId) {
        attachToRunningJob({ jobId, type: MODEL_DOWNLOAD_JOB, status: "running" });
      }
      paintDownloads();
    })
    .catch(() => {});
}

/* After the renamer moved files: the check results (patched to the new paths on
   the server) are fetched again, so no row shows a file under its old name. */
async function reloadCheckResults() {
  if (state.currentJobId) return;
  if (state.checkJobId) await loadResultPage(true);
  else await loadCachedResults();
}

async function loadCachedResults() {
  // /last-check walks every model root and can take seconds. A job started
  // meanwhile owns the results view; binding to the cached record after that
  // would pin the list to the previous check's results for the whole run.
  // A download job does not: it leaves the last check on screen.
  const superseded = () =>
    Boolean((state.currentJobId && state.currentJobType !== MODEL_DOWNLOAD_JOB) || state.checkJobId);
  // Until the last check is back, the list shows that it is loading, not that it is empty.
  state.startupLoading = true;
  setLoading("startup", true);
  renderResults();
  try {
    // Reconnect to any job that is still running server-side (scan or
    // check) so a page reload keeps progress and the pause/stop controls.
    const { job } = await getJson("/warp-studio/updater/jobs/active").catch(() => ({}));
    if (superseded()) return;
    if (job) {
      attachToRunningJob(job);
      // A download job leaves the last check on screen; any other job owns the view.
      if (job.type !== MODEL_DOWNLOAD_JOB) return;
    }

    const resp = await getJson("/warp-studio/updater/last-check");
    if (superseded()) return;
    state.sidecarWarnings = resp.sidecarWarnings || [];
    renderSidecarWarnings();
    if (!resp.data) {
      if (resp.cacheInvalid) {
        setStatus("Cached results are from an older format. Run Check for Updates again.", "error");
      }
      return;
    }

    // A job already attached that is not a check (a download) is not this record's check.
    const otherJobAttached = Boolean(state.currentJobId && state.currentJobType !== "check-updates");
    if (resp.data.inProgress && !otherJobAttached) {
      // The active-job request failed but a check is still running: attach
      // to it through the id the last-check endpoint reports.
      const { jobId, itemCount } = resp.data;
      attachToRunningJob({ jobId, itemCount, type: "check-updates" });
      return;
    }

    takeLastCheck(resp.data);
    await loadResultPage(true);
  } catch {
    // cache load is best-effort
  } finally {
    state.startupLoading = false;
    setLoading("startup", false);
    // No forced redraw: cards already drawn stay, so their entry animation
    // plays out. The loading note cleared the signature itself, so it is
    // still replaced.
    renderResults();
  }
}

/* The server's record of the last check becomes the one the lists show. */
function takeLastCheck(record) {
  state.cachedJobId = record.jobId;
  state.checkJobId = record.jobId;
  state.checkSummary = record.summary || null;
  state.archiveInfo = record.archive || null;
  state.archiveError = "";
  state.cachedAt = record.checkedAt || null;
  state.cacheFilesChanged = record.filesChanged ? { added: record.filesAdded, removed: record.filesRemoved } : null;
  renderCacheInfo();
  state.pageOffset = 0;
}

function attachToRunningJob(job) {
  state.currentJobId = job.jobId;
  state.currentJobType = job.type;
  state.currentJobStatus = job.status || "running";
  state.currentPhase = String(job.phase || "");
  state.currentProgress = job.progress || 0;
  state.currentTotal = job.total || 0;
  state.currentItemCount = job.itemCount || 0;
  if (job.type === "check-updates") state.checkJobId = job.jobId;
  updateProgress(state.currentProgress, state.currentTotal, true);
  updateControlButtons();
  setStatus(`Reconnected \u2014 ${job.message || "running"}`);
  pollJob(job.jobId);
}

function clearCurrentJob() {
  if (state.currentJobType) state.lastJobType = state.currentJobType;
  state.currentJobId = null;
  state.currentJobType = null;
  state.currentJobStatus = null;
  state.currentPhase = "";
  state.currentSummary = null;
  state.currentProgress = 0;
  state.currentTotal = 0;
  state.currentItemCount = 0;
  state.stopRequested = false;
}

function isLostJobError(error) {
  return /job not found/i.test(String(error?.message || ""));
}

/* The server no longer knows the job the panel is showing: ComfyUI was
   restarted, or the record was pruned. Without this the panel keeps asking
   for a dead id and every request fails until the page is reloaded. Drop
   the stale ids and fall back to the on-disk cache, as a fresh load would. */
async function recoverFromLostJob() {
  if (state.recoveringJob) return;
  state.recoveringJob = true;
  try {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
    clearCurrentJob();
    resetEta();
    state.checkJobId = null;
    state.cachedJobId = null;
    state.checkSummary = null;
    state.cachedAt = null;
    state.cacheFilesChanged = null;
    clearResults();
    state.pageOffset = 0;
    updateProgress(0, 0, false);
    updateControlButtons();
    renderResults();
    setStatus("The server was restarted \u2014 reloading the last saved results.", "error");
    // A dry run the panel was following is gone too: unlock the Rename view.
    state.renameView?.refresh();
    await loadCachedResults();
  } finally {
    state.recoveringJob = false;
  }
}

const SCAN_TOOLTIP =
  "Download missing .civitai.info sidecars and preview images. Files Civitai can't serve are looked up on the sources set under Preview Fallback in the settings. Files that already have metadata and a preview are skipped, and nothing is compared for updates.";

function moreMenuHtml() {
  const items = moreMenuItems({ archiveFolder: state.savedArchiveFolder, busy: Boolean(state.currentJobId) });
  const buttons = items.map(({ key, label, disabled }) => {
    const title = key === "scan" ? ` title="${escapeHtml(SCAN_TOOLTIP)}"` : "";
    return `<button type="button" class="cu-more-item" data-more="${key}"${title}${disabled ? " disabled" : ""}>${escapeHtml(label)}</button>`;
  });
  return `<div class="cu-filter-panel cu-more-panel">${buttons.join("")}</div>`;
}

/* The ⋯ menu next to Check for Updates. It is filled each time it opens, so
   the items follow the archive folder setting and whether a job is running. */
function bindMoreMenu(root) {
  const button = state.moreEl;
  const menu = root.querySelector("#cu-more-menu");
  const doc = root.ownerDocument;
  const close = (refocus) => {
    menu.hidden = true;
    button.setAttribute("aria-expanded", "false");
    if (refocus) button.focus();
  };
  button.addEventListener("click", () => {
    // While a check runs, this square is its Stop.
    if (isChecking()) {
      close(false);
      stopCurrentJob();
    } else if (menu.hidden) {
      menu.innerHTML = moreMenuHtml();
      menu.hidden = false;
      button.setAttribute("aria-expanded", "true");
    } else {
      close(false);
    }
  });
  menu.addEventListener("click", (event) => {
    const item = event.target.closest("[data-more]");
    if (!item || item.disabled) return;
    close(true);
    if (item.dataset.more === "scan") startJob("/warp-studio/updater/jobs/scan", "scan");
    else startJob("/warp-studio/updater/jobs/check-updates", "check-updates", { includeArchive: true });
  });
  const onDocClick = (event) => {
    if (!root.isConnected) return doc.removeEventListener("click", onDocClick);
    if (!menu.hidden && !event.target.closest("#cu-more, #cu-more-menu")) close(false);
  };
  const onKey = (event) => {
    if (!root.isConnected) return doc.removeEventListener("keydown", onKey);
    if (event.key === "Escape" && !menu.hidden) close(true);
  };
  doc.addEventListener("click", onDocClick);
  doc.addEventListener("keydown", onKey);
}

function bindEvents(root) {
  // While a check runs the button is its progress; Stop is the square beside it.
  state.checkEl.addEventListener("click", () => {
    if (!isChecking()) startJob("/warp-studio/updater/jobs/check-updates", "check-updates");
  });
  bindMoreMenu(root);
  state.pauseEl.addEventListener("click", togglePauseResume);
  state.stopEl.addEventListener("click", stopCurrentJob);
  root.querySelector("#cu-dismiss").addEventListener("click", clearError);
  bindRowHover(root);
  root.querySelector("#cu-roots-toggle").addEventListener("click", () => {
    state.rootsExpanded = !state.rootsExpanded;
    renderRoots();
  });
  root.addEventListener("change", onPanelChange);
  state.prevEl.addEventListener("click", () => turnPage(-1));
  state.nextEl.addEventListener("click", () => turnPage(1));
  root.addEventListener("click", (ev) => {
    if (!(ev.target instanceof HTMLElement)) return;
    for (const [selector, press] of PRESSES) {
      const pressed = ev.target.closest(selector);
      if (pressed) return press(pressed, ev);
    }
  });
}

/* Hovering, focusing or clicking a version row shows that version on its card.
   Hovering a row shows its version once the pointer rests on it: passing over rows on
   the way to the picture's ↗ leaves the version shown alone. A click or focus shows it at once. */
function bindRowHover(root) {
  let hoverTimer = 0;
  let hoverRow = null;
  const onRowPointed = (ev) => {
    const row = ev.target.closest(".cu-u-row");
    const hover = ev.type === "mouseover";
    if (hover && row && row === hoverRow) return;
    clearTimeout(hoverTimer);
    hoverRow = null;
    if (!row) return;
    if (!hover) {
      selectRow(row);
      return;
    }
    hoverRow = row;
    hoverTimer = setTimeout(() => {
      hoverRow = null;
      if (row.isConnected) selectRow(row);
    }, HOVER_SELECT_MS);
  };
  root.addEventListener("mouseover", onRowPointed);
  root.addEventListener("focusin", onRowPointed);
  root.addEventListener("click", onRowPointed);
}

/* A checkbox or a choice of the panel. ComfyUI rebuilds the tab each time it is opened, so
   the job options are kept in state rather than read back from the checkboxes. */
function onPanelChange({ target }) {
  if (!(target instanceof HTMLInputElement)) return;
  // A choice in a toolbar menu (Filter, Sort).
  const menu = target.closest("[data-tb-menu]");
  if (menu) {
    onToolbarChange(menu.closest("[data-tb-tab]").dataset.tbTab, target);
  } else if (target.dataset.type) {
    const { type } = target.dataset;
    state.scopeTypes = MODEL_TYPES.filter((t) => (t === type ? target.checked : state.scopeTypes.includes(t)));
  } else if (target.id === "cu-rehash") {
    state.forceRehash = target.checked;
  } else if (target.id === "cu-refetch") {
    state.refetchMetadata = target.checked;
  }
}

async function turnPage(step) {
  const offset = state.pageOffset + step * state.pageSize;
  if (step < 0 ? state.pageOffset <= 0 : offset >= state.resultTotal) return;
  state.pageOffset = Math.max(0, offset);
  await loadResultPage(true);
}

// What a press in the panel does, by what was pressed. The first that matches takes it.
const PRESSES = [
  // The picture's open menu on an Updates or Issues card.
  ["[data-u-open]", toggleCardMenu],
  ["[data-u-reveal]", onRevealPressed],
  ["[data-u-source]", onSourcePressed],
  // The link opens the page itself; the menu has done its job.
  ["[data-u-civitai]", leaveCardMenu],
  ["#cu-gear", toggleSettings],
  ["[data-tb-all], [data-tb-none]", onToolbarSelectAll],
  ["[data-tb-act]", onToolbarAction],
  ["[data-view]", onViewPressed],
  // A button that waits for the archive drive: pressing it asks whether the drive is back.
  [".cu-u-acts [data-offline]", checkArchiveDrive],
  [".cu-u-acts :is([data-dl-action], [data-hide-action], [data-row-action])", onRowButton],
  ["[data-group-key]", onBandPressed],
];

async function onRevealPressed(button) {
  if (button.getAttribute("aria-disabled") === "true") return;
  leaveCardMenu();
  await revealCardFile(button.dataset.path);
}

async function onSourcePressed(button) {
  closeCardMenu();
  const { path } = button.dataset;
  if (state.checkJobId) await openSourceDialog({ jobId: state.checkJobId, path }, path);
}

async function onViewPressed(tab) {
  const mode = tab.dataset.view;
  if (mode === state.resultMode) return;
  state.resultMode = mode;
  applyResultMode();
  if (mode === "rename" || mode === "gallery") return;
  // The filters stay: they serve every view.
  state.pageOffset = 0;
  await loadResultPage(true);
  restoreScroll(mode);
}

/* A version row's two buttons: what they act on is the row's slot. */
async function onRowButton(button, ev) {
  const acts = button.closest(".cu-u-acts");
  const slot = parseSlot(acts);
  const { dlAction, hideAction, rowAction, requestId } = button.dataset;
  if (dlAction === "stop") {
    await stopDownload(requestId);
  } else if (dlAction === "download") {
    await onReleaseDownload(acts, slot);
  } else if (hideAction) {
    if (!slot.modelId || !slot.versionId) return;
    await toggleArchivedUpdate(slot.modelId, slot.versionId, hideAction === "show");
  } else if (rowAction === "delete") {
    await onRowDelete(slot.path, ev.detail);
  } else if (slot.path) {
    // Archive or Unarchive.
    await startMove({ jobId: state.checkJobId, path: slot.path, to: rowAction === "archive" ? "archive" : "drive" }, slot.dlKey);
  }
}

/* A band's head: folds the band away, or opens it again. */
async function onBandPressed(head) {
  const key = head.dataset.groupKey;
  if (!state.collapsed.delete(key)) state.collapsed.add(key);
  state.pageOffset = 0;
  await loadResultPage(true);
}

/* A box over the page. Inside the panel's root, so it takes the panel's colours; a click
   beside it closes it. */
function addDialog(className, label, html) {
  const dialog = document.createElement("dialog");
  dialog.className = className;
  dialog.setAttribute("aria-label", label);
  dialog.innerHTML = html;
  state.rootEl.appendChild(dialog);
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close();
  });
  dialog.addEventListener("close", () => dialog.remove());
  return dialog;
}

/* Choose source…: the listings that hold this very file, found by its hash on
   Civitai and Hugging Face, or a pasted link. The server checks the choice holds
   the file before it writes the info file; the card is then checked again. */
/* target: { jobId, path } for a checked file, or { name, kind } for a Gallery card. */
async function openSourceDialog(target, label) {
  if (!label) return;
  const name = label.split(/[\\/]/).pop() || label;
  const dialog = addDialog("cu-dialog cu-src-dialog", SOURCE_COPY.title, sourceDialogHtml(name, escapeHtml));
  const note = dialog.querySelector("[data-src-note]");
  const use = dialog.querySelector("[data-src-use]");
  dialog.querySelector("form").addEventListener("submit", async (event) => {
    if (event.submitter?.value !== "use") return;
    event.preventDefault();
    const pasted = dialog.querySelector("[data-src-url]").value;
    const picked = dialog.querySelector('input[name="cu-src"]:checked');
    const url = chosenSourceUrl(pasted, picked?.value);
    if (!url) {
      note.textContent = SOURCE_COPY.pick;
      return;
    }
    use.disabled = true;
    note.textContent = SOURCE_COPY.linking;
    try {
      const answer = await postJson("/warp-studio/updater/sources/link", { ...target, url });
      dialog.close();
      // The preview on disk may be the new listing's now.
      if (target.path) state.localPreviewCache.delete(target.path);
      setStatus(SOURCE_COPY.done(answer?.item?.modelName || url));
      await refreshAfterAction();
    } catch (error) {
      note.textContent = error?.message || String(error);
      use.disabled = false;
    }
  });
  dialog.showModal();
  use.disabled = true;
  try {
    const { matches = [] } = await postJson("/warp-studio/updater/sources/find", target);
    dialog.querySelector("[data-src-list]").innerHTML = sourceRowsHtml(matches, escapeHtml);
    note.textContent = matches.length ? SOURCE_COPY.found : SOURCE_COPY.none;
  } catch (error) {
    note.textContent = error?.message || String(error);
  }
  use.disabled = false;
}

/* Download a new model: the box a pasted Civitai link opens (new_model.js). One at a time. */
function openNewModel() {
  if (!state.rootEl || state.newModelBox?.isOpen() || typeof HTMLDialogElement === "undefined") return;
  const box = openNewModelBox(state.rootEl, {
    escapeHtml,
    postJson,
    queue: async (payload) => {
      const data = await postJson("/warp-studio/updater/downloads", payload);
      takeRequest(data, `version:${payload.versionId}`, "Downloading\u2026");
    },
    stop: stopDownload,
    show: showInUpdates,
    records: () => [...state.downloads.values()],
    mature: () => state.matureMode,
    hasKey: () => Boolean(String(getSetting(SETTINGS.apiKey, "") || "").trim()),
    formatDate: shortDate,
    watchQueue: (listener) => {
      // ComfyUI tells this with every job that is queued, starts or ends.
      const heard = ({ detail }) => {
        const jobs = detail?.exec_info?.queue_remaining;
        if (Number.isFinite(jobs)) listener(jobs);
      };
      api.addEventListener("status", heard);
      return () => api.removeEventListener("status", heard);
    },
    onClose: () => {
      // The close event comes a moment late: another box may be open by then.
      if (state.newModelBox === box) state.newModelBox = null;
    },
  });
  state.newModelBox = box;
  // Downloads another window of ComfyUI asked for are listed too.
  loadDownloads().then(paintDownloads, () => {});
}

/* A new model has no card to show its failure: the status line says it. */
function tellNewModels() {
  for (const record of state.downloads.values()) {
    if (record.source !== "new") continue;
    const was = state.newModelStates.get(record.id);
    state.newModelStates.set(record.id, record.state);
    if (was === "error" || record.state !== "error" || was === undefined) continue;
    setStatus(`Could not download ${record.fileName || record.name}: ${record.error}`, "error");
  }
}

/* Show in Updates, from the new-model box: a model's card, on whichever page it is. A folded
   band or a filter that hides it gives way, in that order. */
async function showInUpdates(modelId) {
  const find = String(modelId);
  state.resultMode = "updates";
  applyResultMode();
  const found = () => state.resultItems.find((item) => String(item.modelId) === find && !item.helperFile);
  // A refresh may take the first answer's place.
  if (!(await loadResultPage(true, { find })) && !(await loadResultPage(true, { find }))) return;
  if (!found() && state.collapsed.size) {
    state.collapsed.clear();
    await loadResultPage(true, { find });
  }
  // Nothing ticked sends no filter either, so the ticks are asked, not filterParams().
  const allTicked = selectsAll(state.filterTypes, state.facets.modelTypes) && selectsAll(state.filterBases, state.facets.baseModels);
  if (!found() && !allTicked) {
    state.filterTypes = [...state.facets.modelTypes];
    state.filterBases = [...state.facets.baseModels];
    await onFiltersChanged({ find });
  }
  if (state.resultMode !== "updates") return;
  const item = found();
  if (!item) {
    setStatus(state.matureMode === "hide"
      ? "Its card is hidden: Mature content is set to Hide."
      : "It has no card in Updates since the last check.", "error");
    return;
  }
  requestAnimationFrame(() => {
    const card = [...state.resultsEl.querySelectorAll(".cu-u-card")].find((el) => el.dataset.cardKey === cardKey(item));
    const scroller = card && findScroller(card, getComputedStyle);
    if (!scroller) return;
    const box = card.getBoundingClientRect();
    scroller.scrollTop += box.top - scroller.getBoundingClientRect().top - Math.max(0, (scroller.clientHeight - box.height) / 2);
    card.tabIndex = -1;
    card.focus({ preventScroll: true });
    card.classList.add("cu-found");
    card.addEventListener("animationend", () => card.classList.remove("cu-found"), { once: true });
  });
}

/* Check for Updates while the saved results are fresh asks first, in a box over
   the page: true to check again. Escape or a click beside it keeps the results. */
function confirmFreshCheck() {
  const dialog = addDialog("cu-dialog", "Check again?", freshCheckDialogHtml(timeAgo(state.cachedAt), escapeHtml));
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "check"));
    dialog.showModal();
    dialog.querySelector('[value="check"]').focus();
  });
}

const isChecking = () => Boolean(state.currentJobId) && state.currentJobType === "check-updates";

/* The Check for Updates button: the check's progress while one runs, then its
   result for a few seconds. The ⋯ square beside it is Stop meanwhile. */
function paintCheckButton() {
  const button = state.checkEl;
  if (!button) return;
  const checking = isChecking();
  const view = checkButtonView({
    checking,
    status: state.currentJobStatus,
    progress: state.currentProgress,
    total: state.currentTotal,
    flashText: Date.now() < state.checkFlashUntil ? state.checkFlashText : "",
    phase: state.currentPhase,
  });
  const label = button.querySelector(".cu-check-label");
  if (label && label.textContent !== view.label) label.textContent = view.label;
  button.classList.toggle("is-checking", view.busy);
  button.classList.toggle("is-spin", view.spin);
  button.style.setProperty("--cu-check-fill", `${Math.round((view.fill ?? 0) * 1000) / 10}%`);
  button.setAttribute("aria-disabled", String(view.busy));
  const more = state.moreEl;
  if (more) {
    const glyph = checking ? "pi-stop" : "pi-ellipsis-h";
    if (!more.querySelector(`.${glyph}`)) more.innerHTML = `<i class="pi ${glyph}" aria-hidden="true"></i>`;
    const text = checking ? "Stop the check" : "More";
    more.title = text;
    more.setAttribute("aria-label", text);
    if (checking) more.removeAttribute("aria-haspopup");
    else more.setAttribute("aria-haspopup", "true");
  }
}

/* The ⚙ button: the settings open and close above the tabs. */
function toggleSettings() {
  state.settingsOpen = !state.settingsOpen;
  if (state.settingsEl) state.settingsEl.hidden = !state.settingsOpen;
  state.gearEl?.setAttribute("aria-expanded", String(state.settingsOpen));
}

/* ---- Toolbars: one for the Gallery, one shared by Updates and Issues, one for Rename ---- */

const TOOLBAR_TABS = ["gallery", "updates", "rename"];

// Filters that narrow what a tab shows. Types and Bases are one selection for every tab.
function isNarrowed(selection, options) {
  return options.length > 0 && Array.isArray(selection) && !selectsAll(selection, options);
}

function filterCount(tab) {
  let count = 0;
  // The Gallery shows LoRAs, models and embeddings alike: Types only narrow the other tabs.
  if (tab !== "gallery" && isNarrowed(state.filterTypes, state.facets.modelTypes)) count += 1;
  if (isNarrowed(state.filterBases, state.facets.baseModels)) count += 1;
  if (tab === "updates" && state.showHidden) count += 1;
  if (tab === "gallery" && state.includeDownloadable && downloadableCount() > 0) count += 1;
  if (tab === "gallery" && state.filterCategories !== null) count += 1;
  return count;
}

const downloadableCount = () => state.galleryView?.downloadableCount?.() || 0;

function sortLabel(tab) {
  if (tab === "gallery") {
    return GALLERY_SORTS.find((o) => o.value === state.galleryArrange.sort)?.label || "Name";
  }
  if (tab === "rename") return null;
  return SORT_OPTIONS.find((o) => o.value === state.sortOrder)?.label || "Name";
}

function toolbarProps(tab) {
  return {
    query: tab === "gallery" ? state.galleryQuery : "",
    filtered: filterCount(tab),
    sortLabel: sortLabel(tab),
    info: tab === "updates",
    add: tab === "rename" ? "" : NEW_MODEL_COPY.button,
    search: tab === "gallery",
  };
}

/* Draws each tab's toolbar once; later changes patch its labels in place
   (renderToolbars), so typing in the search field never rebuilds anything. */
function setupToolbars() {
  for (const wiring of Object.values(state.toolbarWiring)) wiring.destroy();
  state.toolbarWiring = {};
  for (const tab of TOOLBAR_TABS) {
    const root = state.rootEl?.querySelector(`#cu-tb-${tab}`);
    if (!root) continue;
    state.toolbarEls[tab] = root;
    root.innerHTML = toolbarHtml(toolbarProps(tab), escapeHtml);
    state.toolbarWiring[tab] = wireToolbar(root, {
      onQuery: (value) => onToolbarQuery(tab, value),
      onOpen: (name) => fillToolbarMenu(tab, name),
      onAdd: openNewModel,
    });
  }
}

function renderToolbars() {
  for (const tab of TOOLBAR_TABS) {
    const root = state.toolbarEls[tab];
    if (root) updateToolbar(root, toolbarProps(tab), escapeHtml);
  }
  refreshOpenMenus();
}

function onToolbarQuery(tab, value) {
  if (tab !== "gallery") return;
  state.galleryQuery = String(value || "").trim();
  state.galleryView?.setQuery(state.galleryQuery);
  renderToolbars();
}

/* The Filter menu's lists of ticks: what each lists, what is ticked, and taking new ticks. */
const TICK_LISTS = {
  types: {
    title: "Types",
    all: () => state.facets.modelTypes,
    label: typeLabel,
    ticked: () => state.filterTypes || [],
    take: (ticked) => { state.filterTypes = ticked; },
  },
  bases: {
    title: "Bases",
    all: () => state.facets.baseModels,
    label: (base) => base,
    ticked: () => state.filterBases || [],
    take: (ticked) => { state.filterBases = ticked; },
  },
  // The Gallery's categories: those its models have, and "", No category.
  categories: {
    title: "Categories",
    all: () => state.galleryFacets.categories,
    label: (category) => (category ? CATEGORY_LABELS[category] : NO_CATEGORY),
    ticked: () => state.filterCategories ?? state.galleryFacets.categories,
    // Ticking every one is the same as no filter.
    take: (ticked) => {
      const all = state.galleryFacets.categories;
      state.filterCategories = all.every((value) => ticked.includes(value)) ? null : ticked;
    },
  },
};

function tickSection(key) {
  const { title, all, label, ticked } = TICK_LISTS[key];
  const on = ticked();
  const options = all().map((value) => ({ value, label: label(value), checked: on.includes(value) }));
  return { kind: "checks", key, title, options, actions: true };
}

function filterSections(tab) {
  if (tab === "gallery") {
    const sections = [tickSection("bases")];
    if (state.galleryFacets.categories.length > 0) sections.push(tickSection("categories"));
    if (downloadableCount() > 0) {
      sections.push({ kind: "toggle", key: "includeDownloadable", label: "Include downloadable", checked: state.includeDownloadable });
    }
    return sections;
  }
  const sections = [tickSection("types"), tickSection("bases")];
  if (tab === "updates") sections.push({ kind: "toggle", key: "showHidden", label: "Show hidden", checked: state.showHidden });
  return sections;
}

function sortSections(tab) {
  const choice = (key, title, options, value) => ({ kind: "choice", key, title, options, value });
  if (tab === "gallery") {
    return [
      choice("groupBy", "Group by", GALLERY_GROUPS, state.galleryArrange.groupBy),
      choice("sort", "Sort", GALLERY_SORTS, state.galleryArrange.sort),
    ];
  }
  const sections = [choice("groupBy", "Group", GROUP_OPTIONS, state.groupBy)];
  if (state.groupBy !== "none") {
    // The same grouping twice means nothing, so the first choice is not offered again.
    sections.push(choice("thenBy", "Then", GROUP_OPTIONS.filter((o) => o.value !== state.groupBy), state.thenBy));
  }
  sections.push(choice("sort", "Sort", SORT_OPTIONS, state.sortOrder));
  const sizes = PAGE_SIZES.map((size) => ({ value: String(size), label: String(size) }));
  sections.push(choice("pageSize", "Per page", sizes, String(state.pageSize)));
  return sections;
}

/* What the ⓘ popover says: when the last check ran, what it found, whether files changed. */
function infoLines() {
  if (state.startupLoading && !state.cachedAt) return ["Loading the last check…"];
  if (!state.checkJobId) return ["No update check has run yet."];
  const lines = [];
  if (state.cachedAt) lines.push(`Last checked ${timeAgo(state.cachedAt)}`);
  if (state.checkSummary) {
    lines.push(summaryLine(state.checkSummary));
  } else if (state.currentJobType === "check-updates") {
    lines.push(state.resultItems.length
      ? "Check in progress — previous results are shown until each model is re-checked."
      : "Check in progress…");
  }
  // An archive that could not be checked keeps its last results: both are said.
  if (state.archiveError) lines.push(state.archiveError);
  if (state.archiveInfo?.checkedAt) {
    const found = state.archiveInfo.withUpdates || 0;
    lines.push(`Archive checked ${timeAgo(state.archiveInfo.checkedAt)} · ${found} with new versions`);
  }
  const dirty = state.cacheFilesChanged;
  if (dirty) {
    const parts = [];
    if (typeof dirty === "object") {
      if (dirty.added) parts.push(`${dirty.added} added`);
      if (dirty.removed) parts.push(`${dirty.removed} removed`);
    }
    lines.push(parts.length ? `Changes detected (${parts.join(", ")})` : "Changes detected");
  }
  return lines;
}

/* A check that included the archive reports how it went in its summary (see
   archiveResult). A plain check says nothing new, so the last result stays. */
function takeArchiveResult(summary) {
  const next = archiveResult(summary, { info: state.archiveInfo, error: state.archiveError });
  state.archiveInfo = next.info;
  state.archiveError = next.error;
}

function infoPopoverHtml() {
  const action = state.checkJobId && !state.startupLoading
    ? { label: "Check again", key: "recheck", disabled: Boolean(state.currentJobId) }
    : null;
  return infoHtml(infoLines(), action, escapeHtml);
}

/* Fills one menu of one toolbar. A menu whose content did not change is left
   alone, so a poll tick never replaces the control the reader is on; when it
   did change, focus and scroll go back to the same place in it. */
function fillToolbarMenu(tab, name) {
  const slot = state.toolbarEls[tab]?.querySelector(`[data-tb-menu="${name}"]`);
  if (!slot) return;
  const html = name === "info"
    ? infoPopoverHtml()
    : menuHtml(name === "filter" ? filterSections(tab) : sortSections(tab), escapeHtml);
  // Radio names differ on every call; they say nothing about the content.
  const signature = html.replace(/ name="[^"]*"/g, "");
  if (slot.dataset.sig === signature) return;
  const controls = () => [...slot.querySelectorAll("input, button")];
  const at = slot.contains(document.activeElement) ? controls().indexOf(document.activeElement) : -1;
  const scrolled = () => [...slot.querySelectorAll(".cu-filter-panel, .cu-filter-options")];
  const tops = scrolled().map((list) => list.scrollTop);
  slot.innerHTML = html;
  slot.dataset.sig = signature;
  if (at >= 0) controls()[at]?.focus({ preventScroll: true });
  scrolled().forEach((list, i) => { list.scrollTop = tops[i] || 0; });
}

function refreshOpenMenus() {
  for (const tab of TOOLBAR_TABS) {
    const root = state.toolbarEls[tab];
    if (!root) continue;
    for (const slot of root.querySelectorAll("[data-tb-menu]")) {
      if (!slot.hidden) fillToolbarMenu(tab, slot.dataset.tbMenu);
    }
  }
}

/* A change in a Filter or Sort menu. */
async function onToolbarChange(tab, input) {
  const { key, value } = input.dataset;
  const list = TICK_LISTS[key];
  if (list) {
    const ticked = new Set(list.ticked());
    if (input.checked) ticked.add(value);
    else ticked.delete(value);
    list.take([...ticked]);
    await onFiltersChanged();
  } else if (key === "showHidden") {
    state.showHidden = input.checked;
    await restartList();
  } else if (key === "includeDownloadable") {
    state.includeDownloadable = input.checked;
    renderToolbars();
    state.galleryView?.rerender();
  } else if (tab === "gallery") {
    state.galleryArrange = { ...state.galleryArrange, [key]: value };
    writeGalleryArrange(state.galleryArrange);
    renderToolbars();
    state.galleryView?.render();
  } else {
    arrangeList(key, value);
    await restartList();
  }
}

/* The Sort menu of Updates and Issues. A new order opens every band again. */
function arrangeList(key, value) {
  if (key === "pageSize") {
    state.pageSize = Number(value);
    return;
  }
  if (key === "sort") {
    state.sortOrder = value;
  } else if (key === "thenBy") {
    state.thenBy = value;
  } else {
    state.groupBy = value;
    if (state.thenBy === value) state.thenBy = "none";
  }
  state.collapsed.clear();
}

/* The list was arranged another way: it starts over at its first page. */
async function restartList() {
  state.pageOffset = 0;
  renderToolbars();
  await loadResultPage(true);
}

/* Select all / Deselect all in a list of ticks. */
async function onToolbarSelectAll(button) {
  const { tbAll, tbNone } = button.dataset;
  const list = TICK_LISTS[tbAll ?? tbNone];
  list.take(tbAll === undefined ? [] : [...list.all()]);
  await onFiltersChanged();
}

/* A button inside the ⓘ popover. */
function onToolbarAction(button) {
  if (button.dataset.tbAct !== "recheck") return;
  state.toolbarWiring.updates?.close();
  state.forceNextRecheck = true;
  startJob("/warp-studio/updater/jobs/check-updates", "check-updates");
}

/* One start at a time: a second click while the first is still posting would only get a 409. */
async function startJob(endpoint, type, options) {
  if (state.startingJob) return;
  state.startingJob = true;
  try {
    await startJobNow(endpoint, type, options);
  } finally {
    state.startingJob = false;
  }
}

async function startJobNow(endpoint, type, { includeArchive = false } = {}) {
  if (state.currentJobId) {
    setStatus("A job is already running.", "error");
    return;
  }
  const modelTypes = [...state.scopeTypes];
  if (!modelTypes.length) {
    setStatus("Select at least one model type in the \u2699 settings.", "error");
    return;
  }
  const payload = { modelTypes, refetchMetadata: state.refetchMetadata, forceRehash: state.forceRehash };
  if (includeArchive) payload.includeArchive = true;

  const check = type === "check-updates";
  if (check && !includeArchive && savedResultsAreFresh(modelTypes)) {
    if (!(await confirmFreshCheck())) {
      // The box said keep them: show them without a check.
      state.checkJobId = state.cachedJobId;
      state.pageOffset = 0;
      await loadResultPage(true);
      renderCacheInfo();
      clearError();
      return;
    }
    // A job may have started while the box was open.
    if (state.currentJobId) return;
  }
  state.forceNextRecheck = false;
  clearError();
  state.checkFlashUntil = 0;

  try {
    const { jobId } = await postJson(endpoint, payload);
    if (check) {
      state.checkJobId = jobId;
      state.cachedJobId = jobId;
      state.checkSummary = null;
      state.freshPaths.clear();
      state.pageOffset = 0;
      // The filter options stay until the new check brings its own: without options the ticks are lost.
      clearResults();
    }
    bindJob(jobId, type, check ? "Scanning files and checking updates\u2026" : "Scanning files and refreshing metadata\u2026");
    renderResults();
    // The job is seeded with the previous results \u2014 show them right away.
    if (check) await loadResultPage(true);
  } catch (error) {
    setStatus(`Failed to start job: ${error.message}`, "error");
  }
}

/* Saved results answer a check while they are young enough and nothing changed since, and
   only for the model types that check covered: narrowing or widening Model Scope asks for
   a new one. */
function savedResultsAreFresh(modelTypes) {
  if (!state.cachedAt || !state.cachedJobId) return false;
  if (state.forceNextRecheck || state.cacheFilesChanged || state.forceRehash) return false;
  const checked = Array.isArray(state.checkSummary?.modelTypes) ? state.checkSummary.modelTypes : MODEL_TYPES;
  if (checked.length !== modelTypes.length || !modelTypes.every((type) => checked.includes(type))) return false;
  const ttl = Number(getSetting(SETTINGS.cacheTtlMinutes, 240)) * 60 * 1000;
  return ttl > 0 && Date.now() - new Date(state.cachedAt).getTime() < ttl;
}

async function togglePauseResume() {
  if (!state.currentJobId) return;
  const action = state.currentJobStatus === "paused" ? "resume" : "pause";
  try {
    await postJson(`/warp-studio/updater/jobs/${state.currentJobId}/${action}`, {});
    setStatus(`Job ${action}d.`);
  } catch (error) {
    setStatus(`Failed to pause/resume: ${error.message}`, "error");
  }
}

async function stopCurrentJob() {
  if (!state.currentJobId) return;
  try {
    state.stopRequested = true;
    await postJson(`/warp-studio/updater/jobs/${state.currentJobId}/stop`, {});
    setStatus("Stopping\u2026");
  } catch (error) {
    state.stopRequested = false;
    setStatus(`Failed to stop: ${error.message}`, "error");
  }
}

/* Follows a job until it ends. A job bound later takes the timer over. */
function pollJob(jobId) {
  if (state.pollTimer) clearInterval(state.pollTimer);
  // seenDone: the downloads seen as done, so the list reloads once per finished download.
  const poll = { jobId, failures: 0, retryAt: 0, seenDone: null };
  // A slow tick must not overlap the next one: two ticks can both see the
  // job finish and run the completion path twice.
  let tickInFlight = false;
  state.pollTimer = setInterval(async () => {
    if (tickInFlight || Date.now() < poll.retryAt) return;
    tickInFlight = true;
    try {
      await pollOnce(poll);
    } catch (error) {
      await onPollFailed(poll, error);
    } finally {
      tickInFlight = false;
    }
  }, POLL_MS);
}

const isFinished = (status) => ["completed", "failed", "cancelled"].includes(status);
const hasEntries = (summary) => Boolean(summary) && Object.keys(summary).length > 0;

async function pollOnce(poll) {
  const job = await getJson(`/warp-studio/updater/jobs/${poll.jobId}`);
  // A new job was bound while this tick waited: it owns the state now.
  if (state.currentJobId !== poll.jobId) return;
  if (poll.failures) clearError(); // the "Reconnecting" notice is over
  poll.failures = 0;
  const status = job.status || "running";
  showJobProgress(job, status);

  if (state.currentJobType === "check-updates") await followCheck(job, status);
  if (state.currentJobType === "scan" && hasEntries(job.summary)) {
    state.scanSummary = job.summary;
    renderScanReport();
  }
  state.lastStatus = status;
  state.lastItemCount = Number(job.itemCount || 0);

  const type = state.currentJobType;
  if (isFinished(status)) await finishJob(poll.jobId, job, status, type);
  else if (type === MODEL_DOWNLOAD_JOB) await followDownloads(poll);
  else if (RENAME_JOB_TYPES.includes(type)) state.renameView?.onJob(job, false);
}

function showJobProgress(job, status) {
  // The naming phase counts releases, not files: its own rate, so a fresh estimate.
  // A check never goes back to its files after naming; it only finishes, so the
  // button keeps counting the releases until the job ends.
  const phase = String(job.phase || "") || (state.currentPhase === "naming" ? "naming" : "");
  if (phase !== state.currentPhase) resetEta();
  state.currentPhase = phase;
  state.currentJobStatus = status;
  state.currentSummary = job.summary || null;
  state.currentMessage = String(job.message || "");
  state.currentProgress = Number(job.progress || 0);
  state.currentTotal = Number(job.total || 0);
  state.currentItemCount = Number(job.itemCount || 0);
  if (Array.isArray(job.summary?.sidecarWarnings)) {
    state.sidecarWarnings = job.summary.sidecarWarnings;
    renderSidecarWarnings();
  }
  sampleEta(state.currentProgress, state.currentTotal, status);
  updateProgress(state.currentProgress, state.currentTotal, true);
  renderProgressCounts();
  updateControlButtons();
}

async function followCheck(job, status) {
  if (hasEntries(job.summary)) state.checkSummary = job.summary;
  takeArchiveResult(job.summary);
  const countChanged = state.currentItemCount !== state.lastItemCount;
  if (countChanged) {
    for (const item of state.resultItems) {
      const path = firstPath(item);
      if (path && item.isProvisional) state.freshPaths.add(path.toLowerCase());
    }
  }
  // A quiet, in-place reload, and only when something changed. A re-checked
  // card keeps the count, so an unchanged count still refreshes now and then.
  const stale = !isFinished(status) && state.pageOffset === 0 && Date.now() - state.lastQuietReloadAt >= QUIET_RELOAD_MS;
  if ((status !== state.lastStatus || countChanged || stale) && isTabVisible()) {
    state.lastQuietReloadAt = Date.now();
    await loadResultPage(false, { quiet: true });
  }
}

/* Each tick paints the cards in place; the list reloads only when a download finished. */
async function followDownloads(poll) {
  await loadDownloads();
  paintDownloads();
  const before = poll.seenDone;
  poll.seenDone = doneDownloads();
  if (before && [...poll.seenDone].some((id) => !before.has(id))) await refreshAfterAction();
}

async function finishJob(jobId, job, status, type) {
  clearInterval(state.pollTimer);
  state.pollTimer = null;
  if (type === "check-updates") {
    await finishCheck(jobId, status);
  } else if (type === "scan") {
    // Cached check results predate the pictures this scan found: the next click runs a check.
    if (job.summary?.previewsFound > 0) state.forceNextRecheck = true;
    renderResults();
  }
  // Not from `type`: a finished check whose list found the server restarted was dropped meanwhile.
  const checked = state.currentJobType === "check-updates";
  tellJobEnd(job, status, type, checked);
  if (checked && status !== "failed") {
    // Its result shows on its button for a few seconds; an error stays in the pill.
    state.checkFlashText = status === "cancelled" ? "Check stopped" : checkDoneStatus(job.summary)[0][0];
    state.checkFlashUntil = Date.now() + STATUS_FLASH_MS;
    setTimeout(paintStatus, STATUS_FLASH_MS + 50);
  }
  resetEta();
  updateProgress(job.progress, job.total, false);
  clearCurrentJob();
  updateControlButtons();

  const renamed = RENAME_JOB_TYPES.includes(type);
  // After the job is cleared, so the view sees no active job while it reloads.
  if (renamed) await state.renameView?.onJob(job, true);
  // A rename or a scan can change the library: the gallery reads it again, once it has loaded.
  if ((renamed || type === "scan") && state.galleryLoaded) state.galleryView?.refresh();
  if (type === MODEL_DOWNLOAD_JOB) {
    await loadDownloads().catch(() => {});
    paintDownloads();
    await refreshAfterAction();
  }
}

async function finishCheck(jobId, status) {
  // The finished job is the source of truth for the list, whatever
  // the view was bound to while it ran.
  state.checkJobId = jobId;
  state.cachedJobId = jobId;
  // A stopped or failed check holds partial results: the next click
  // must run a check instead of serving them as the cache.
  if (status !== "completed") state.forceNextRecheck = true;
  // A completed check forgets the finished moves: their rows show the files as they are now.
  await loadDownloads().catch(() => {});
  await loadResultPage(true);
  loadModelStats();
}

/* The status line's last word on a job. */
function tellJobEnd(job, status, type, checked) {
  if (status === "failed") {
    setStatus(`Failed: ${job.errors?.[0] ?? "Unknown error"}`, "error");
  } else if (status === "cancelled") {
    setStatus("Job cancelled");
  } else if (RENAME_JOB_TYPES.includes(type)) {
    setStatus("Done");
  } else if (type === MODEL_DOWNLOAD_JOB) {
    setStatus(finishedText(job.summary));
  } else if (checked) {
    state.cachedAt = new Date().toISOString();
    state.cacheFilesChanged = null;
    renderCacheInfo();
    // An archive that could not be checked is said here too, not only in the info popover.
    for (const [text, level] of checkDoneStatus(job.summary)) setStatus(text, level);
  } else if (type === "scan") {
    setStatus("Scan complete");
  }
}

async function onPollFailed(poll, error) {
  if (state.currentJobId && state.currentJobId !== poll.jobId) return; // a new job owns the state now
  if (isLostJobError(error)) {
    // A 404 for the job means the server came back without it.
    await recoverFromLostJob();
    return;
  }
  poll.failures++;
  if (poll.failures < 5) {
    setStatus(`Reconnecting... (Attempt ${poll.failures}/5)`, "error");
    return;
  }
  if (state.rootEl?.isConnected) {
    // The job may well be running: this same timer keeps asking, less often.
    poll.retryAt = Date.now() + RETRY_MS;
    setStatus(`Lost contact with the server (${error.message}). Trying again every ${RETRY_MS / 1000} seconds.`, "error");
    return;
  }
  // The panel is closed: stop asking.
  clearInterval(state.pollTimer);
  state.pollTimer = null;
  clearCurrentJob();
  // Forget the result ids too, so reopening the tab asks the server for its running
  // job and the last check instead of a job a restarted server never had.
  state.checkJobId = null;
  state.cachedJobId = null;
  resetEta();
  updateProgress(0, 0, false);
  updateControlButtons();
  clearError();
}

// Updates and Issues list the check's results; the other two views have no result pages.
const showsResults = () => state.resultMode === "updates" || state.resultMode === "issues";

/* `find`: a model id, for the page its card is on. True once a page is drawn. */
async function loadResultPage(force, { quiet = false, find = "" } = {}) {
  const requestSeq = ++state.resultRequestSeq;
  // Switching back to the results loads them. Their counts (and their filter options) still load.
  if (!showsResults()) {
    await loadModeCounts();
    return;
  }
  if (!state.checkJobId) {
    renderResults();
    return;
  }
  if (!isTabVisible() && !force) return;
  if (nothingTicked()) {
    clearResults();
    renderResults();
    return true;
  }
  // A refresh during a check is quiet: the thin bar stays off, so nothing twitches.
  if (!quiet) setLoading("results", true);
  const jobId = state.checkJobId;
  try {
    const filters = filterParams();
    const data = await getJson(`/warp-studio/updater/jobs/${jobId}/items?${resultQuery(filters, find)}`);
    if (requestSeq !== state.resultRequestSeq) return;
    takeResultPage(data);
    // When every selected type or base drops out of the options (say, the
    // last model with it was hidden), the selection falls back to all of
    // them. This page was fetched under the old filter and comes back empty,
    // so fetch it again under the one the menus now show.
    if (JSON.stringify(filterParams()) !== JSON.stringify(filters)) {
      state.pageOffset = 0;
      return await loadResultPage(true, { quiet, find });
    }
    if (state.resultTotal > 0 && state.resultOffset >= state.resultTotal) {
      state.pageOffset = Math.floor((state.resultTotal - 1) / state.pageSize) * state.pageSize;
      return await loadResultPage(true, { quiet, find });
    }
    renderResults();
    return true;
  } catch (error) {
    // Asked about an old check: its loss says nothing of the one shown now.
    if (requestSeq !== state.resultRequestSeq || jobId !== state.checkJobId) return;
    if (isLostJobError(error)) {
      await recoverFromLostJob();
      return;
    }
    setStatus(`Failed to fetch result page: ${error.message}`, "error");
  } finally {
    if (!quiet) setLoading("results", false);
  }
}

function resultQuery(filters, find) {
  const query = new URLSearchParams({
    offset: String(state.pageOffset),
    limit: String(state.pageSize),
    mode: state.resultMode,
    sort: state.sortOrder,
    showHidden: state.showHidden ? "1" : "0",
    groupBy: state.groupBy,
    thenBy: state.thenBy,
    mature: state.matureMode,
  });
  for (const [key, value] of filters) query.append(key, value);
  for (const key of state.collapsed) query.append("collapsed", key);
  if (find) query.append("find", find);
  return query;
}

function takeResultPage(data) {
  state.resultItems = data.items;
  state.resultTotal = data.totalItems;
  state.resultOffset = data.offset;
  state.pageOffset = data.offset;
  state.groups = data.groups;
  state.startsMidPrimary = data.startsMidPrimary;
  state.startsMidSecondary = data.startsMidSecondary;
  state.matureHidden = data.matureHidden;
  takeCounts(data);
}

/* The tabs' counts and the filter options, which come with every page. */
function takeCounts({ modeCounts, facets }) {
  state.modeCounts = modeCounts;
  state.checkFacets = facets;
  refreshFacets();
}

function clearResults() {
  state.resultItems = [];
  state.resultTotal = 0;
  state.resultOffset = 0;
}

/* Every type or every base unticked: there is nothing to list. */
function nothingTicked() {
  const none = (selection, options) => options.length > 0 && selection?.length === 0;
  return none(state.filterTypes, state.facets.modelTypes) || none(state.filterBases, state.facets.baseModels);
}

function summaryLine(s) {
  // Only counts that carry information: a zero for hidden/not-found/errors is
  // noise, and dropping it keeps the line on one row in a narrow sidebar.
  const parts = [`${s.total || 0} checked`, `${s.withUpdates || 0} updates`];
  if (s.hiddenUpdates) parts.push(`${s.hiddenUpdates} hidden`);
  if (s.notFound) parts.push(`${s.notFound} not found`);
  if (s.errors) parts.push(`${s.errors} errors`);
  return parts.join(" \u00b7 ");
}

function renderProgressCounts() {
  if (state.stopRequested && state.currentJobId) {
    setStatus("Stopping\u2026");
    return;
  }
  if (RENAME_JOB_TYPES.includes(state.currentJobType) || state.currentJobType === MODEL_DOWNLOAD_JOB) {
    // Dry runs, applies and the download report their step as the job message.
    setStatus(state.currentMessage || `Processing ${state.currentProgress} of ${state.currentTotal}`);
    return;
  }
  // The check's last phase counts the releases it names, as its button does.
  if (state.currentJobType === "check-updates" && state.currentPhase === "naming") {
    setStatus(state.currentMessage || `Naming ${state.currentProgress} of ${state.currentTotal}`);
    return;
  }
  const s = state.currentSummary;
  if (!s || !s.mode) {
    if (state.currentJobId) {
      setStatus(`Processing ${state.currentProgress} of ${state.currentTotal}`);
    }
    return;
  }
  if (s.mode === "scan") {
    setStatus(`Scan: ${scanCounts(s)}`);
    return;
  }
  setStatus(summaryLine(s));
}

function scanCounts(s) {
  const found = s.previewsFound > 0 ? ` \u00b7 ${s.previewsFound} found elsewhere` : "";
  return `${s.total || 0} total \u00b7 ${s.refreshed || 0} refreshed \u00b7 ${s.skipped || 0} skipped \u00b7 ${s.notFound || 0} not found \u00b7 ${s.errors || 0} errors${found}`;
}

/* The ⓘ popover of Updates and Issues: when it was last checked, what it found,
   whether files changed. Filled when it opens; kept current while it is open. */
function renderCacheInfo() {
  const slot = state.toolbarEls.updates?.querySelector('[data-tb-menu="info"]');
  if (slot && !slot.hidden) fillToolbarMenu("updates", "info");
}

function renderSidecarWarnings() {
  if (!state.sidecarWarningsEl) return;
  const warnings = Array.isArray(state.sidecarWarnings) ? state.sidecarWarnings : [];
  if (!warnings.length) {
    state.sidecarWarningsEl.innerHTML = "";
    state.sidecarWarningsEl.style.display = "none";
    return;
  }

  const label = `${warnings.length} invalid sidecar${warnings.length === 1 ? "" : "s"} ignored`;
  const rows = warnings.map((warning) => {
    const path = String(warning?.path || "");
    const name = extractFilename(path) || "Unknown sidecar";
    const message = String(warning?.message || "This sidecar is invalid and was ignored.");
    return `
      <div class="cu-sidecar-warning-row">
        <div class="cu-sidecar-warning-name">${escapeHtml(name)}</div>
        <div class="cu-sidecar-warning-message">${escapeHtml(message)}</div>
        <code class="cu-sidecar-warning-path">${escapeHtml(path)}</code>
      </div>
    `;
  }).join("");

  state.sidecarWarningsEl.innerHTML = `
    <details class="cu-warning-panel">
      <summary><span aria-hidden="true">⚠</span> ${escapeHtml(label)}</summary>
      <div class="cu-sidecar-warning-list">${rows}</div>
    </details>
  `;
  state.sidecarWarningsEl.style.display = "";
}

function renderScanReport() {
  if (!state.scanReportEl || !state.scanSummary) return;
  state.scanReportEl.classList.add("is-visible");
  state.scanReportEl.innerHTML = `<div class="cu-small"><strong>Last Scan</strong> \u00b7 ${scanCounts(state.scanSummary)}<br>Run Check for Updates to see available updates.</div>`;
}

/* The file a model's card stands for first, "" without one. */
const firstPath = (item) => String(item.localVersions?.[0]?.modelPath || "");

function buildResultCard(item, cardIndex) {
  const card = document.createElement("article");
  card.className = "cu-item cu-u-card";
  card.style.setProperty("--cu-i", String(Math.min(cardIndex, 12)));
  if (item.nsfw && state.matureMode === "blur") card.dataset.mature = "blur";
  // Not re-checked yet by the running check: dimmed until it is.
  if (item.isProvisional) card.classList.add("is-provisional");
  const path = firstPath(item).toLowerCase();
  // Settle only once the card is final; a card still waiting for its
  // re-check stays in the set until it is.
  if (path && !item.isProvisional && state.freshPaths.has(path)) {
    card.classList.add("cu-settled");
    state.freshPaths.delete(path);
  }
  const key = cardKey(item);
  card.dataset.cardKey = key;
  const mode = state.resultMode;
  const rows = cardRows(item, { mode, showHidden: state.showHidden });
  card.innerHTML = updatesCardHtml(item, rows, {
    ...slotUi(),
    mode,
    selectedKey: state.cardSelection.get(key),
    copyTitle: copyPathTitle,
    records: state.downloads,
    asking: rowAsking, // a Delete being asked keeps its question through a redraw
  }, escapeHtml);
  for (const el of card.querySelectorAll(".cu-copy-path")) {
    el.addEventListener("click", () => copyOrReveal(el, el.dataset.path, state.checkJobId));
  }
  card.querySelector("[data-u-pic]")?.addEventListener("click", () => openPreview(item));
  // Each picture falls back to its file's local preview, then to the empty look.
  const selected = card.querySelector('.cu-u-row[aria-current="true"]');
  if (selected) showCardPicture(card, selected, fetchLocalPreview);
  for (const row of card.querySelectorAll(".cu-u-row")) showRowThumb(row, fetchLocalPreview);
  return card;
}

/* The picture's open menu: Explorer for the file of the version the card shows, and
   that version on Civitai. It closes on a pick, a click elsewhere, or Escape. */
let cardMenu = null; // { button, menu }
const HOVER_SELECT_MS = 150;

function closeCardMenu() {
  if (!cardMenu) return;
  const { button, menu } = cardMenu;
  // Forgotten before it is removed: removing the focused entry fires focusout, which
  // closes the menu too, and a second remove() would throw and drop the pick.
  cardMenu = null;
  menu.remove();
  button.setAttribute("aria-expanded", "false");
  document.removeEventListener("click", onCardMenuOutside, true);
  document.removeEventListener("keydown", onCardMenuKey, true);
}

/* The menu has done its job: focus goes back to its button. */
function leaveCardMenu() {
  const { button } = cardMenu ?? {};
  closeCardMenu();
  button?.focus({ preventScroll: true });
}

function onCardMenuOutside(ev) {
  if (!cardMenu.menu.contains(ev.target) && !cardMenu.button.contains(ev.target)) closeCardMenu();
}

function onCardMenuKey(ev) {
  if (ev.key === "Escape") leaveCardMenu();
}

function toggleCardMenu(button) {
  const same = cardMenu?.button === button;
  closeCardMenu();
  if (same) return;
  const card = button.closest(".cu-u-card");
  const row = card.querySelector('.cu-u-row[aria-current="true"]');
  const menu = document.createElement("div");
  menu.className = "cu-g-vmenu";
  menu.setAttribute("role", "group");
  menu.innerHTML = openMenuHtml(
    {
      filePath: row?.querySelector(".cu-copy-path")?.dataset.path || "",
      ownPath: card.querySelector(".cu-copy-path")?.dataset.path || "",
      civitaiUrl: civitaiVersionUrl(button.dataset.modelUrl || "", row?.dataset.versionId || ""),
    },
    escapeHtml
  );
  button.closest(".cu-u-face").append(menu);
  button.setAttribute("aria-expanded", "true");
  cardMenu = { button, menu };
  // Tabbing out of the menu closes it, as a click elsewhere does.
  menu.addEventListener("focusout", (ev) => {
    if (cardMenu?.menu === menu && !menu.contains(ev.relatedTarget) && ev.relatedTarget !== button) {
      closeCardMenu();
    }
  });
  document.addEventListener("click", onCardMenuOutside, true);
  document.addEventListener("keydown", onCardMenuKey, true);
  menu.querySelector('.cu-g-vitem:not([aria-disabled="true"])')?.focus({ preventScroll: true });
}

/* Show a listed file in its folder. A panel left open while ComfyUI restarted still
   names the old server's check: load the saved results and ask once more. */
async function revealFile(path, jobId) {
  try {
    await postJson("/warp-studio/updater/reveal", { jobId, path });
  } catch (error) {
    if (!isLostJobError(error) || jobId !== state.checkJobId) throw error;
    await recoverFromLostJob();
    if (!state.checkJobId) throw error;
    await postJson("/warp-studio/updater/reveal", { jobId: state.checkJobId, path });
  }
}

async function revealCardFile(path) {
  if (!path || !state.checkJobId) return;
  try {
    await revealFile(path, state.checkJobId);
  } catch (error) {
    setStatus(error?.message || String(error), "error");
  }
}

/* Show a row's version on its card: the row is marked, and the picture and the pill
   follow it. Only those change, so nothing on the card moves. */
function selectRow(row) {
  if (row.getAttribute("aria-current") === "true") return;
  const card = row.closest(".cu-u-card");
  // The open menu was for the version shown until now.
  if (cardMenu && card.contains(cardMenu.button)) closeCardMenu();
  card.querySelector(".cu-u-row[aria-current]")?.removeAttribute("aria-current");
  row.setAttribute("aria-current", "true");
  showCardPicture(card, row, fetchLocalPreview);
  const pill = card.querySelector("[data-u-pill]");
  pill.innerHTML = pillHtml(row.dataset.pill, escapeHtml);
  pill.title = row.dataset.pill;
  state.cardSelection.set(card.dataset.cardKey, row.dataset.uRow);
}

// Written only when it changed, so nothing is announced or laid out again.
function setText(el, text) {
  if (el.textContent !== text) el.textContent = text;
}

// Delete on a card's version row, as in the Gallery: the first click asks, the ask
// lapses on its own, the second click deletes. Keyed by the row's modelPath, so a
// redraw while asking keeps the question.
const rowAsking = new Map(); // modelPath -> "confirming" | "deleting"
const rowAskTimers = new Map();

const parseSlot = (acts) => JSON.parse(acts.dataset.slot);

// What the action slots of every row are drawn with, besides their record.
function slotUi() {
  return {
    listing: state.fileListing,
    canTrash: state.canTrash,
    archiveSet: Boolean(state.savedArchiveFolder),
    archiveOffline: archiveOffline(),
    drive: archiveDriveLabel(state.savedArchiveFolder),
    now: Date.now(),
    formatDate: shortDate,
  };
}

const slotsOnPage = () => [...(state.resultsEl?.querySelectorAll(".cu-u-acts[data-dl-key]") ?? [])];

/* Repaint one row's two action cells from its slot and record, and the row's own state.
   Written only when the markup changed; focus stays in the same cell. */
const slotScratch = document.createElement("template");
function paintRowSlot(acts) {
  const slot = parseSlot(acts);
  const row = acts.closest(".cu-u-row");
  const record = state.downloads.get(slot.dlKey);
  const ui = { ...slotUi(), asking: (slot.kind === "file" && rowAsking.get(slot.path)) || "" };
  // Delete's question takes the row's status line (the card's CSS), so the row knows it too.
  const asking = shownAsking(slot, ui.asking, ui);
  if (row.dataset.asking !== asking) row.dataset.asking = asking;
  // Compared as the page serialises it, so an unchanged slot is never rewritten.
  slotScratch.innerHTML = rowActionsHtml(slot, record, ui, escapeHtml);
  const html = slotScratch.innerHTML;
  if (acts.innerHTML !== html) {
    const active = document.activeElement;
    const cell = acts.contains(active) ? [...acts.children].indexOf(active.closest(".cu-u-cell")) : -1;
    acts.innerHTML = html;
    if (cell >= 0) (acts.children[cell]?.querySelector("button") || row).focus({ preventScroll: true });
  }
  paintRowDownload(row, rowDownloadView(record));
}

function setRowAsking(path, ask) {
  clearTimeout(rowAskTimers.get(path));
  rowAskTimers.delete(path);
  if (ask) rowAsking.set(path, ask);
  else rowAsking.delete(path);
  for (const acts of slotsOnPage()) {
    const slot = parseSlot(acts);
    if (slot.kind === "file" && slot.path === path) paintRowSlot(acts);
  }
}

/* `presses` is the click event's detail: 2 or more for a double-click, 0 for a key. */
async function onRowDelete(path, presses) {
  const ask = rowAsking.get(path);
  if (!path || ask === "deleting") return;
  if (ask !== "confirming") {
    setRowAsking(path, "confirming");
    rowAskTimers.set(
      path,
      setTimeout(() => setRowAsking(path, null), CONFIRM_FOR),
    );
    return;
  }
  // The second half of a double-click came before the question could be read: it is no answer.
  if (presses > 1) return;
  setRowAsking(path, "deleting");
  let failure = "";
  try {
    const data = await postJson("/warp-studio/updater/delete-file", { jobId: state.checkJobId, path });
    if (data.error) failure = String(data.error);
  } catch (error) {
    failure = String(error?.message || error);
  }
  if (failure) {
    setStatus(failure, "error");
    setRowAsking(path, null);
    // An archive drive that went away: its rows grey out what needs it.
    checkArchiveDrive();
    return;
  }
  // Success: the refresh redraws the card without this row. Never repaint Delete under the cursor
  // in between; only a row the server kept turns back afterwards.
  rowAsking.delete(path);
  // The server forgot that version's finished download: read the records again, so a
  // release that is new again offers Download instead of saying Downloaded.
  try {
    await loadDownloads();
  } catch {
    /* the list still refreshes; the slot catches up at the next read */
  }
  await refreshAfterAction();
  setRowAsking(path, null);
}

function resultsSignature() {
  // Everything that changes what the list looks like, and nothing that does not.
  return JSON.stringify([
    state.checkJobId, state.resultMode, state.resultOffset, state.resultTotal, state.pageSize,
    state.groupBy, state.thenBy, state.sortOrder, state.matureMode,
    state.showHidden, state.matureHidden,
    [...state.collapsed].sort(),
    state.groups.map((g) => [g.key, g.models, g.releases, g.subgroups.map((sub) => [sub.key, sub.models, sub.releases])]),
    state.resultItems.map(cardSignature),
  ]);
}

// Everything one card is drawn from. A re-checked card keeps its count and
// changes its content, so the signature reads the whole item. The archive
// folder names the drive in its rows and offers Archive. Downloads, moves and
// the row shown are painted in place, so they are not part of it.
function cardSignature(item) {
  return JSON.stringify([item, state.savedArchiveFolder, archiveOffline()]);
}

// A card's identity across reloads. A model Civitai never matched has no id, and a helper
// file shares the id of the model whose listing it is in: the first file stands in.
function cardKey(item) {
  const path = item.modelId && !item.helperFile ? "" : firstPath(item);
  return `c:${item.modelId ?? ""}|${item.groupPathKey}|${path}`;
}

function resultsPageKey() {
  // Identity of *which* page this is, so a mere content refresh does not
  // replay the entry animation.
  // Collapsing is deliberately absent: folding one band away should not make
  // every remaining card animate in again.
  return [state.checkJobId, state.resultMode, state.resultOffset, state.pageSize, state.groupBy,
    state.thenBy, state.sortOrder, state.matureMode, state.showHidden,
    (state.filterTypes || []).join(","), (state.filterBases || []).join(",")].join("|");
}

function renderResults() {
  if (!state.resultsEl) return;
  // The rows picked on the cards belong to the check they were picked in.
  if (state.cardSelectionJobId !== state.checkJobId) {
    state.cardSelection.clear();
    forgetDeadPictures();
    state.cardSelectionJobId = state.checkJobId;
  }
  renderViewSwitch();
  renderCacheInfo();
  if (state.startupLoading && !state.resultItems.length) {
    state.lastRenderSignature = null;
    state.renderedEntries = null;
    state.resultsEl.innerHTML = `<div class="cu-loading-note"><span class="cu-spinner" aria-hidden="true"></span>Loading results…</div>`;
    return;
  }
  // A check job polls every 800ms; without this the whole list is torn down
  // and rebuilt each tick, which replays the entry animation and makes the
  // panel look like it is flickering.
  const signature = resultsSignature();
  const pageKey = resultsPageKey();
  if (signature === state.lastRenderSignature && state.resultsEl.childElementCount) {
    renderPagination();
    return;
  }
  const samePage = pageKey === state.lastPageKey;
  state.lastRenderSignature = signature;
  state.lastPageKey = pageKey;
  state.resultsEl.classList.toggle("cu-quiet", samePage);

  syncLocalPreviewCache();
  const empty = emptyListText();
  if (empty) {
    state.renderedEntries = null;
    state.resultsEl.innerHTML = `<div class="cu-empty">${escapeHtml(empty)}</div>`;
  } else {
    applyResultEntries(resultEntries(), samePage);
  }
  renderPagination();
}

/* What the list says when it has nothing to show, "" when it has. */
function emptyListText() {
  if (!state.checkJobId) return "Run Check for Updates to see results.";
  if (state.resultItems.length) return "";
  if (nothingTicked()) return "No filter options selected.";
  // With every band collapsed there are no cards, but the headers are
  // still the only way to expand them again.
  if (hasCollapsedBand()) return "";
  if (state.resultTotal > 0) return "No items on this page.";
  return state.resultMode === "issues" ? "No issues: every model was matched and checked." : "No updates found.";
}

/* The list as entries: a key, a signature and a way to build the element.
   Only entries that are new or changed are built (see applyResultEntries). */
function resultEntries() {
  const entries = [];
  let cards = 0;
  const addCards = (items) => {
    for (const item of items) {
      const index = (cards += 1);
      entries.push({ key: cardKey(item), sig: cardSignature(item), build: () => buildResultCard(item, index) });
    }
  };
  const addBand = (level, band, collapsed, continued) => entries.push({
    key: `${level}:${band.key}`,
    sig: JSON.stringify([band.label, band.models, band.releases, collapsed, continued]),
    build: () => renderBandHead(level === "g" ? "cu-group" : "cu-subgroup", band, collapsed, continued),
  });

  if (state.groupBy === "none") addCards(state.resultItems);
  // Bands are rendered from the outline rather than from the items, so a
  // collapsed band keeps its header - and with it, the way back.
  else addBands(addBand, addCards);

  const notice = state.matureMode === "hide" ? matureNotice(state.matureHidden) : "";
  if (notice) entries.push({ key: "note", sig: notice, build: () => renderMatureNotice(notice) });
  return entries;
}

function addBands(addBand, addCards) {
  const isCollapsed = (band) => state.collapsed.has(band.key);
  const cardsOf = (band) => state.resultItems.filter((item) => item.groupPathKey === band.key);
  let firstBand = true;
  for (const group of state.groups) {
    const collapsed = isCollapsed(group);
    const hasCards = state.resultItems.some((item) => item.groupPrimaryKey === group.key);
    // A band whose cards all sit on another page is not on this one, unless
    // it holds a collapsed header that must stay reachable.
    if (!hasCards && !collapsed && !group.subgroups.some(isCollapsed)) continue;

    addBand("g", group, collapsed, firstBand && hasCards && state.startsMidPrimary);
    firstBand = false;
    if (collapsed) continue;
    if (state.thenBy === "none") {
      addCards(cardsOf(group));
      continue;
    }

    let firstSub = true;
    for (const sub of group.subgroups) {
      const subCollapsed = isCollapsed(sub);
      const items = cardsOf(sub);
      if (!items.length && !subCollapsed) continue;
      addBand("s", sub, subCollapsed, firstSub && items.length > 0 && state.startsMidSecondary);
      firstSub = false;
      if (!subCollapsed) addCards(items);
    }
  }
}

/* Replaces an element and, if keyboard focus was on it or inside it, puts focus
   on the matching control of the replacement (the same place among its
   controls), so a quiet update never drops the reader's place. */
function replaceKeepingFocus(oldElement, newElement) {
  const controls = "button, a[href], input, select, textarea, [tabindex]";
  const active = document.activeElement;
  let index = -1;
  let wasFocused = false;
  if (active && oldElement.contains(active)) {
    wasFocused = true;
    index = active === oldElement ? -1 : [...oldElement.querySelectorAll(controls)].indexOf(active);
  }
  oldElement.replaceWith(newElement);
  if (!wasFocused) return;
  const target = index >= 0
    ? newElement.querySelectorAll(controls)[index] || newElement.querySelector(controls)
    : newElement.matches(controls) ? newElement : newElement.querySelector(controls);
  if (target) target.focus({ preventScroll: true });
}

/* Puts the entries on the page. On the same page and arrangement, an entry
   whose signature is unchanged keeps its element (no flicker, no entry
   animation, no picture reloaded), a changed one is replaced where it stands,
   and new and removed ones come and go; the order then follows the list.
   Otherwise the list is rebuilt. The scroll position is not touched. */
function applyResultEntries(entries, inPlace) {
  const root = state.resultsEl;
  const old = state.renderedEntries;
  const keyed = new Map();
  for (const entry of entries) {
    // Two entries must never share a key, or one would take the other's element.
    let key = entry.key;
    for (let n = 2; keyed.has(key); n += 1) key = `${entry.key}#${n}`;
    keyed.set(key, entry);
  }
  const next = new Map();
  if (!inPlace || !old || !root.childElementCount) {
    root.innerHTML = "";
    for (const [key, entry] of keyed) {
      const element = entry.build();
      root.appendChild(element);
      next.set(key, { sig: entry.sig, element });
    }
    state.renderedEntries = next;
    return;
  }
  for (const [key, entry] of keyed) {
    const had = old.get(key);
    if (had && had.sig === entry.sig) {
      next.set(key, had);
      continue;
    }
    const element = entry.build();
    if (had) replaceKeepingFocus(had.element, element);
    next.set(key, { sig: entry.sig, element });
  }
  for (const [key, had] of old) {
    if (!keyed.has(key)) had.element.remove();
  }
  let cursor = root.firstElementChild;
  for (const { element } of next.values()) {
    if (element === cursor) cursor = cursor.nextElementSibling;
    else root.insertBefore(element, cursor);
  }
  state.renderedEntries = next;
}

function hasCollapsedBand() {
  if (state.groupBy === "none") return false;
  return state.groups.some((group) => state.collapsed.has(group.key)
    || group.subgroups.some((sub) => state.collapsed.has(sub.key)));
}

/* Rename is always there; Updates and Issues need a check to list anything.
   Before a check, an Updates tab without a count leads back from Rename. */
function renderViewSwitch() {
  if (!state.viewSwitchEl) return;
  // Issues has no tab without a check; fall back to the tab that stays.
  if (!state.checkJobId && state.resultMode === "issues") state.resultMode = "updates";
  // An icon and the count; the tab's name is its tooltip and its accessible name.
  const tab = (mode, label, hint, count) =>
    `<button class="cu-view-tab" type="button" role="tab" data-view="${mode}" aria-selected="${state.resultMode === mode}" aria-label="${label}" title="${label}: ${hint}">`
      + `<i class="pi ${VIEW_ICONS[mode]}" aria-hidden="true"></i>${count == null ? "" : `<span class="cu-view-count">${count}</span>`}</button>`;
  const { updates, issues } = state.modeCounts;
  const html = [
    tab("gallery", "Gallery", "Your LoRAs, ready to add to a prompt", state.galleryView?.count()),
    ...(state.checkJobId
      ? [tab("updates", "Updates", "Models with a newer release", updates), tab("issues", "Issues", "Models Civitai could not match or check", issues)]
      : [tab("updates", "Updates", "Run Check for Updates to list newer releases")]),
    // Rename counts the models with a new name to apply, under the same filters.
    tab("rename", "Rename", "Rename your model files after their Civitai releases", state.renameView?.count()),
  ].join("");
  // Drawn only when it changed, and focus goes back to the tab that had it.
  const el = state.viewSwitchEl;
  if (el.dataset.sig === html) return;
  const held = el.contains(document.activeElement) ? document.activeElement.dataset.view : "";
  el.innerHTML = html;
  el.dataset.sig = html;
  if (held) el.querySelector(`[data-view="${held}"]`)?.focus({ preventScroll: true });
}

/* Show the selected view's pane; the Rename view loads its state when shown.
   The Gallery loads on its first show; later shows only redraw it and follow
   the target, and reorder when the target's base changed. */
function applyResultMode() {
  const mode = state.resultMode;
  const scroller = state.rootEl?.isConnected ? findScroller(state.rootEl, getComputedStyle) : null;
  if (scroller && state.shownMode) state.scrollMemory.save(state.shownMode, scroller.scrollTop);
  state.shownMode = mode;
  state.galleryTabEl.style.display = mode === "gallery" ? "" : "none";
  state.renameTabEl.style.display = mode === "rename" ? "" : "none";
  state.updatesPaneEl.style.display = showsResults() ? "" : "none";
  // A menu left open in a tab that is no longer shown would reappear with it.
  for (const wiring of Object.values(state.toolbarWiring)) wiring.close();
  renderViewSwitch();
  // A running check shows on its button here, in the pill elsewhere.
  paintStatus();
  if (mode === "rename") state.renameView.refresh();
  if (mode === "gallery") showGallery();
  restoreScroll(mode);
}

/* Back at the offset this view was left at, once its content is in. */
function restoreScroll(mode) {
  requestAnimationFrame(() => {
    if (state.resultMode !== mode || !state.rootEl?.isConnected) return;
    const scroller = findScroller(state.rootEl, getComputedStyle);
    if (scroller) scroller.scrollTop = state.scrollMemory.get(mode);
  });
}

/* Civitai's numbers for the stat sorts. A failed request keeps what is there
   and says nothing; the sorts then fall back to name. */
async function loadModelStats() {
  try {
    const data = await getJson("/warp-studio/updater/model-stats");
    state.modelStats = new Map(Object.entries(data?.stats || {}));
    // Every card shows the numbers, and the categories come with them.
    if (state.galleryLoaded) state.galleryView?.rerender();
  } catch {
    // no numbers; the sorts fall back to name
  }
}

function showGallery() {
  const view = state.galleryView;
  if (!state.galleryLoaded) {
    state.galleryLoaded = true;
    loadModelStats();
    view.refresh().catch(() => {});
    return;
  }
  view.render();
  view.updateTarget().then(({ baseChanged }) => {
    if (baseChanged && state.galleryView === view) view.render();
  }).catch(() => {});
}

/* A Prompt + LoRAs node asked for the gallery: note it as used, show the
   Gallery (opening the sidebar if needed) and reorder for that node.
   request is the event's detail: { node, nodeId }. */
function openGallery(request) {
  const sidebar = app.extensionManager?.sidebarTab;
  const drawn = Boolean(state.rootEl?.isConnected && state.galleryView);
  if (!drawn) state.pendingGallery = { node: request?.node ?? null, nodeId: request?.nodeId };
  if (sidebar && sidebar.activeSidebarTabId !== TAB_ID) sidebar.toggleSidebarTab(TAB_ID);
  if (!drawn) return; // renderTab applies the request when it draws
  state.pendingGallery = null;
  state.resultMode = "gallery";
  applyResultMode();
  openedGallery(request);
}

/* The node itself when the event carries it; by id, in the graph on screen,
   only for a sender that gives an id alone. */
function openedGallery(request) {
  const node = request?.node
    ?? (request?.nodeId == null ? null : promptNodesOf(app).find((n) => String(n.id) === String(request.nodeId)));
  if (node) noteUsed(node);
  const view = state.galleryView;
  view.updateTarget().then(() => {
    if (state.galleryView === view) view.render(); // opened on purpose: bands follow the target
  }).catch(() => {});
}

/* Start a job for the Rename view through the shared progress and pause/stop
   controls. Returns the route's reply; a reply without a jobId started no job
   (the naming model was already there). */
async function startPanelJob(endpoint, type, payload, statusText) {
  if (state.currentJobId) throw new Error("A job is already running.");
  const data = await postJson(endpoint, payload || {});
  if (!data || !data.jobId) return data || {};
  bindJob(data.jobId, type, statusText);
  return data;
}

/* Follow a job that was just started: the shared progress bar, controls and poll. */
function bindJob(jobId, type, statusText) {
  state.currentJobId = jobId;
  state.currentJobType = type;
  state.currentJobStatus = "queued";
  state.currentPhase = "";
  state.currentSummary = null;
  state.currentMessage = "";
  state.currentProgress = 0;
  state.currentTotal = 0;
  state.currentItemCount = 0;
  state.lastStatus = "";
  state.lastItemCount = -1;
  resetEta();
  clearError();
  updateProgress(0, 0, true);
  updateControlButtons();
  setStatus(statusText || "Working\u2026");
  pollJob(jobId);
}

/* ---- The archive drive ---- */

const ARCHIVE_RECHECK_MS = 10000;
let archiveRecheck = null;

const archiveOffline = () => Boolean(state.savedArchiveFolder) && !state.archiveOnline;

/* Whether the archive drive answers. While it doesn't, the cards keep Delete, Archive and
   Unarchive in place but greyed out. Asked when the panel opens, after an action or a failed
   one, when the window comes back, when a greyed button is pressed, and every few seconds
   while it is offline: the first ask may wake a sleeping drive that answers too late.
   Only while the panel is on screen, so a closed panel never wakes the drive.
   A server without the route leaves things as they are. */
async function checkArchiveDrive() {
  const folder = state.savedArchiveFolder;
  if (!folder || !state.rootEl?.isConnected) return;
  let data;
  try {
    data = await getJson("/warp-studio/updater/archive-status");
  } catch {
    return;
  }
  // The folder changed while it was asked: that answer is about another one.
  if (state.savedArchiveFolder !== folder || data.folder !== folder) return;
  const online = Boolean(data.reachable);
  if (online !== state.archiveOnline) {
    state.archiveOnline = online;
    renderResults();
  }
  scheduleArchiveRecheck();
}

function scheduleArchiveRecheck() {
  clearTimeout(archiveRecheck);
  archiveRecheck = null;
  if (!archiveOffline()) return;
  archiveRecheck = setTimeout(() => {
    archiveRecheck = null;
    // Hidden, the panel asks again when it comes back (focus, visibility, reopening).
    if (!document.hidden) checkArchiveDrive();
  }, ARCHIVE_RECHECK_MS);
}

/* ---- Model downloads (Updates cards) ---- */

async function loadDownloads() {
  const data = await getJson("/warp-studio/updater/downloads");
  state.downloads = latestRecords(data.requests);
  state.canTrash = Boolean(data.canTrash);
  watchDownloads();
  return data.jobId || null;
}

const doneDownloads = () =>
  new Set([...state.downloads.values()].filter((r) => r.state === "done").map((r) => r.id));

/* While a request waits behind another job or downloads, the records are read
   every second: a waiting card then shows what it waits for, and the job bar
   binds to the download job when it starts. A bound download job's own poll
   already does this, so the watch skips those ticks. */
function watchDownloads() {
  const busy = [...state.downloads.values()].some((r) => r.state === "waiting" || r.state === "downloading");
  if (!busy) {
    clearInterval(state.downloadWatch);
    state.downloadWatch = null;
    return;
  }
  if (state.downloadWatch) return;
  let inFlight = false;
  state.downloadWatch = setInterval(async () => {
    if (inFlight) return;
    if (state.currentJobType === MODEL_DOWNLOAD_JOB && state.pollTimer) return;
    inFlight = true;
    try {
      const wasDone = doneDownloads();
      const jobId = await loadDownloads();
      paintDownloads();
      if (jobId && !state.currentJobId) {
        attachToRunningJob({ jobId, type: MODEL_DOWNLOAD_JOB, status: "running" });
      } else if ([...doneDownloads()].some((id) => !wasDone.has(id))) {
        await refreshAfterAction();
      }
    } catch {
      // A missed tick is not an error; the next one reads again.
    } finally {
      inFlight = false;
    }
  }, 1000);
}

// Paint each card row's action slot in place: only what changed is written, so nothing jumps.
// /downloads may answer after the cards were drawn, so the Recycle Bin is asked each time.
function paintDownloads() {
  slotsOnPage().forEach(paintRowSlot);
  state.galleryView?.paintDownloads();
  state.newModelBox?.paint();
  tellNewModels();
}

// The row's own state and, for a failure or a warning, the reason in place of the
// version name. Attributes and text only, so the row never changes size.
function paintRowDownload(row, view) {
  if (row.dataset.dlState !== view.state) row.dataset.dlState = view.state;
  const warned = view.warning ? "1" : "0";
  if (row.dataset.dlWarn !== warned) row.dataset.dlWarn = warned;
  const fail = row.querySelector(".cu-u-fail");
  const text = view.failure || view.warning;
  setText(fail, text);
  if (text) fail.title = text;
  else fail.removeAttribute("title");
}

// The server's answer to a queued request: its record, and the job that does it.
function takeRequest(data, key, statusText) {
  if (data.request) state.downloads.set(data.request.key || key, data.request);
  paintDownloads();
  // Held behind another job, the request has no job yet: the watch shows it and binds when it starts.
  watchDownloads();
  if (data.jobId && data.jobId !== state.currentJobId) {
    bindJob(data.jobId, MODEL_DOWNLOAD_JOB, statusText);
  }
}

// Downloads and moves go through the same queue, one at a time, with the same ring.
async function queueRequest(endpoint, payload, key, statusText) {
  try {
    takeRequest(await postJson(endpoint, payload), key, statusText);
  } catch (error) {
    state.downloads.set(key, { key, state: "error", error: String(error?.message || error) });
    paintDownloads();
    checkArchiveDrive();
  }
}

async function startDownload(payload, key) {
  await queueRequest("/warp-studio/updater/downloads", payload, key, "Downloading\u2026");
}

/* Download on a release row. A release with one file downloads it; one with several
   opens the list of its files, the one most like the user's own first. A server
   without the list (or Civitai not answering) downloads the main file, as before. */
async function onReleaseDownload(acts, slot) {
  const payload = {
    source: "updates",
    jobId: state.checkJobId,
    modelId: slot.modelId,
    versionId: slot.versionId,
    modelPath: slot.path,
  };
  closeFileMenu();
  // One list at a time per release: its button spins (drawn from this set) until it is in.
  if (state.fileListing.has(slot.dlKey)) return;
  state.fileListing.add(slot.dlKey);
  paintSlotsOf(slot.dlKey);
  let listing;
  try {
    const query = new URLSearchParams({
      jobId: state.checkJobId || "",
      modelId: slot.modelId || "",
      versionId: slot.versionId || "",
    });
    listing = await getJson(`/warp-studio/updater/release-files?${query}`);
  } catch {
    // as from a server without the list
  }
  state.fileListing.delete(slot.dlKey);
  paintSlotsOf(slot.dlKey);
  const files = Array.isArray(listing?.files) ? listing.files : [];
  if (files.length <= 1) {
    await startDownload(payload, slot.dlKey);
    return;
  }
  // The row may have been redrawn meanwhile: its slot is found again by its key. A row gone
  // from the page (another page, a new check) or hidden (another tab, the panel closed) picks
  // nothing: Download asks again.
  const now = acts.isConnected ? acts : slotsOnPage().find((el) => el.dataset.dlKey === slot.dlKey);
  if (!now?.getClientRects().length) return;
  const button = now.querySelector('[data-dl-action="download"]') || now;
  openFileMenu(button, listing, (fileId) => startDownload({ ...payload, fileId }, slot.dlKey), escapeHtml);
}

function paintSlotsOf(dlKey) {
  slotsOnPage().filter((acts) => acts.dataset.dlKey === dlKey).forEach(paintRowSlot);
}

// Archive and Unarchive: payload = { jobId, path, to: "archive" | "drive" }.
async function startMove(payload, key) {
  await queueRequest("/warp-studio/updater/moves", payload, key, "Moving\u2026");
}

async function stopDownload(requestId) {
  try {
    const data = await postJson(`/warp-studio/updater/downloads/${encodeURIComponent(requestId)}/stop`, {});
    if (data.request) state.downloads.set(data.request.key, data.request);
  } catch (error) {
    setStatus(`Could not stop the download: ${error.message}`, "error");
  }
  paintDownloads();
}

// Sends one model file and its sidecars to the Recycle Bin. Resolves "" on success, else the error.
async function deleteModel(name, kind) {
  try {
    const data = await postJson("/warp-studio/updater/delete-model", { name, kind });
    if (data.error) return String(data.error);
    await refreshAfterAction();
    return "";
  } catch (error) {
    return String(error?.message || error);
  }
}

// After a download finished: the check results and the gallery read the library again.
async function refreshAfterAction() {
  checkArchiveDrive();
  if (state.checkJobId) await loadResultPage(true);
  // Forced: a load already in flight may predate what just changed. Resolves once the cards are drawn.
  if (state.galleryLoaded) await state.galleryView?.refresh(true);
}

function setNamingModels(list, weak) {
  state.weakNamingModels = Array.isArray(weak) ? weak.map(String) : [];
  const names = Array.isArray(list) ? list.map(String) : [];
  const current = namingModelSetting();
  if (current && !names.includes(current)) names.push(current);
  state.namingModels = names;
}

function namingModelOptions(value) {
  return namingModelChoices(state.namingModels, state.weakNamingModels, value);
}

/* The backend chose the naming model (a download, or an existing copy found):
   take it into the setting, or the next settings save would post the old value. */
function adoptNamingModel(name) {
  const value = String(name || "");
  if (!value) return;
  if (!state.namingModels.includes(value)) state.namingModels.push(value);
  state.syncedNamingModel = value;
  setSetting(SETTINGS.namingModel, value);
  state.namingModelDirty = false;
}

function countLabel(models, releases) {
  const modelWord = models === 1 ? "model" : "models";
  if (state.resultMode === "issues") return `${models} ${modelWord}`;
  return `${models} ${modelWord} \u00b7 <b>${releases} new</b>`;
}

/* A band's head (`name` is cu-group) or that of a band inside one (cu-subgroup). */
function renderBandHead(name, band, collapsed, continued) {
  const wrap = document.createElement("div");
  wrap.className = `${name}-head-wrap`;
  wrap.innerHTML = `
    <button class="${name}-head" data-group-key="${escapeHtml(band.key)}"
            data-collapsed="${collapsed}" aria-expanded="${!collapsed}">
      <span class="cu-group-caret" aria-hidden="true">\u25be</span>
      <span class="${name}-name">${escapeHtml(band.label)}</span>
      ${continued ? '<span class="cu-group-cont">cont.</span>' : ""}
      <span class="${name}-count">${countLabel(band.models, band.releases)}</span>
    </button>`;
  return wrap;
}

function renderMatureNotice(text) {
  const note = document.createElement("div");
  note.className = "cu-mature-note";
  note.textContent = text;
  return note;
}

function onMatureModeChanged() {
  const next = String(getSetting(SETTINGS.matureMode, "show") || "show");
  if (next === state.matureMode) return;
  state.matureMode = next;
  state.pageOffset = 0;
  loadResultPage(true);
  state.renameView?.render();
  if (state.galleryLoaded) state.galleryView?.rerender();
}

/* A thin moving bar under the tabs while results load (Updates, Issues or Rename). */
const loadingNow = new Map();

function setLoading(kind, on) {
  const count = (loadingNow.get(kind) || 0) + (on ? 1 : -1);
  if (count > 0) loadingNow.set(kind, count);
  else loadingNow.delete(kind);
  state.loadingBarEl?.classList.toggle("is-on", loadingNow.size > 0);
}

/* The filter menus serve every view: the check's models, the dry run's and the gallery's.
   The gallery groups by base type ("Flux.1" for "Flux.1 D"), and ticking the check's
   spelling shows those LoRAs too, so a gallery base the others already name is not
   listed twice. */
function mergedFacets() {
  const { checkFacets: check, renameFacets: rename, galleryFacets: gallery } = state;
  const union = (...lists) => [...new Set(lists.flatMap((list) => list || []))].sort();
  const others = union(check.baseModels, rename.baseModels);
  return {
    modelTypes: union(check.modelTypes, rename.modelTypes, gallery.modelTypes),
    baseModels: union(others, galleryOnlyBases(gallery.baseModels, others, gallery.baseSpellings)),
  };
}

function onGalleryFacets(facets) {
  state.galleryFacets = facets;
  refreshFacets();
}

function onRenameFacets(facets) {
  state.renameFacets = facets;
  refreshFacets();
}

/* A view brought new filter options: the menus offer them, and what is ticked follows. */
function refreshFacets() {
  const before = state.facets;
  const next = mergedFacets();
  carryAllSelectionForward("filterTypes", before.modelTypes, next.modelTypes);
  carryAllSelectionForward("filterBases", before.baseModels, next.baseModels);
  state.facets = next;
  renderFilters();
}

/* The Rename and Gallery views' filter: null for a menu that shows everything. */
function sharedFilter() {
  const pick = (selection, options) => (selection === null || selectsAll(selection, options) ? null : [...selection]);
  return { types: pick(state.filterTypes, state.facets.modelTypes), bases: pick(state.filterBases, state.facets.baseModels) };
}

async function onFiltersChanged({ find = "" } = {}) {
  state.pageOffset = 0;
  renderFilters();
  // The Rename list (and so its tab count) follows the filters even while hidden.
  state.renameView?.render();
  if (state.galleryLoaded) state.galleryView?.render();
  if (showsResults()) await loadResultPage(true, { find });
  else await loadModeCounts();
}

/* The Updates and Issues counts under the filters, while Rename is shown. */
let modeCountsSeq = 0;

async function loadModeCounts() {
  if (!state.checkJobId) return;
  const seq = ++modeCountsSeq;
  const query = new URLSearchParams({
    offset: "0", limit: "1", mode: "updates",
    showHidden: state.showHidden ? "1" : "0", mature: state.matureMode,
  });
  for (const [key, value] of filterParams()) query.append(key, value);
  try {
    const data = await getJson(`/warp-studio/updater/jobs/${state.checkJobId}/items?${query}`);
    if (seq !== modeCountsSeq) return;
    takeCounts(data);
  } catch {
    // the counts stay as they were
  }
  renderViewSwitch();
}

function renderFilters() {
  syncFacetSelection("filterTypes", "modelTypes");
  syncFacetSelection("filterBases", "baseModels");
  renderToolbars();
}

/* A menu with everything ticked keeps everything ticked when its options change. */
function carryAllSelectionForward(selectionKey, previousOptions, nextOptions) {
  if (nextOptions.length && selectsAll(state[selectionKey], previousOptions)) {
    state[selectionKey] = [...nextOptions];
  }
}

function filterParams() {
  // Listing every option would still drop cards that have no value for it
  // (a version without a base model), so a full selection sends no filter.
  const params = [];
  if (!selectsAll(state.filterTypes, state.facets.modelTypes)) {
    for (const modelType of state.filterTypes || []) params.push(["modelType", modelType]);
  }
  if (!selectsAll(state.filterBases, state.facets.baseModels)) {
    for (const baseModel of state.filterBases || []) params.push(["baseModel", baseModel]);
  }
  return params;
}

function selectsAll(selection, options) {
  return Array.isArray(selection) && options.length > 0 && options.every((value) => selection.includes(value));
}

function syncFacetSelection(selectionKey, facetKey) {
  const available = state.facets[facetKey];
  const current = state[selectionKey];
  if (!available.length) {
    state[selectionKey] = null;
  } else if (current === null) {
    state[selectionKey] = [...available];
  } else {
    const kept = current.filter((value) => available.includes(value));
    state[selectionKey] = current.length > 0 && kept.length === 0 ? [...available] : kept;
  }
}

async function toggleArchivedUpdate(modelId, versionId, restore) {
  const endpoint = restore ? "/warp-studio/updater/archived-updates/restore" : "/warp-studio/updater/archived-updates";
  try {
    await postJson(endpoint, { modelId, versionIds: [versionId] });
    await loadResultPage(true);
  } catch (error) {
    setStatus(`Failed to update hidden versions: ${error.message}`, "error");
  }
}

function renderPagination() {
  const { resultTotal: total, resultOffset: offset, pageSize: size } = state;
  state.pageInfoEl.textContent = `${Math.floor(offset / size) + 1} / ${Math.max(1, Math.ceil(total / size))}`;
  state.prevEl.disabled = offset <= 0;
  state.nextEl.disabled = offset + size >= total;
}

function renderRoots() {
  const roots = (type) => state.roots[type] || [];
  state.rootsSummaryEl.textContent = MODEL_TYPES.map((type) => `${typeLabel(type)}: ${roots(type).length}`).join(" \u00b7 ");
  state.rootEl.querySelector("#cu-roots-toggle").textContent = state.rootsExpanded ? "Hide" : "Show";
  state.rootsDetailsEl.style.display = state.rootsExpanded ? "block" : "none";
  state.rootsDetailsEl.innerHTML = MODEL_TYPES.map((type) => {
    const paths = roots(type).map((path) => escapeHtml(path)).join("<br>") || "(none)";
    return `<div class="cu-root-row"><span class="cu-root-type">${typeLabel(type)}</span><span>${paths}</span></div>`;
  }).join("");
}

function updateControlButtons() {
  if (!state.pauseEl) return;
  const paused = state.currentJobStatus === "paused";
  const label = paused ? "Resume" : "Pause";
  const glyph = paused ? "pi-play" : "pi-pause";
  if (!state.pauseEl.querySelector(`.${glyph}`)) {
    state.pauseEl.innerHTML = `<i class="pi ${glyph}" aria-hidden="true"></i>`;
  }
  state.pauseEl.title = label;
  state.pauseEl.setAttribute("aria-label", label);
  // The server refuses to pause the naming-model download (it cannot resume).
  state.pauseEl.style.display =
    state.currentJobType === "naming-model-download" || state.currentJobType === MODEL_DOWNLOAD_JOB ? "none" : "";
  paintStatus();
}

function resetEta() {
  state.etaSecPerItem = null;
  state.etaLastSample = null;
}

/* Track a smoothed seconds-per-file rate. Per-file cost swings hard \u2014 a cached
   sidecar is instant, hashing a 6GB checkpoint is not \u2014 so the raw rate is fed
   through an EWMA instead of being used directly. */
function sampleEta(current, total, status) {
  if (status === "paused") {
    // Drop the anchor so the paused stretch is never counted as work time.
    state.etaLastSample = null;
    return;
  }
  if (!total || current >= total) return;

  const now = Date.now();
  const prev = state.etaLastSample;
  if (!prev) {
    state.etaLastSample = { at: now, done: current };
    return;
  }
  const finished = current - prev.done;
  if (finished <= 0) return; // Still on the same file \u2014 keep the current estimate.

  const secPerItem = (now - prev.at) / 1000 / finished;
  state.etaLastSample = { at: now, done: current };
  state.etaSecPerItem =
    state.etaSecPerItem === null
      ? secPerItem
      : ETA_SMOOTHING * secPerItem + (1 - ETA_SMOOTHING) * state.etaSecPerItem;
}

function etaSecondsRemaining(current, total) {
  if (state.etaSecPerItem === null || !total || current >= total) return null;
  const budget = state.etaSecPerItem * (total - current);
  // Subtract time already burned on the in-flight file so the estimate ticks down
  // between completions instead of sitting still.
  const inFlight = state.etaLastSample ? (Date.now() - state.etaLastSample.at) / 1000 : 0;
  return Math.max(0, budget - inFlight);
}

function formatEta(seconds) {
  if (seconds === null) return "estimating\u2026";
  const s = Math.round(seconds);
  if (s < 10) return "finishing up";
  if (s < 60) return `~${s}s left`;
  const minutes = Math.floor(s / 60);
  if (minutes < 10) return s % 60 ? `~${minutes}m ${s % 60}s left` : `~${minutes}m left`;
  if (minutes < 60) return `~${minutes}m left`;
  const hours = Math.floor(minutes / 60);
  return minutes % 60 ? `~${hours}h ${minutes % 60}m left` : `~${hours}h left`;
}

function updateProgress(current, total, visible) {
  if (!state.progressFillEl) return;
  if (state.progressOn && !visible) {
    // The job's result stays out for a few seconds, then the pill goes.
    state.flashUntil = Date.now() + STATUS_FLASH_MS;
    clearTimeout(state.flashTimer);
    state.flashTimer = setTimeout(paintStatus, STATUS_FLASH_MS + 50);
  }
  state.progressOn = visible;
  paintStatus();
  const safeTotal = Math.max(0, Number(total || 0));
  const safeCurrent = Math.max(0, Number(current || 0));
  const pct = safeTotal > 0 ? Math.min(100, Math.round((safeCurrent / safeTotal) * 100)) : 0;
  state.progressFillEl.style.strokeDashoffset = String(RING_LENGTH * (1 - pct / 100));
  state.progressWrapEl.classList.toggle("is-spin", visible && safeTotal <= 0);
  state.progressTextEl.textContent = safeTotal > 0 ? `${pct}%` : "";
  state.progressEtaEl.textContent = visible && safeTotal > 0 ? etaText(safeCurrent, safeTotal) : "";
}

function etaText(current, total) {
  if (state.currentJobStatus === "paused") return "paused";
  if (state.currentJobType === MODEL_DOWNLOAD_JOB) return "";
  return formatEta(etaSecondsRemaining(current, total));
}

/* The floating status pill: a running job's text and progress; when it ends, its
   result for a few seconds. An error stays, in the error colour, until the next
   job starts or it is dismissed. The last check's facts are behind the ⓘ. */
function setStatus(message, level = "info") {
  if (level === "error") state.errorText = message;
  else state.jobText = message;
  paintStatus();
}

function paintStatus() {
  if (!state.rootEl) return;
  // A check shows on its button, when the button is on screen (Updates and Issues).
  const checkJob = (state.currentJobId ? state.currentJobType : state.lastJobType) === "check-updates";
  const view = statusRowView({
    running: state.progressOn,
    jobText: state.jobText,
    errorText: state.errorText,
    flash: Date.now() < state.flashUntil,
    onButton: checkJob && showsResults(),
  });
  paintCheckButton();
  // Screen readers get the error from the alert region, which takes no room.
  setText(state.statusEl, state.errorText);
  state.jobBarEl.classList.toggle("is-hidden", !view.visible);
  state.jobControlsEl.inert = !view.controls;
  // On its way out the pill keeps what it says: emptied, it would shrink first.
  if (!view.visible) return;
  setText(state.jobTextEl, view.text);
  state.jobTextEl.title = view.text;
  state.jobTextEl.classList.toggle("is-error", view.level === "error");
  // Parts come and go inside the floating pill only: the list never moves.
  const show = (el, on) => el.classList.toggle("is-off", !on);
  show(state.progressWrapEl, view.progress);
  show(state.progressTextEl, view.progress);
  show(state.progressEtaEl, view.progress);
  show(state.jobControlsEl, view.controls);
  show(state.rootEl.querySelector("#cu-dismiss"), view.dismiss);
}

function clearError() {
  if (!state.errorText) return;
  state.errorText = "";
  paintStatus();
}

function extractFilename(path) {
  const i = Math.max(path.lastIndexOf("/"), path.lastIndexOf("\\"));
  return i >= 0 ? path.substring(i + 1) : path;
}

function getSetting(id, fallback) {
  const value = app.extensionManager.setting.get(id, fallback);
  return value ?? fallback;
}

function setSetting(id, value) {
  app.extensionManager.setting.set(id, value);
}

/* A setting was changed, here or by ComfyUI as it registers them. */
function onSettingChanged(key, value) {
  // Only a choice made here is sent: the backend picks the model itself after a download.
  if (key === "namingModel") state.namingModelDirty = String(value ?? "") !== state.syncedNamingModel;
  scheduleSettingsSync();
  if (key === "matureMode") onMatureModeChanged();
}

async function hydrateSettingsFromBackend() {
  try {
    const data = await getJson("/warp-studio/updater/config");
    const values = settingsFromConfig(data.config || {});
    state.treatSidecarsAsInstalled = values.treatSidecarsAsInstalled;
    state.savedArchiveFolder = savedArchiveFolder(data);
    state.matureMode = values.matureMode;
    state.syncedNamingModel = values.namingModel;
    if (values.namingModel && !state.namingModels.includes(values.namingModel)) state.namingModels.push(values.namingModel);
    state.syncedLocalAI = localAiText(values);
    for (const [key, value] of Object.entries(values)) setSetting(SETTINGS[key], value);
    state.namingModelDirty = false;
    state.roots = data.effectiveRoots || {};
    state.suspendSettingsSync = false;
    return true;
  } catch (error) {
    console.warn("Civitai updater: failed to load settings; changes will not be saved until the page is reloaded", error);
    return false;
  }
}

function scheduleSettingsSync(immediate = false) {
  if (state.suspendSettingsSync) return;
  clearTimeout(state.settingsSyncTimer);
  state.settingsSyncTimer = setTimeout(syncSettingsToBackend, immediate ? 0 : 300);
}

/* One save at a time: a request that arrives mid-save runs once more when it settles,
   so the older save cannot finish last and overwrite the newer settings. */
let settingsSyncRunning = false;
let settingsSyncPending = false;

async function syncSettingsToBackend() {
  if (settingsSyncRunning) {
    settingsSyncPending = true;
    return;
  }
  settingsSyncRunning = true;
  try {
    await syncSettingsOnce();
  } finally {
    settingsSyncRunning = false;
    if (settingsSyncPending) {
      settingsSyncPending = false;
      if (!state.suspendSettingsSync) syncSettingsToBackend();
    }
  }
}

const namingModelSetting = () => String(getSetting(SETTINGS.namingModel, "") || "");

async function syncSettingsOnce() {
  const payload = configFromSettings((key, fallback) => getSetting(SETTINGS[key], fallback));
  const apiKey = String(getSetting(SETTINGS.apiKey, "") || "");
  if (apiKey !== HIDDEN_KEY) payload.apiKey = apiKey;
  if (state.namingModelDirty) payload.namingModel = namingModelSetting();
  try {
    onSettingsSaved(payload, await postJson("/warp-studio/updater/config", payload));
  } catch (error) {
    console.warn("Civitai updater: failed syncing settings", error);
  }
}

function onSettingsSaved(payload, data) {
  if (state.treatSidecarsAsInstalled !== null && state.treatSidecarsAsInstalled !== payload.treatSidecarsAsInstalled) {
    state.cacheFilesChanged = true;
  }
  state.treatSidecarsAsInstalled = payload.treatSidecarsAsInstalled;
  if ("namingModel" in payload) {
    // A pick made while this save was in flight still needs its own save.
    if (namingModelSetting() === payload.namingModel) state.namingModelDirty = false;
    state.syncedNamingModel = payload.namingModel;
  }
  const localAI = localAiText(payload);
  if ("namingModel" in payload || localAI !== state.syncedLocalAI) {
    state.syncedLocalAI = localAI;
    // The Rename view says whether the new naming model is usable.
    if (state.resultMode === "rename") state.renameView?.refresh();
  }
  state.roots = data.effectiveRoots || state.roots;
  // A refused folder is not in the answer: the ⋯ menu stops offering it.
  const folderBefore = state.savedArchiveFolder;
  state.savedArchiveFolder = savedArchiveFolder(data);
  // The cards name the archive drive and offer Archive only with a folder.
  if (state.savedArchiveFolder !== folderBefore) {
    state.archiveOnline = true;
    renderResults();
    checkArchiveDrive();
  }
  if (data.pathWarnings?.length) {
    const warning = data.pathWarnings.join(" ");
    console.warn("Civitai updater:", warning);
    setStatus(warning, "error");
  }
  if (state.rootEl) {
    renderRoots();
    renderCacheInfo();
  }
}

function shortDate(isoString) {
  if (!isoString) return "";
  const date = new Date(isoString);
  const two = (number) => String(number).padStart(2, "0");
  return `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
}

function timeAgo(isoString) {
  const ms = Date.now() - new Date(isoString).getTime();
  const minutes = Math.floor(ms / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  return `${days}d ago`;
}

function escapeHtml(text) {
  return String(text)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

/* navigator.clipboard exists only in secure contexts, and ComfyUI is often
   served over plain HTTP on a LAN address, where it is undefined and the
   call would throw. Fall back to the selection-based copy there. */
async function copyToClipboard(text) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // fall through to the legacy path
    }
  }
  try {
    const scratch = document.createElement("textarea");
    scratch.value = text;
    scratch.setAttribute("readonly", "");
    scratch.style.position = "fixed";
    scratch.style.opacity = "0";
    document.body.appendChild(scratch);
    scratch.select();
    const copied = document.execCommand("copy");
    scratch.remove();
    return copied;
  } catch {
    return false;
  }
}

const COPIED_MS = 2500;

function copyPathTitle(path) {
  return `${path}\nClick to copy the path; click again to show it in its folder.`;
}

/* A file name link: the first click copies its path ("Copied ✓"); a second
   click while that shows opens the folder with the file selected. */
async function copyOrReveal(target, path, jobId) {
  if (!target || !path || target.dataset.cuPending) return; // a copy or an open is on its way
  // The link's own text, kept once: the temporary texts never replace it.
  if (target.dataset.cuName === undefined) target.dataset.cuName = target.textContent;
  const name = target.dataset.cuName;
  const show = (text, state) => {
    clearTimeout(target._cuCopiedTimer);
    target.textContent = text;
    target.dataset.cuCopied = state;
    target._cuCopiedTimer = setTimeout(() => {
      target.textContent = name;
      delete target.dataset.cuCopied;
    }, COPIED_MS);
  };
  const again = Boolean(target.dataset.cuCopied); // "Copied ✓" (or "Copy failed") still shows
  clearTimeout(target._cuCopiedTimer);
  target.textContent = name;
  delete target.dataset.cuCopied;
  target.dataset.cuPending = "1";
  try {
    if (again) {
      if (jobId) await revealFile(path, jobId);
    } else {
      const copied = await copyToClipboard(path);
      show(copied ? "Copied ✓" : "Copy failed", copied ? "1" : "error");
    }
  } catch (error) {
    setStatus(error?.message || String(error), "error");
    show("Can't open the folder", "error");
  } finally {
    delete target.dataset.cuPending;
  }
}

function isTabVisible() {
  return Boolean(state.rootEl && state.rootEl.offsetParent !== null);
}

const openPreview = (item) =>
  openLightbox(item, { escapeHtml, formatDate: shortDate, loadLocal: fetchLocalPreview });

async function getJson(path) {
  const response = await api.fetchApi(path, { headers: guardHeaders() });
  if (!response.ok) throw new Error(await errorMessage(response));
  return response.json();
}

async function postJson(path, payload, signal) {
  const response = await api.fetchApi(path, {
    method: "POST",
    headers: guardHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(payload),
    signal,
  });
  if (!response.ok) throw new Error(await errorMessage(response));
  return response.json();
}

// The shared previews belong to one job's results: drop them when it changes
// (or the results are cleared), so a poll's re-render reuses them instead.
function syncLocalPreviewCache() {
  if (state.localPreviewJobId === state.checkJobId) return;
  for (const url of state.localPreviewUrls) URL.revokeObjectURL(url);
  state.localPreviewUrls.clear();
  state.localPreviewCache.clear();
  state.localPreviewJobId = state.checkJobId;
}

// A listed file's preview that lives next to it on disk. Resolves to an object
// URL, or null when the server has none. Pass a set to own the URL yourself.
function fetchLocalPreview(path, urls = state.localPreviewUrls) {
  if (!state.checkJobId || !path) return Promise.resolve(null);
  const shared = urls === state.localPreviewUrls;
  if (shared) syncLocalPreviewCache();
  if (shared && state.localPreviewCache.has(path)) return state.localPreviewCache.get(path);
  const jobId = state.checkJobId;
  const request = (async () => {
    try {
      const response = await api.fetchApi("/warp-studio/updater/local-preview", {
        method: "POST",
        headers: guardHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ jobId, path }),
      });
      if (!response.ok) return null;
      const url = URL.createObjectURL(await response.blob());
      // Its job's previews were dropped while this was in flight.
      if (shared && state.localPreviewJobId !== jobId) {
        URL.revokeObjectURL(url);
        return null;
      }
      urls.add(url);
      return url;
    } catch {
      return null;
    }
  })();
  if (shared) state.localPreviewCache.set(path, request);
  return request;
}

async function errorMessage(response) {
  try {
    const data = await response.json();
    if (data && typeof data.error === "string" && data.error) return data.error;
  } catch {
    // fall through to the generic status message
  }
  return `HTTP ${response.status}`;
}

function injectStyles() {
  if (document.getElementById("ws-updater-styles")) return;
  const style = document.createElement("style");
  style.id = "ws-updater-styles";
  style.textContent = `${fieldStyles(WIDE_SETTINGS, MEDIUM_SETTINGS)}\n${PANEL_CSS}`;
  document.head.appendChild(style);
}
