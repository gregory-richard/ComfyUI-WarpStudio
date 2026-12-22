// The Prompt Writer's settings pop-over, behind the gear: everything that is set
// once and then left alone. And the lists it chooses from: models and system prompts.

import { button, el, icon, iconButton } from "./prompt_dom.js";
import { getJson, postJson } from "./prompt_writer_api.js";
import { REASONING_LEVELS, modelLabel, modelPrice } from "./prompt_writer_core.js";
import {
  SETTING_BASE_URL,
  SETTING_MODEL,
  SETTING_REASONING,
  SETTING_SYSTEM_PROMPT,
  SETTING_TEMPERATURE,
  SETTING_TITLE_MODEL,
  baseUrl,
  chosenModel,
  chosenSystemPrompt,
  chosenTemperature,
  chosenThinking,
  chosenTitleModel,
  clampTemperature,
  setSetting,
  urlOrDefault,
} from "./prompt_writer_settings.js";

const lists = { models: [], prompts: [], loading: false, error: "" };
let listsRun = 0;

/** The pop-over's fields, and what is open under them: `models` the list, `peek` a system prompt. */
let panel = null;

export function findModel(id) {
  return lists.models.find((m) => m.id === id) ?? null;
}

/** An answer that could not be fetched, told like one the server refused. */
function orError(asking) {
  return asking.catch((error) => ({ error: String(error?.message ?? error) }));
}

// --- The lists -----------------------------------------------------------------

/** Reads both lists again and draws them. Returns what went wrong, or "". */
export async function loadLists(refreshModels) {
  const run = ++listsRun;
  lists.loading = true;
  lists.error = "";
  if (isOpen()) drawModel();
  const query = `base_url=${encodeURIComponent(baseUrl())}${refreshModels ? "&refresh=1" : ""}`;
  let models;
  let prompts;
  try {
    [models, prompts] = await Promise.all([
      getJson(`/warp-studio/llm/models?${query}`),
      getJson("/warp-studio/llm/system_prompts"),
    ]);
  } catch (error) {
    models = { error: `Model list unreachable: ${error?.message ?? error}` };
    prompts = {};
  }
  if (run !== listsRun) return "";

  if (!models.error) lists.models = Array.isArray(models.models) ? models.models : [];
  if (!prompts.error && Array.isArray(prompts.names)) lists.prompts = prompts.names;
  lists.loading = false;
  lists.error = [models.error, prompts.error].filter(Boolean).join(" · ");
  if (!chosenSystemPrompt() && lists.prompts.length) {
    setSetting(SETTING_SYSTEM_PROMPT, lists.prompts[0]);
  }
  if (isOpen()) {
    drawModel();
    drawPrompts();
  }
  return lists.error;
}

const isOpen = () => !!panel?.root.isConnected;

function drawModel() {
  const { text, price, title = "", isError = false } = modelState();
  panel.model.replaceChildren(
    el("span", { class: "wpw-option-name", text }),
    ...(price ? [el("span", { class: "wpw-option-price", text: price })] : []),
    icon("pi-chevron-down")
  );
  panel.model.title = title;
  panel.model.classList.toggle("is-error", isError);
}

function modelState() {
  const id = chosenModel();
  const model = findModel(id);
  if (model) {
    return { text: model.name || model.id, price: modelPrice(model), title: modelLabel(model) };
  }
  if (!lists.models.length && lists.error) {
    return { text: id || "Model list failed", title: lists.error, isError: true };
  }
  if (!lists.models.length && lists.loading) return { text: "Loading models…" };
  if (id) return { text: `${id} (not listed)`, title: id };
  return { text: "Pick a model" };
}

function drawPrompts() {
  const current = chosenSystemPrompt();
  const names = [...lists.prompts];
  if (current && !names.includes(current)) names.unshift(current);
  const options = names.map((name) => el("option", { value: name, text: name }));
  if (!options.length) options.push(el("option", { value: "", text: "No system prompts" }));
  panel.prompts.replaceChildren(...options);
  panel.prompts.value = current;
}

// --- The model list, under its field --------------------------------------------

/** Type to filter, Enter takes the first. */
function toggleModels() {
  if (panel.models) {
    panel.models.remove();
    panel.models = null;
    return;
  }
  const options = el("div", { class: "wpw-options" });
  const draw = () => {
    const rows = matchingModels(filter.value).map(modelOption);
    if (!rows.length) rows.push(el("div", { class: "wpw-none", text: "No model matches." }));
    options.replaceChildren(...rows);
  };
  const filter = el("input", {
    class: "wpw-field wpw-filter",
    type: "search",
    placeholder: `Filter ${lists.models.length} models`,
    onInput: draw,
    onKeydown: (event) => {
      if (event.key !== "Enter") return;
      const [first] = matchingModels(filter.value);
      if (first) chooseModel(first);
    },
  });
  panel.models = el("div", { class: "wpw-models" }, filter, options);
  panel.modelRow.after(panel.models);
  draw();
  filter.focus();
  options.querySelector(".is-current")?.scrollIntoView({ block: "center" });
}

function matchingModels(typed) {
  const terms = typed.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return lists.models.filter((model) => {
    const hay = `${modelLabel(model)} ${model.id}`.toLowerCase();
    return terms.every((term) => hay.includes(term));
  });
}

function modelOption(model) {
  return el(
    "button",
    {
      type: "button",
      class: `wpw-option${model.id === chosenModel() ? " is-current" : ""}`,
      title: model.id,
      onClick: () => chooseModel(model),
    },
    el("span", { class: "wpw-option-name", text: model.name || model.id }),
    el("span", { class: "wpw-option-price", text: modelPrice(model) }),
    model.vision && icon("pi-eye")
  );
}

/** Pressed in the open list, which closes with it. */
function chooseModel(model) {
  setSetting(SETTING_MODEL, model.id);
  toggleModels();
  drawModel();
  panel.model.focus();
}

// --- The system prompt, read-only under its field --------------------------------

function togglePeek() {
  if (!panel.peek) {
    showPeek();
    return;
  }
  panel.peek.remove();
  panel.peek = null;
}

async function showPeek() {
  panel.peek?.remove();
  const text = el("div", { class: "wpw-peek-text", text: "Loading…" });
  panel.peek = text;
  panel.promptRow.after(text);
  const name = encodeURIComponent(panel.prompts.value);
  // An answer that comes late fills an element that is no longer shown.
  const out = await orError(getJson(`/warp-studio/llm/system_prompt?name=${name}`));
  text.textContent = out.error ?? out.text ?? "";
}

// --- The API key -----------------------------------------------------------------

function showKeyState(state, text, isSet = false) {
  state.textContent = text;
  state.className = `wpw-key-state${isSet ? " is-set" : ""}`;
}

async function refreshKeyState(state) {
  const query = `base_url=${encodeURIComponent(baseUrl())}`;
  const out = await orError(getJson(`/warp-studio/llm/key_status?${query}`));
  if (out.error) {
    showKeyState(state, out.error);
    return;
  }
  showKeyState(state, out.set ? "Key set" : "No key set", !!out.set);
  state.title = out.set && out.source ? `From ${out.source}` : "";
}

/** The field empties as soon as the key is sent: it is never shown again. */
async function saveKey(field, state) {
  const key = field.value;
  field.value = "";
  if (!key.trim()) {
    showKeyState(state, "Type the API key first");
    return;
  }
  const out = await orError(postJson("/warp-studio/llm/key", { base_url: baseUrl(), key }));
  if (out.error) showKeyState(state, out.error);
  else refreshKeyState(state);
}

// --- The fields ------------------------------------------------------------------

function promptField() {
  const select = el("select", {
    class: "wpw-field wpw-prompts",
    onChange: () => {
      setSetting(SETTING_SYSTEM_PROMPT, select.value);
      if (panel.peek) showPeek();
    },
  });
  return select;
}

function serverField(state, reload) {
  const input = el("input", {
    class: "wpw-field",
    type: "text",
    spellcheck: false,
    value: baseUrl(),
    onChange: () => {
      input.value = urlOrDefault(input.value);
      setSetting(SETTING_BASE_URL, input.value);
      // Another server's models, prices and vision marks do not apply here.
      lists.models = [];
      refreshKeyState(state);
      reload(false);
    },
  });
  return input;
}

function keyField(state) {
  const input = el("input", {
    class: "wpw-field",
    type: "password",
    autocomplete: "off",
    placeholder: "Paste a key to save it",
    onKeydown: (event) => {
      if (event.key === "Enter") saveKey(input, state);
    },
  });
  return input;
}

function temperatureField() {
  const input = el("input", {
    class: "wpw-field",
    type: "number",
    min: 0,
    max: 2,
    step: 0.05,
    value: chosenTemperature(),
    onChange: () => {
      const value = clampTemperature(input.value);
      input.value = value;
      setSetting(SETTING_TEMPERATURE, value);
    },
  });
  return input;
}

function thinkingField() {
  const select = el(
    "select",
    {
      class: "wpw-field wpw-prompts",
      title:
        "How much the model may think before it writes. More costs more and takes longer; not every model offers every level.",
      onChange: () => setSetting(SETTING_REASONING, select.value),
    },
    ...REASONING_LEVELS.map(([value, label]) => el("option", { value, text: label }))
  );
  select.value = chosenThinking();
  return select;
}

function titleModelField() {
  const input = el("input", {
    class: "wpw-field",
    type: "text",
    value: chosenTitleModel(),
    title: "Model id that names new chats. Empty keeps the first words of your message.",
    onChange: () => setSetting(SETTING_TITLE_MODEL, input.value.trim()),
  });
  return input;
}

// --- The pop-over ------------------------------------------------------------------

/** One row of the settings: a name, and what sets it. */
function settingRow(name, ...controls) {
  return el(
    "div",
    { class: "wpw-set" },
    el("span", { class: "wpw-set-name", text: name }),
    el("div", { class: "wpw-set-control" }, ...controls)
  );
}

/** The model, the system prompt, the server. `reload(refresh)` reads the lists again. */
export function settingsPanel(reload) {
  const model = el("button", {
    type: "button",
    class: "wpw-field wpw-combo",
    onClick: toggleModels,
  });
  const prompts = promptField();
  const eye = iconButton("pi-eye", togglePeek, "wpw-icon", "Read this system prompt");
  const modelRow = settingRow("Model", model);
  const promptRow = settingRow("System prompt", prompts, eye);
  const root = el(
    "div",
    { class: "wpw-pop wpw-settings" },
    el("div", { class: "wpw-settings-title", text: "Settings" }),
    modelRow,
    promptRow,
    settingRow("Temperature", temperatureField()),
    settingRow("Thinking", thinkingField()),
    settingRow("Title model", titleModelField()),
    serverGroup(reload)
  );
  panel = { root, model, modelRow, prompts, promptRow, models: null, peek: null };
  drawModel();
  drawPrompts();
  return root;
}

function serverGroup(reload) {
  const state = el("div", { class: "wpw-key-state" });
  const key = keyField(state);
  const refresh = () => {
    refreshKeyState(state);
    reload(true);
  };
  refreshKeyState(state);
  return el(
    "div",
    { class: "wpw-set-group" },
    settingRow("Server", serverField(state, reload)),
    el("div", { style: "height: 10px" }),
    settingRow(
      "API key",
      key,
      button("Save", () => saveKey(key, state))
    ),
    el("div", { style: "height: 6px" }),
    settingRow("", state, el("span", { class: "wpw-spacer" }), button("Refresh lists", refresh))
  );
}
