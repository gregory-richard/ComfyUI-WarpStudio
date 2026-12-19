![Warp Studio](assets/registry/banner.png)

# Warp Studio

**Know when your models have a new release. Get it, name it and use it, without leaving ComfyUI.**

Warp Studio puts your model library in ComfyUI's sidebar. It checks your files
against Civitai, downloads the releases you're missing, moves old versions to an
archive and shows every LoRA with its preview. With it come nodes for people who
switch models a lot and like their LoRAs in the prompt. It is WarpPipe and
Civitai Updater in one package.

![The Updates tab: four models with new releases, each with its versions, dates and buttons](assets/docs/panel-updates.webp)

**Your library**

- **[Updates from Civitai](#updates-from-civitai)**: which of your models have a newer release, and one click to get it.
- **[Gallery](#gallery)**: your LoRAs, models and embeddings as cards. **+** puts one into your workflow.
- **[Renaming](#renaming-your-library)**: one naming scheme for every file, proposed by a local model, checked by you.

**Your workflow**

- **[Prompt + LoRAs](#prompt--loras)**: LoRAs are tags in the text, and colours tell you what will load before you queue.
- **[Prompt Writer](#prompt-writer)**: an LLM chat behind every prompt box. Each answer is a version you can compare and send back.
- **[Warp / Unwarp](#one-wire)**: a whole generation in one wire.
- **[Warp Send / Select](#switching-model-groups)**: switch between model groups without moving a wire.
- **[Save Image (Civitai)](#save-image-civitai)**: metadata Civitai reads, so an upload credits the right model and LoRAs.

## Install

```bash
comfy node install warp-studio
```

Or clone `https://github.com/gregory-richard/ComfyUI-WarpStudio` into `ComfyUI/custom_nodes`, run `pip install -r requirements.txt` with ComfyUI's Python, and restart. Python 3.10+, like ComfyUI itself. The registry installs the requirements for you.

Already using WarpPipe or Civitai Updater? Read [how to switch](#coming-from-warppipe-or-civitai-updater) first: the old and new packages must not both be active.

## Updates from Civitai

Open **Warp Studio** in the sidebar and press **Check for Updates**. Every file is
recognised by its SHA-256 hash, so it doesn't matter what it is called. You get a
card for each model with a release newer than yours: what is new, what you have,
and what is in your archive.

| On a version | What it does |
| --- | --- |
| **Download** | Puts the release in its base model's folder, or beside the version you have, and checks it against Civitai's hash. When a release has several files, you pick the precision, and the one most like yours comes first |
| **Not interested** | Hides that release. It isn't offered again unless you ask for it |
| **Archive** / **Unarchive** | Moves a version to another drive and back. The copy is checked before the original goes |
| **Delete** | Sends the file, its info and its preview to the Recycle Bin, after a second click. A drive without a Recycle Bin deletes for good |

- **Checking changes none of your models.** It only writes `.civitai.info` and `.preview.png` files next to them. A download starts only when you click it.
- **New files are named like your old ones.** With a naming model set, a release shows the name it will get, such as `night v4 (krea-2)`, before you download it.
- **New models too.** The download button in the toolbar takes a Civitai link, suggests a name and folder that fit your library, and downloads the file there.
- **Models on another drive count too.** Set an archive folder, and **Check with archive** never offers you a version you already keep there.
- **Early access is marked.** A release that still costs Buzz has a ⚡ badge instead of a download button.
- **Helper files are left alone.** A text encoder or VAE from a checkpoint's page isn't taken for an old version of the checkpoint.
- **Wrong page?** Civitai sometimes credits a repost. **Choose source** in the card's ↗ menu lists every page that holds exactly your file, on Civitai and Hugging Face, and you pick the right one.
- **Missing previews** can also come from Hugging Face, civarchive or the samples of your own ai-toolkit trainings, once you turn these on in the settings.

Models Civitai can't match are listed under **Issues**, with the reason. Most adult
models need a Civitai API key to download: set it under **Settings → Warp Studio →
Civitai Network**. Every button and badge is explained in the
[wiki](WIKI.md#updates-issues-and-rename).

## Gallery

![The Gallery: LoRA cards with previews, grouped by base model](assets/docs/panel-gallery.webp)

Press **+** on a card and the LoRA goes into your Prompt + LoRAs node. Press again
to switch it off without losing its weight, and once more to switch it back on.
Checkpoints and embeddings have a **+** too: it sets the model in your loader, or
adds the embedding to the prompt.

- The LoRAs that fit the model in your workflow come first, or are the only ones shown.
- Cards are grouped by base type: models with the same design, text encoder and VAE.
- Sort by name, by newest, or by Civitai's downloads, likes and comments. Search finds Civitai's name too, even after you renamed the file.
- Several versions of one LoRA share a card.

**Browse LoRAs** on the node opens the Gallery for that node.
[More in the wiki](WIKI.md#the-gallery-tab).

## Renaming your library

Downloads arrive as `WtrClr_Style_XL_v2-000012.safetensors`. The **Rename** tab
gives your whole library one scheme:

```text
creator - title - version [precision] (base)
some_artist - watercolor style - v2 (sdxl)
some_studio - photo mix - v3 fp16 (sdxl)
```

1. **Start dry run** lists every old name next to its new one. Nothing on disk changes.
2. **Review.** Names that need a look come first and start unticked. Edit any part, or **Ask again**.
3. **Apply** renames the ticked files with their info and previews.

The names come from a text model that runs on your own PC; nothing goes to the
cloud. Pick one under **Civitai Rename** in the settings: a text encoder you have,
your own LM Studio, Ollama or llama.cpp (Qwen4 works there), or let the tab
download one (9.75 GB). It gets about three in four names exactly right, so read
the list. Saved workflows that use the old names will show those models as
missing; re-pick them. [How renaming works](WIKI.md#renaming-your-library)

## Prompt + LoRAs

<img src="assets/docs/prompt-node.webp" alt="Prompt + LoRAs with sections, trigger words, a LoRA list and the AI Prompt Writer button" width="650">

The prompt goes on top, the LoRAs in the list below, one per line. The colours
say what will happen before you queue:

| Colour | Means |
| --- | --- |
| cyan | the LoRA was found |
| red | no file by that name |
| orange | made for another base model |
| green | trigger word of a LoRA that is on (dim when it is off) |
| grey | a `//` note, or a LoRA switched off |

`////` starts a section you can fold. `/` completes from your LoRA library, `Tab`
on a tag adds its trigger words, `Ctrl+/` switches lines on and off. A second
list can feed `model_2` for two-pass setups.

## Prompt Writer

![The Prompt Writer: chats on the left, versions with their changes on the right](assets/docs/prompt-writer.webp)

Click **✨ AI Prompt Writer** above any prompt box and say what you want, with
reference images if you like. Every answer becomes a version. Edit it, use it as
the input for the next one, retry or recreate it, or **Send to ComfyUI**.
**Changes** marks what is new and puts the word it replaced small above it, and
each version's **Generation info** shows its request, the prompt it edited, the
model and settings, the system prompt, the cost and the thinking.

- Works with NanoGPT out of the box, or any OpenAI-compatible server (LM Studio, Ollama, llama.cpp).
- The API key stays on the ComfyUI server (`user/warp-studio/llm_keys.json` or `NANOGPT_API_KEY`). It never reaches the browser, a workflow or an image. A key can be saved only in a browser on the PC running ComfyUI.
- Bring your own system prompts: a folder of `.txt` files on this PC, set under Settings → Warp Studio. It can't be a network share. A browser on another device reads only the folder chosen in Settings on this PC.
- It knows your LoRAs for the connected model and can suggest some. Nothing lands in your list until you press **+**.
- Chats are saved in the ComfyUI user folder and keep writing after you close the pop-up.

## One wire

![A Warp bundling three sources into one link, unpacked by Unwarp](assets/docs/warp-unwarp.webp)

A **Warp** takes models, conditioning, latents, prompts and sampler settings. One
link crosses the canvas, and an **Unwarp** gives it all back. Warps chain: one
further down carries everything the first did and adds to it.

## Switching model groups

![Two model groups with a Warp Send each, and a Warp Select in the hub](assets/docs/warp-send-select.webp)

```mermaid
flowchart LR
  subgraph A[Krea 2]
    L1[Loaders] --> W1[Warp] --> S1[Warp Send]
  end
  subgraph B[Z-Image Turbo]
    L2[Loaders] --> W2[Warp] --> S2[Warp Send]
  end
  S1 -. active .-> SEL[Warp Select]
  S2 -. off .-> SEL
  SEL --> U[Unwarp] --> K[Sampler] --> SAVE["Save Image (Civitai)"]
```

Put a **Warp Send** at the end of each model group and one **Warp Select** in the
shared part. Press **activate** on a Send, or pick it in the Select, and only that
group runs. Green runs, red doesn't. If the routing is broken (nothing active, the
active Send muted, two Sends with one name) the queue says so instead of running.

The active Send shows the live preview while it samples
(`--preview-method auto`) and a before/after slider when it is done. Right-click
any image node and **Use as before image** to choose what goes on the left. The
same slider exists as its own node, **Warp Compare**.

## Save Image (Civitai)

Saves PNG or JPEG with the generation info Civitai reads. The `Hashes` field is
what makes an upload link the checkpoint and every LoRA:

```text
a red bicycle by a lake, early morning mist <lora:film-grain-xl:0.8>
Steps: 30, Sampler: dpmpp_2m, Schedule type: karras, CFG scale: 5.0, Seed: 44,
Size: 1024x1024, Model hash: 4c2b8e1f0a, Model: demo-sdxl,
Lora hashes: "film-grain-xl: 3b1f0c2a9d",
Hashes: {"model":"4c2b8e1f0a","lora:film-grain-xl":"3b1f0c2a9d"}, Version: ComfyUI-WarpPipe
```

It also shows what it saved next to the before image, in the same slider.

## Example workflow

<img src="examples/workflow_example_screenshot.png" alt="The example workflow: two model groups feeding one shared pipeline" width="820">

Krea 2 and Z-Image Turbo in one workflow. The image below was made with it and
has the workflow inside: drag it into ComfyUI to open it, or grab the
[JSON](examples/workflow_example.json).

<img src="examples/workflow_example.png" alt="A pixel-art warp pipe made with the example workflow" width="260">

## Coming from WarpPipe or Civitai Updater

1. Install Warp Studio.
2. Update the old package in the Manager, or disable it there. The old and new packages must not both be active: while WarpPipe before 5.1.0 or Civitai Updater before 1.10.0 is still active, Warp Studio switches itself off, with a message, until the old one is updated or disabled.
3. Restart ComfyUI. Your settings, chats, API keys, hashes and the updater's data are copied once into `ComfyUI/user/warp-studio/`. The old files stay where they were.

Don't uninstall Civitai Updater until Warp Studio has started once: your updater data lives in its folder and is copied on that first start.

The nodes, the Prompt Writer and the updater work as before. **Browse LoRAs** now opens the Gallery in the sidebar panel instead of a pop-up, and the panel is now called **Warp Studio**. Settings now sit under **Warp Studio** in ComfyUI's settings, and the updater's groups read "Civitai Network", "Civitai General" and so on. The HTTP routes start with `/warp-studio/`.

## Network and privacy

Warp Studio talks to the internet only for the features below, and only to these hosts:

| Feature | Goes to | What is sent |
| --- | --- | --- |
| Updates, metadata, previews | Civitai (`civitai.com`, `civitai.red`), over https only, redirects included | Your files' SHA-256 hashes and the Civitai ids in their info files. Your Civitai API key, if you set one, goes to Civitai and nowhere else |
| Downloads | Civitai, then the public https download host it redirects to | The file request. The key is dropped when the redirect leaves Civitai, and every file is checked against Civitai's SHA-256 |
| Previews from other sources (off until you set them up) | `huggingface.co`, `*.hf.co`, `civarchive.com`, `c.genur.art` | Hashes, and the author or repo names you entered |
| Prompt Writer | The AI provider in your settings: NanoGPT, a server on this computer, or a provider you saved a key for under ⚙ | Your idea, the chat so far, the LoRAs you picked, the system prompt (a `.txt` from the folder you set) and the pictures you attach. Pictures come only from ComfyUI's input, output and temp folders. A key goes only to the host it was saved for. Plain http only to this computer. Only `http:` and `https:` addresses are ever opened |
| Renaming, and naming new releases | Nothing: it runs a local model through ComfyUI's own queue | |
| Downloading the naming model (only when you press it) | `huggingface.co`, over https only | The file request |

On your computer, Warp Studio reads, moves and deletes files only inside
ComfyUI's model folders, the extra folders you added and the archive folder.
Delete sends them to the Recycle Bin, and the archive is only read until you
press **Archive**, **Unarchive** or **Delete**.

ComfyUI has no login, so keep it off the internet. With `--listen`, every device
on your network reaches it. What changes files still works only in a browser on
the PC running ComfyUI: **Download**, **Archive**, **Unarchive**, **Delete**,
applying a rename, and saving a key for the Prompt Writer. Requests from other
websites are refused. If you open ComfyUI through a tunnel or proxy under its own
name, list that name in `WARP_STUDIO_TRUSTED_HOSTS`. The details are in the
[wiki](WIKI.md#http-api).

## All nodes

| Node | |
| --- | --- |
| 🌀 Warp / Unwarp | Bundle a generation into one link and unpack it again |
| 🌀 Warp Provider | Latent and sampler settings, with size presets for current models |
| 🌀 Prompt + LoRAs | Prompt and LoRAs in one box |
| 🌀 Save Image (Civitai) | Save with metadata Civitai reads |
| 🌀 Warp Send / Warp Select | Pick which model group runs |
| 🌀 Warp Compare | Before/after slider |
| 🌀 Scheduler Adapter for FaceDetailer | KSampler schedulers for FaceDetailer |
| 🚫 Dead End | Takes anything, does nothing. Parks a branch |

The **Warp Studio** sidebar panel is not a node; it is described above.

Each node has its own help behind the `?` in ComfyUI. Everything else, every
input and the HTTP routes are in the **[wiki](WIKI.md)**. What changed, release by
release, is in the [changelog](CHANGELOG.md).

## Credits

Screenshots use demo LoRAs and stand-in images, not anyone's real models. The
Warp Studio panel builds on ideas from
[Stable-Diffusion-Webui-Civitai-Helper](https://github.com/zixaphir/Stable-Diffusion-Webui-Civitai-Helper).
Developed with AI assistance (GPT-5.3-Codex, Claude Opus 4.6, Claude Opus 5).
[MIT License](LICENSE).
