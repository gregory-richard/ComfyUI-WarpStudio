// The updater's settings in ComfyUI: their ids, how each is shown, and how each value and its
// key in the server's config (GET and POST /warp-studio/updater/config) become one another.
// Pure: the panel reads, writes and sends them.

import { listEntries, listField, listSetting, pathField } from "./settings_fields.js";

export const SETTINGS = {
  apiKey: "WarpStudio.Updater.APIKey",
  cacheTtlMinutes: "WarpStudio.Updater.CacheTtlMinutes",
  requestTimeoutSeconds: "WarpStudio.Updater.RequestTimeoutSeconds",
  maxRetries: "WarpStudio.Updater.MaxRetries",
  requestDelayMs: "WarpStudio.Updater.RequestDelayMs",
  treatSidecarsAsInstalled: "WarpStudio.Updater.TreatSidecarsAsInstalled",
  useComfyPaths: "WarpStudio.Updater.PathSources.UseComfy",
  useExtraModelPaths: "WarpStudio.Updater.PathSources.UseExtraModelPaths",
  useCustomPaths: "WarpStudio.Updater.PathSources.UseCustom",
  archiveFolder: "WarpStudio.Updater.ArchiveFolder",
  customCheckpoint: "WarpStudio.Updater.CustomPaths.Checkpoint",
  customLora: "WarpStudio.Updater.CustomPaths.Lora",
  customVae: "WarpStudio.Updater.CustomPaths.VAE",
  customUnet: "WarpStudio.Updater.CustomPaths.UNet",
  customEmbedding: "WarpStudio.Updater.CustomPaths.Embedding",
  matureMode: "WarpStudio.Updater.MatureContent",
  namingModel: "WarpStudio.Updater.NamingModel",
  namingServerUrl: "WarpStudio.Updater.NamingServer.Address",
  namingServerModel: "WarpStudio.Updater.NamingServer.Model",
  llamaServerPath: "WarpStudio.Updater.LlamaCpp.Program",
  llamaModelPath: "WarpStudio.Updater.LlamaCpp.Model",
  fallbackCivarchive: "WarpStudio.Updater.Fallback.Civarchive",
  fallbackHuggingFace: "WarpStudio.Updater.Fallback.HuggingFace",
  fallbackAiToolkitFolders: "WarpStudio.Updater.Fallback.AiToolkitFolders",
  fallbackOwnCreator: "WarpStudio.Updater.Fallback.OwnCreator",
};

const DEFAULT_NAMING_SERVER = "http://127.0.0.1:1234/v1";

// Paths and lists of them get a whole line in ComfyUI's settings, short texts a longer box.
export const WIDE_SETTINGS = [
  SETTINGS.archiveFolder,
  SETTINGS.customCheckpoint,
  SETTINGS.customLora,
  SETTINGS.customVae,
  SETTINGS.customUnet,
  SETTINGS.customEmbedding,
  SETTINGS.llamaServerPath,
  SETTINGS.llamaModelPath,
  SETTINGS.fallbackHuggingFace,
  SETTINGS.fallbackAiToolkitFolders,
  "WarpStudio.PromptWriter.SystemPromptDir", // prompt_writer.js
];
export const MEDIUM_SETTINGS = [
  SETTINGS.apiKey,
  SETTINGS.namingModel,
  SETTINGS.namingServerUrl,
  SETTINGS.namingServerModel,
  SETTINGS.fallbackOwnCreator,
];

/* The settings as ComfyUI registers them. `onChange(key, value)` hears every change, by the
   setting's key above; `namingModelOptions(value)` lists the naming models. */
export function settingDefinitions({ onChange, namingModelOptions }) {
  const setting = (key, section, label, rest) => ({
    id: SETTINGS[key],
    category: ["Warp Studio", section, label],
    onChange: (value) => onChange(key, value),
    ...rest,
  });
  return [
    setting("apiKey", "Civitai Network", "API Key", {
      name: "API Key",
      type: "text",
      defaultValue: "",
      attrs: { type: "password", autocomplete: "off" },
      tooltip: "Optional Civitai API key for restricted resources.",
    }),
    setting("cacheTtlMinutes", "Civitai General", "Cache Duration", {
      name: "Cache Duration (minutes)",
      type: "number",
      defaultValue: 240,
      attrs: { min: 0, max: 10080, step: 30 },
      tooltip: "How long to reuse cached check results before re-checking. 0 = always check fresh.",
    }),
    setting("requestTimeoutSeconds", "Civitai Network", "Request Timeout", {
      name: "Request Timeout (seconds)",
      type: "number",
      defaultValue: 30,
      attrs: { min: 5, max: 300, step: 1 },
    }),
    setting("maxRetries", "Civitai Network", "Max Retries", {
      name: "Max Retries",
      type: "number",
      defaultValue: 4,
      attrs: { min: 0, max: 10, step: 1 },
    }),
    setting("requestDelayMs", "Civitai Network", "Request Delay", {
      name: "Delay Between Models (ms)",
      type: "number",
      defaultValue: 120,
      attrs: { min: 0, max: 3000, step: 10 },
      tooltip: "Small delay between model checks to reduce request bursts.",
    }),
    setting("treatSidecarsAsInstalled", "Civitai General", "Sidecar-only Models", {
      name: "Treat .civitai.info as Installed",
      type: "boolean",
      defaultValue: true,
      tooltip:
        "Count valid .civitai.info files as installed model versions when the weight file is missing.",
    }),
    setting("useComfyPaths", "Civitai Path Sources", "Comfy Defaults", {
      name: "Use Comfy Default Paths",
      type: "boolean",
      defaultValue: true,
    }),
    setting("useExtraModelPaths", "Civitai Path Sources", "Extra Model Paths", {
      name: "Use extra_model_paths.yaml",
      type: "boolean",
      defaultValue: true,
    }),
    setting("useCustomPaths", "Civitai Path Sources", "Custom Paths", {
      name: "Use Custom Paths",
      type: "boolean",
      defaultValue: true,
    }),
    setting("archiveFolder", "Civitai Path Sources", "Archive Folder", {
      name: "Archive Folder",
      type: pathField,
      defaultValue: "",
      tooltip:
        "A folder of models you moved off this drive. Check with archive, under ⋯ in Updates, looks for new versions of them. Archive and Unarchive on a card move a version between this drive and the archive.",
    }),
    setting("customCheckpoint", "Civitai Custom Paths", "Checkpoint", {
      name: "Checkpoint Paths",
      type: listField,
      defaultValue: "",
      tooltip: "Optional extra checkpoint roots. One per line.",
    }),
    setting("customLora", "Civitai Custom Paths", "LoRA", {
      name: "LoRA Paths",
      type: listField,
      defaultValue: "",
      tooltip: "Optional extra LoRA roots. One per line.",
    }),
    setting("customVae", "Civitai Custom Paths", "VAE", {
      name: "VAE Paths",
      type: listField,
      defaultValue: "",
      tooltip: "Optional extra VAE roots. One per line.",
    }),
    setting("customUnet", "Civitai Custom Paths", "UNet", {
      name: "UNet Paths",
      type: listField,
      defaultValue: "",
      tooltip: "Optional extra UNet roots. One per line.",
    }),
    setting("customEmbedding", "Civitai Custom Paths", "Embedding", {
      name: "Embedding Paths",
      type: listField,
      defaultValue: "",
      tooltip: "Optional extra embedding roots. One per line.",
    }),
    setting("matureMode", "Civitai General", "Mature Content", {
      name: "Mature content",
      type: "combo",
      defaultValue: "show",
      options: [
        { value: "show", text: "Show everything" },
        { value: "blur", text: "Blur previews" },
        { value: "hide", text: "Hide mature models" },
      ],
      tooltip:
        "Blur hides the preview image only \u2014 titles stay readable so you can still identify a model. Hide removes mature models from results and reports how many were left out.",
    }),
    // ComfyUI shows the last one defined first; sortOrder puts the choice above its fields.
    setting("namingModel", "Civitai Rename", "Naming Model", {
      sortOrder: 0,
      name: "Naming model",
      type: "combo",
      defaultValue: "",
      options: namingModelOptions,
      tooltip:
        "The AI that proposes the new file names. The files are the text encoders in your text_encoders folders, run by ComfyUI's Generate Text. Or use an AI that runs on this PC outside ComfyUI: set it up in the fields below.",
    }),
    setting("namingServerUrl", "Civitai Rename", "Server Address", {
      sortOrder: -1,
      name: "Local AI server: address",
      type: "text",
      defaultValue: DEFAULT_NAMING_SERVER,
      tooltip:
        "For the naming model 'Local AI server'. Any OpenAI-compatible server on this PC: LM Studio is http://127.0.0.1:1234/v1, Ollama http://127.0.0.1:11434/v1, llama.cpp http://127.0.0.1:8080/v1.",
    }),
    setting("namingServerModel", "Civitai Rename", "Server Model", {
      sortOrder: -2,
      name: "Local AI server: model",
      type: "text",
      defaultValue: "",
      tooltip:
        "The model's name as the server lists it, such as qwen3.5:9b. Empty: the first one it offers.",
    }),
    setting("llamaServerPath", "Civitai Rename", "llama.cpp Program", {
      sortOrder: -3,
      name: "llama.cpp: program",
      type: pathField,
      defaultValue: "",
      tooltip:
        "For the naming model 'llama.cpp, started by Warp Studio'. The full path of llama-server (llama-server.exe on Windows).",
    }),
    setting("llamaModelPath", "Civitai Rename", "llama.cpp Model", {
      sortOrder: -4,
      name: "llama.cpp: model file",
      type: pathField,
      defaultValue: "",
      tooltip:
        "The full path of a .gguf model. For one split into parts, the first part (-00001-of-...).",
    }),
    setting("fallbackCivarchive", "Civitai Preview Fallback", "Civarchive", {
      name: "Look up previews on civarchive",
      type: "boolean",
      defaultValue: false,
      tooltip:
        "Files Civitai can't serve are looked up on civarchive.com by their SHA256 hash. Only the hash is sent.",
    }),
    setting("fallbackHuggingFace", "Civitai Preview Fallback", "Hugging Face", {
      name: "Hugging Face authors and repos",
      type: listField,
      defaultValue: "malcolmrey",
      tooltip:
        "Matched by file hash. Authors (malcolmrey) or repos (owner/name), one per line. Leave empty to skip Hugging Face.",
    }),
    setting("fallbackAiToolkitFolders", "Civitai Preview Fallback", "ai-toolkit Folders", {
      name: "ai-toolkit output folders",
      type: listField,
      defaultValue: "",
      tooltip:
        "Folders that hold your ai-toolkit training runs. Their sample images become previews for your own trainings. One per line.",
    }),
    setting("fallbackOwnCreator", "Civitai Preview Fallback", "Own Creator", {
      name: "Creator of your own trainings",
      type: "text",
      defaultValue: "",
    }),
  ];
}

// --- the server's config ---------------------------------------------------------------

/* The server never sends the API key back: the field shows this instead, and it is never saved. */
export const HIDDEN_KEY = "***HIDDEN***";

/* A kind of setting: what the field shows for a value of the config, and what the config
   gets for a field's value (its fallback, for a setting without one). */
const number = (fallback) => ({
  fallback,
  toField: (value) => Number(value ?? fallback),
  toConfig: Number,
});
const flag = (fallback) => ({
  fallback,
  toField: (value) => Boolean(value ?? fallback),
  toConfig: Boolean,
});
const text = (fallback = "") => ({
  fallback,
  toField: (value) => String(value || fallback),
  toConfig: (value) => String(value || fallback).trim(),
});
const list = (fallback = "") => ({ fallback, toField: listSetting, toConfig: listEntries });

// The settings whose key in the config is their own.
const PLAIN = {
  cacheTtlMinutes: number(240),
  requestTimeoutSeconds: number(30),
  maxRetries: number(4),
  requestDelayMs: number(120),
  treatSidecarsAsInstalled: flag(true),
  useComfyPaths: flag(true),
  useExtraModelPaths: flag(true),
  useCustomPaths: flag(true),
  archiveFolder: text(),
  fallbackCivarchive: flag(false),
  fallbackHuggingFace: list("malcolmrey"),
  fallbackAiToolkitFolders: list(),
  fallbackOwnCreator: text(),
  matureMode: text("show"),
  namingServerUrl: text(),
  namingServerModel: text(),
  llamaServerPath: text(),
  llamaModelPath: text(),
};
// The config's customPaths, and the setting of each.
const CUSTOM_PATHS = {
  checkpoint: "customCheckpoint",
  lora: "customLora",
  vae: "customVae",
  unet: "customUnet",
  embedding: "customEmbedding",
};

const mapEntries = (object, change) =>
  Object.fromEntries(Object.entries(object).map(([key, value]) => change(key, value)));

/* What every setting shows for the server's config, by the setting's key. */
export function settingsFromConfig(config) {
  return {
    apiKey: config.hasApiKey ? HIDDEN_KEY : "",
    ...mapEntries(PLAIN, (key, kind) => [key, kind.toField(config[key])]),
    ...mapEntries(CUSTOM_PATHS, (type, key) => [key, listSetting(config.customPaths?.[type])]),
    namingModel: String(config.namingModel || ""),
  };
}

/* The config the settings ask for. `read(key, fallback)` gives a setting's value. The API key
   and the naming model are the panel's to add: they are sent only when they were set here. */
export function configFromSettings(read) {
  return {
    ...mapEntries(PLAIN, (key, kind) => [key, kind.toConfig(read(key, kind.fallback))]),
    customPaths: mapEntries(CUSTOM_PATHS, (type, key) => [type, listEntries(read(key, ""))]),
  };
}

/* The naming AIs ComfyUI can't run itself, as one text: when it changes, the Rename view asks
   again whether the naming model is usable. */
export const localAiText = (config) =>
  ["namingServerUrl", "namingServerModel", "llamaServerPath", "llamaModelPath"]
    .map((key) => config[key])
    .join("\n");
