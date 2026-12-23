# Changelog

All notable changes to this project will be documented in this file.

## [1.4.1] - 2026-12-23

### Fixed

- **A Warp takes the output of ComfyUI's If/Else Switch.** The run was refused with "Linked input … has type 'COMFY_MATCHTYPE_V3'", although ComfyUI allows the link. The same goes for any other node that passes its input through

## [1.4.0] - 2026-12-22

A full review of the code: many fixes, less waiting in the places that waited for nothing, and a panel that can be read at the sidebar's default width.

### Security

- **The Gallery no longer downloads a file Civitai's scan flagged.** Updates and the new-model box refused one already; Download on a Gallery card did not look

### Changed

- **Editing the text in Prompt + LoRAs no longer reloads the model.** ComfyUI took the model for a new one after every edit and loaded all its weights again. Now it loads them again only when a LoRA, its weight or its file changes
- **Enter in a LoRA or prompt box is a line break again.** After a `/`, Enter took the grey suggestion, so a `// note` or `//// Section` line could put a LoRA you never chose into the text. Enter now takes a suggestion only once you have walked the list with the arrows; Tab takes it as before. A slash inside a word (`black/white`) or a second one starts no search
- **A model file is read for its hash once.** Files Civitai doesn't know (your own trainings), or that it couldn't be asked about, were read again by every check, minutes for a checkpoint. The hashes are now kept in `hashes.json` in the updater's data folder until a file changes; **Force rehash** still reads everything
- **Checks are faster**: the delay between models comes only after a model that needed a request, and large libraries are listed and saved faster
- **The Gallery search stays quick with thousands of cards**
- **Renaming a large library is much faster**: applying 1,000 models took 19 seconds and now takes about 4, and Undo after an interrupted run went from minutes to seconds
- **A base model the table doesn't know gets its tag by the rule the table follows** ("Krea 5" becomes `krea-5`), as the new-model box suggests it. Before, the naming model made one up. It is still marked as new, for you to check
- **A download that can't fit on the drive is refused before it starts**, with both sizes. The same goes for Archive and Unarchive
- **An interrupted download goes on where it stopped.** A dropped connection or a busy Civitai (HTTP 429) used to end the download and delete what was there. Now it waits and goes on by itself, up to five tries in a row. If that fails, or ComfyUI is closed, the partial file stays and the next Download of that file goes on from it. Stop still deletes it
- **The Mature content setting applies to the Gallery too.** Blur blurs the pictures of mature models there, Hide leaves the models out and says how many. A model counts as mature when its `.civitai.info` says so
- **The new-model box says when you still have other versions of the model.** A download from a link never replaces anything, but the box did not mention the old version. Now it names it, and **Show in Updates** goes to the model's card, where you can delete or archive it
- **The panel fits the sidebar's default width.** The Gallery shows two cards side by side there instead of one, Updates has room for the version names, and Rename keeps its small pictures and puts the names under their label. Wider, it looks as before
- **The panel is easier to read**: no text is smaller than 10 px, and the grey text is lighter
- **Rename shows only the part of a folder that changes** (`flux-1 → flux.1`), with both paths in the tooltip. After Apply it says only what happened, without the zeros
- **One spelling of the model types everywhere**: LoRA, UNet and VAE in the filters and settings too. "Resolved Roots" in the panel's settings is now "Model folders"
- **A search after a `/` says when nothing matches** instead of staying silent
- **Without a system prompt folder, the Prompt Writer names the place to choose one** (Settings → Warp Studio → Prompt Writer), not the setting's internal name
- **The panel's fonts come with Warp Studio.** They were loaded from Google each time ComfyUI's page opened, which the README's list of contacted hosts did not mention
- **The naming model is no longer taught base codes** (`krea2`, `zit`): tags come from the table and its rule alone. The next dry run asks it about every model once more, because its instructions changed, and a few names may come out different

### Removed

- **The V3 registration** behind `WARPPIPE_ENABLE_V3` and `WARPSTUDIO_ENABLE_V3`: a second copy of every node that was never on by default. The variables do nothing now. Nodes and workflows are unchanged

### Fixed

- **Rename could move the only copy of a model to the Recycle Bin.** When the copy to keep was a link to the other one, or both paths led through a linked folder to the same file, removing the "extra copy" removed the real file. Such a copy is now kept, and the panel says why
- **Rename**
  - When a file is locked in the middle of a rename and the others can't go back, Finish and Undo are offered for them. Before, they stayed half renamed and nothing remembered it
  - Finish after an interrupted Apply now also remembers the names and updates the saved check, as Apply does. An interrupted swap of two names can be finished too
  - A virus scanner that holds the journal for a moment no longer stops Apply
  - A copy marked for removal no longer blocks the good name for the copy that stays, which took a second dry run
  - Nothing is planned to move to another drive, which could never work. Such files are renamed where they are
  - Unticking a file no longer unticks its copies in other folders
  - A version called "FLUX v1.0" was tagged as Flux.2 Klein 9B Base in a library that has a file with the base `FLUX_2_KLEIN_9B_BASE`, and LTX-2 as LTX-2.3. A family's name alone no longer points to another base of it. The next dry run offers the right tag for files named that way
  - The warning about two models with the same name lists only models that really clash
  - A copy of a file that swaps names with another one is removed in the same Apply. It used to stay
- **Names for new releases, downloads and Rename**
  - A version whose name says its base gets that base's tag and folder, also when no file of that base is in the library yet: "v1.0 Ideogram4.6", listed on Civitai as Other, was filed under `other` or as Ideogram 4.0. The box for a pasted link shows that tag from the start
  - Words that tell a version apart no longer vanish unnoticed: "H3 Face Motion v1.0" became "v1". The naming model is asked about them once more
  - When the naming model slips a line and gives a version the name of its neighbour, it is asked again, and the name is marked if it stays wrong
  - The next check names the new releases it already knows once more by these rules
- **Downloads**
  - A finished download no longer fails because a virus scanner is still reading it: it waits up to a minute, and Stop ends the wait
  - A click on Download while a delete runs waits for it instead of failing
  - After a power cut, a file under its final name is complete
  - A job that couldn't start no longer blocks every later one until ComfyUI is restarted
- **Updates and Gallery**
  - When the panel loses contact with ComfyUI it keeps trying instead of giving up after a few seconds
  - Starting a check keeps the base filters you had ticked
  - A double-click on a row's Delete no longer confirms the question it just asked
  - Esc in the search closes the field and keeps its text. Before, the text was gone while the list stayed filtered by it
  - "Check again?" opens in the middle of the page, not in its top left corner
  - The first number on a card is no longer cut off (18k downloads showed as 1)
  - A check that ended because ComfyUI was restarted no longer says "Scan complete"
  - Checkpoints and diffusion models carry their own label in the Gallery instead of `LoRA`, and two files of the same name in both folders each get a card
  - Open in Explorer, the settings and Choose source no longer hold up ComfyUI while a sleeping drive answers
- **Choose source** takes a link without `https://`, finds Hugging Face files with spaces or special characters in their names, stops reading the file when you close the box, and links a file even when its old preview is in use
- **Prompt + LoRAs**
  - "Move into the list" switched on LoRAs you had commented out. They now arrive switched off
  - The Gallery recognises a LoRA whose tag holds a folder or `.safetensors`, and each of several tags on one line. A click there changes only that LoRA
  - The search after a `/` also opens when you type on quickly while ComfyUI is busy
- **Prompt Writer**
  - The **✨ AI Prompt Writer** button shows in Nodes 2.0. It was cut off there, so the Prompt Writer could not be opened
  - An image is no longer lost when you remove another one while it uploads
  - A failed request is no longer deleted by the next one you send, and a request you stop stays in the chat when you have already typed something else
  - What you type before the chats are loaded is kept
  - Send to ComfyUI is one step of undo, and undo no longer leaves the node green
  - Stop pressed right after sending really keeps the request from going out
  - A key file that can't be read is no longer overwritten by the next key you save, and one saved by an editor with a byte order mark is read
  - A model server on your own PC is reached directly also when Windows has a proxy set. The same goes for naming, which asks ComfyUI's own queue
- **A pasted copy of the active Warp Send no longer takes over** from the original
- **Warp Send, Warp Compare and Save Image (Civitai)** keep what they showed after an undo or a switch of tabs, activating a Send is one step of undo, and with more than 32 runs queued the first ones keep their before image

## [1.3.1] - 2026-12-20

A security update. Two of the four fixes matter if you start ComfyUI with `--listen`, the other two if you use workflows or model packs from other people.

### Security

- **System prompts are read only from the folder you chose on the PC running ComfyUI.** With `--listen`, every device on your network can change ComfyUI's settings, the prompt folder and the chosen prompt included. If no folder had been chosen yet, opening the Prompt Writer on the PC made the one in the settings the folder other devices may read. And the PC itself read a changed folder: the text of the prompt it used went into your chats, which other devices can read. That way another device could get at `.txt` files anywhere on the PC. If the Prompt Writer now asks you to choose the folder, do it once in Settings on the PC running ComfyUI (empty the field, then enter it again). With `--multi-user`, all users now share that one folder
- **A shared workflow can no longer send your local AI server to an address.** The hidden node that asks the naming model took any message a workflow held, also one naming a picture by its address, which some AI servers then fetch: a page on your network, for example. It now takes only text
- **A key saved for a model server on your PC opens only that server to other devices.** Once a key for `localhost` was saved, another device could have the Prompt Writer call any port on the PC. The key is now kept with its port. If you use such a server from another device, save its key once more on the PC running ComfyUI
- **A preview picture can't start another program.** Pillow, which reads pictures, starts Ghostscript (if you have it) for a PostScript file, even one called `.png`. Previews that came with a model or from Civitai are now read only as PNG, JPEG, WEBP or GIF

## [1.3.0] - 2026-12-20

Download a new model from its Civitai link with the name and folder filled in, name models with an AI you already run (LM Studio, Ollama, llama.cpp), and choose which listing a file belongs to. Base models have new, readable tags such as `z-image-turbo`: the next Rename dry run proposes to move your files into folders named after them. Nothing moves until you press Apply, and **saved workflows then need their LoRAs and models picked again**.

### Changed

- **Python 3.10 is the new minimum**, as it is ComfyUI's own. Warp Studio is now tested on 3.10, 3.13 and 3.14; 1.2.1 is the last version for Python 3.9
- **Models are grouped by base type, not by name prefix.** A base type is a set of models with one design, text encoder and VAE, so their LoRAs load on each other (SDXL, Pony, Illustrious and NoobAI are four types that cross over; Z-Image Turbo is one). Every base model on Civitai's list (124) is in a researched table of 107 types. The Updates list groups by type, and Warp Pipe's LoRA browser groups by type and marks a LoRA as fitting when it is the same type or one the model takes LoRAs from. A LoRA with no base in its sidecar gets its type from a folder named after a tag
- **Base codes are readable tags made by one rule**: `z-image-turbo`, `krea-2`, `flux.2-klein-9b`, `sdxl`. A tag you type in the Rename panel still wins, then the table's tag, then a tag learned for a base the table does not know. The library remembers the bases it has met, so the Base codes list shows them. An old `base_codes.json` is backed up once to `base_codes.before-types.json`
- **The renamer moves files into folders named after their new tag**, in a library kept one folder per tag: `Lora\zit` becomes `Lora\z-image-turbo`, including files it does not rename and model files without Civitai info (listed as "No Civitai info"), and a type split out of a shared folder gets its own. In such a library a folder that is the home of one base follows its tag whatever its name (`Lora\Characters` → `Lora\illustrious`), unless that name is already a type's tag: NoobAI LoRAs that are most of `Lora\pony` split out to `Lora\noobai`, and the Pony LoRAs and your own trainings stay. A folder named after an old tag that no base carries any more sends what is left in it to the new tag's folder, so a re-sort left half done is finished by the next dry run; a file in the folder of its own tag stays there. A file that keeps its own name (not on Civitai, its release gone, not the release's main file) takes the current tag for the old code it ends in as it moves, or where it sits in the folder of a current tag, when that tag is certain: the code became one tag (`(krea2)` becomes `(krea-2)`) or the file's own info names the base of one of its tags, and the rest of its name stays. A file whose old code was two types' (`flux2k9b`) and whose own info does not say which is never guessed, wherever it is and whatever was applied beside it: every dry run lists it under Needs a look and leaves it where it is (also a file without Civitai info, listed for this wherever it is), until you decide it on its line, which is kept for that file: pick one of the tags its code became (the file is renamed to end in it and filed like that tag's files) or keep it as it is, and Ask again undoes either; renaming it to end in the right tag works too. A file that keeps its own name, has Civitai info and ends in a current tag is filed like a named file of that tag beside it (a folder of yours that holds named files keeps it), and leaves a folder that holds no named file and is no home, which is what an Apply leaves of an old folder, for its tag's home or a folder of that tag that holds files, never a new one: so such a renamed file leaves the old folder on the next dry run, also after the rest of it was applied. A mixed folder is split on the first dry run, not only once its files were renamed: files that keep their own names and still end in an old code count for no base when the homes are found, and go to the folder of the tag their name ends in when their folder moves. A folder of files that keep a stale tag (your own trainings still ending in `(zit)`) and the model roots never move. The dry run lists each move ("from → to · N files", or "N of M files" when not all are ticked); Apply creates the new folder and removes the old one once it holds nothing but empty folders. A finished re-sort has no Undo: after an interrupted run, Undo puts the files back, recreates the old folder and removes only folders the run made, and `rename_log.jsonl` records every move. **Saved workflows are not rewritten: after the re-sort, the LoRA and model pickers in your saved workflows need re-picking.** This is the cost of the new tags and folders; run the dry run first and read the folder lines
- **Warp Pipe takes a model's type from the tag its name ends in.** The tag is the choice made for the file, so it wins over the base in its sidecar: a LoRA named `(flux.2-klein-9b)` whose Civitai page says Klein 9B Base is listed with the Klein 9B LoRAs. A tag the table does not know leaves the sidecar's base in charge
- **An int8 file comes first when a release has one**, in Download's list and in the new-model box, whatever precision your own file has. Without one the order is as before: the file most like yours, then the main one
- **Paths in the settings can be read.** A path has a line of its own and wraps when it is long; lists (custom paths, Hugging Face authors, ai-toolkit folders) show one entry per line, which the old one-line fields promised and could not do. Short fields are twice as wide

### Added

- **Download a new model from its Civitai link.** The download button in the Gallery and Updates toolbars opens a box: paste a model's link, and it shows the model, its versions and files, and the name and folder it would get. The name is there at once, in Civitai's words, and the naming model then improves it by the rules of Rename (it waits for a running workflow, and the box says so). You can change any part of it. The name you download with is kept as your choice, so later versions and the renamer follow it. The folder is the one that holds your files of that base. In a library kept one folder per tag, a base you have none of gets its own, and when Warp Studio has no tag for a base you can change the suggested one first. The box shows a file you already have (one with a `.civitai.info`) instead of downloading it again, and says before the download when a version costs Buzz. It takes checkpoints, diffusion models, LoRAs, embeddings and VAEs
- **Choose source** on a card in Updates and Issues (its ⋯ menu) and in the Gallery. Civitai's hash lookup gives the first upload of a file, often a repost by a stranger (the official Qwen Image 2.1 weights were listed as 8stepmafia's, as Qwen 2). The dialog lists every listing that holds exactly this file, by its SHA256, on Civitai and on Hugging Face, the current one marked, and takes a link you paste. A listing is linked only if it holds the file; its info and preview replace the old ones, and later checks and rehashes keep the choice instead of looking the file up again. A Hugging Face file is linked without update checks, with the repo's base where it names one
- `tools/check_base_types.py` compares the table with Civitai's current list of base models and says which are missing (with the tag the rule would give) and which are gone
- **Name models with an AI you already run**: the naming model can now be a local AI server (LM Studio, Ollama, any OpenAI-compatible one) or llama.cpp with a `.gguf` file, started and ended by Warp Studio. Qwen4, which ComfyUI can't load yet, works this way. Naming still takes turns with your workflows in ComfyUI's queue, and nothing leaves your PC

### Fixed

- **A LoRA made for another base model is orange as soon as a workflow opens.** Prompt + LoRAs coloured its tags before it knew which base the model has and did not look again, so the warning came only with the next key you pressed. It now also follows when you pick another model in the loader
- **A helper file is no longer offered its listing's releases.** A checkpoint's page on Civitai often carries optional files: a VAE, a text encoder, a LoRA for that encoder. Each was shown as an old version of the checkpoint, so Updates offered a LoRA the next checkpoint build, and Download would have put it in the LoRA folder. A file counts as a helper when its folder doesn't fit the listing's type and Civitai doesn't type it as the model. A checkpoint build uploaded as "Other" is still the checkpoint. A helper you own no longer hides a release of the model or turns its card into a VAE. Saved results change with the next check
- **The info file of a file found by its hash describes that file.** When a release has several files, the hash was written onto the first one, so the info file of a VAE could name the checkpoint or a workflow
- **Open in Explorer and Choose source in a card's ↗ menu work again.** Picking an entry only closed the menu: closing it took the focus away, which closed it a second time, and that error stopped the pick
- **Open in Explorer works on a card with a new release.** An Updates card shows the new version first, which isn't downloaded yet, so the entry was greyed on every card. It now shows your own file of that model, and its tooltip names it; it is greyed only when no version is on your drives. In a panel left open while ComfyUI restarted it said "job not found"; the panel now loads the saved results and opens the folder
- **A Flux 3 Klein file from Hugging Face is Flux.3 Klein.** Black Forest Labs names its repos `flux-3-image-klein`: the word "image" hid Klein, and Choose source gave the files the online-only Flux.3 as their base. A repo's name now never gives a file an online-only base, and is read again without "image" when nothing else fits
- **A file linked to Hugging Face keeps its base when renamed.** Its version name is the repo's file name (`flux-2-klein-9b-fp8`), which the renamer read as naming another base and so filed Flux.2 Klein 9B weights under `flux.2-klein-9b-base`. Only a Civitai version's own name can name another base now
- **A found file with no base keeps its tag.** Info found on Hugging Face or civarchive often names no base model; the new name then had no tag and was flagged as a new base code (`lightx2v - lightning 4step (qwen-2.1)` became `lightx2v - qwen image 2.1 lightning`), or versions named after their files kept an old code from their names. The tag now comes from the folder when it is named after a current tag, else from the tag the file's name ends in, never an old code; a hint says so, which alone leaves the row ticked
- **A found file whose name you applied leaves Needs a look.** A file named from the info found on Hugging Face or civarchive stayed under Needs a look on every dry run, even once its name was applied and nothing would change. Now it is listed under Unchanged, still labelled Found; a found file whose name would change still starts unticked
- **Apply locks a model's name only from files named after Civitai or by you.** A file that keeps its own name (its release is gone, or the naming model could not tell its versions apart) no longer locks the model's title and creator to its own words, which made the next dry run rename the model's other files after it. Versions named after their files keep those names per file once applied, or once another file of the model is: the next dry run lists them unchanged (found elsewhere, no longer under Needs a look) instead of renaming them after the model. A title you type for such a model is locked like any other
- **A base code that is only dots or ends in a dot or a space is refused.** A code names its base's folder too, and Windows does not keep such a name as written: `...` is the folder above, `x.` is `x`
- The naming model list no longer offers text encoders that can't write: MiniMax H3's Qwen3-VL 32B wrote garbage and a Qwen3 8B without its output layer crashed. Qwen3 and Qwen3-VL files are marked as weak for names
- A naming job that ComfyUI doesn't finish in time is taken out of the queue instead of holding up your own jobs

## [1.2.1] - 2026-12-11

### Security

- **The Gallery's pictures are refused under the wrong host name too**, like every other Warp Studio route, while ComfyUI listens only on this computer. Before, a web page that pointed its own name at your computer (DNS rebinding) could load a model's preview picture and learn which model files you have

### Fixed

- **A Warp Send shows only its own workflow's run**: with two workflow tabs that each hold a Send of the same name, a run queued in one tab showed its live preview and its result in the other tab's Send as well. Each tab keeps its own
- **On Linux, a rename clash names only the files that really clash**: the panel compared file names without regard to capitals, so it could name a file that differs only in them. It compares names the way the PC's disks do
- **A base model code is not saved while a job runs**: saving one during a dry run or an apply could change names under the running job. The panel says "A job is already running." and keeps what you typed
- **Two saves of one data file at the same time no longer share a temporary file**, which could leave the file half-written

## [1.2.0] - 2026-12-05

### Security

- **Delete, Archive, Unarchive, Download, downloading the naming model, and applying or recovering a rename work only in a browser on the PC running ComfyUI.** With `--listen`, every device on your network could use them before. From another device, or through a reverse proxy or tunnel, they answer "Only on the PC running ComfyUI." Settings saved from another device are saved without their folder changes. `WARP_STUDIO_TRUSTED_HOSTS` does not lift this
- **Warp Studio's routes refuse a request sent to the wrong host name** while ComfyUI listens only on this computer (the default, without `--listen`). Only `localhost`, an IP address, or a name listed in the environment variable `WARP_STUDIO_TRUSTED_HOSTS` (comma-separated) is answered. This stops a web page from pointing its own name at your computer (DNS rebinding). If you open a loopback-only ComfyUI through a tunnel or reverse proxy under a host name, set that variable to the name and restart ComfyUI. With `--listen`, this check does not apply
- **Archive, Unarchive and Delete take only a model's own files**: the weights, its info and data files, and its pictures and videos. Another file that shares the model's name, such as `x.cmd` beside `x.safetensors`, stays where it is
- **The Prompt Writer keeps its keys and its prompt folder to this PC**: saving a provider key works only on the PC running ComfyUI, and a model server at this PC's own address is used without a saved key only from there. The system prompt folder may not be a network share. Another device may read only the folder chosen in Settings on this PC, whatever ComfyUI's setting says
- **Each action checks its own input where it acts**: Delete refuses a file outside the model folders, the Civitai client fetches only from Civitai over HTTPS (redirects included), the naming model is downloaded only from Hugging Face over HTTPS, and the Prompt Writer opens only `http:` and `https:` addresses
- **A rename the panel would refuse is refused by the server too**: a new name with a path separator, `..`, an empty name, a reserved name, or a row flagged as blocking is not applied, whoever sends it
- **Preview images from fallback sources are limited**: an image with too many pixels is dropped, and only PNG, JPEG, WEBP and GIF are decoded

### Added

- **Gallery cards look like Civitai's**: the picture fills the card, with a pill for the type and base (**LoRA | Krea 2 +2** when the model also covers other bases), the creator with their avatar, the title and version, then downloads, comments, Buzz tipped and likes. The number you sort by is brighter. Check for Updates fills these in from what it already asks Civitai, so run one check after updating
- **An Add button on every Gallery card** (**+**, under the pill) puts the model into the prompt. For a LoRA, pressing it again parks the LoRA and once more turns it back on, and the button shows which, with a check mark or a pause sign. An embedding or a model that is in already can't be added twice. Pressing the picture no longer changes anything, and the ✓/○ mark is gone
- **Choose which Prompt + LoRAs node the Gallery adds to**: with several in the workflow, the Gallery's head shows **Adds to** and the node, and lists the nodes by their group's name, bookmarked groups first. With none chosen, the first one is the target, so a click always lands in the node the button names
- **Only** and the base, for example **Only Krea 2**, beside it lists only the LoRAs made for the model wired into that node. It is on until you turn it off, and that is remembered
- **Group by Category** and a **Categories** filter in the Gallery, from Civitai's own category tag (Character, Style, Concept, Clothing, Poses …). Models a check hasn't seen go under **No category**. A LoRA is never filed under Civitai's "base model" category: its next category tag is used
- **A removed model says whether its creator is still on Civitai**: "Removed from Civitai. X still has models there.", "… X has no models there any more." or "… There's no account named X there any more." One question per creator per check, and only when the model's info file names the creator
- **New releases are named before you download them**: Check for Updates ends with a naming phase, where the naming model names each new release, one call per model, and the button reads "Naming 3 of 25". A release keeps the creator and title of your own file of that model, so the AI picks only the version, and a code for a base that has none yet. The row shows the name the file will get, and Download uses it. Names are kept per release, so a later check names only what came out since; releases you are not interested in are not named. **Stop** ends only the naming: the check's results and the names made so far stay. The first check after updating names every new release, which can take several minutes
- **Download lists a release's files when it has several**: each file's precision, size and the part of its name that differs. The one most like your own file of that model comes first, marked "like" with your version. A file Civitai hasn't hashed, or that its scan flagged, is greyed with the reason, and the server refuses a flagged file. For a checkpoint or UNet release with several files, the picked file's precision goes into the name ("v1.0 int8"). A release with one file still downloads in one click
- **Archive and Unarchive** move a version between this drive and the archive folder, into the same folder on the other side. The weights are copied and checked against the SHA-256 in their info file, the sidecars are copied beside them, and only then do the originals go to the Recycle Bin. Nothing is overwritten or renamed, and a failed or stopped move leaves the original as it was. When the Recycle Bin refuses the original (ComfyUI has it loaded), both copies stay and the row says so. Moves run in the download queue, with the same ring
- **Delete on the archive drive**: an archived row's Delete sends the file and its sidecars to that drive's recycle bin. A network drive without one deletes it for good

### Changed

- **Updates and Issues are Gallery-style cards**: a large 3:4 picture with the type and base, a ↗ menu, the creator and their avatar, the title and Civitai's numbers, then one row per version, new, saved, archived and deleted. The creator and title are your own, from your newest file of the model named `creator - title - …`, else Civitai's, and the **Name** sort follows them. A row shows its file's `version (base)`. No text wraps: a long one ends in "…" and shows whole in its tooltip
- **A card's ↗ opens a menu** for the version the card shows: **Open in Explorer** for its file (greyed, with the reason, when that release isn't downloaded) and **Open on civitai.red** for that version's page
- **Every version has its own picture and line**: each row has a thumbnail, and hovering, tapping or tabbing to a row switches the picture, the base and the line over it to that version: "New · date · not downloaded", "Saved · date · file name", "Archived · date · on Z:", or in Issues the row's problem. A card with more than one new release says "2 new"
- **Hide is now Not interested**, beside Download, and a hidden release comes back with **Show again** under **Show hidden**. A row's buttons sit in two fixed places: Download and Not interested for a new release, Delete and Archive for a file on this drive, Delete and Unarchive for one in the archive
- **Replace is gone from the cards**: download the new version, try it, then delete the old one
- **Nothing jumps any more when a job starts or ends**: the job's progress floats in a pill at the bottom of the panel, with a ring, the percentage, the time left, Pause and Stop. When the job ends it shows the result for a few seconds and goes. An error stays in the pill, in amber, until you dismiss it or start the next job
- **Check for Updates shows its own progress**: while a check runs the button reads "Checking 491 of 746" and fills from the left, and the **⋯** beside it becomes **Stop**. When it ends, the button shows the result for a few seconds. The pill shows a check only on tabs without the button. The cards not re-checked yet are dimmed until they are, instead of a small Provisional tag
- **Check for Updates on fresh results asks first** whether to check every file again (**Check again** or **Keep these**), instead of quietly showing the saved results
- **The tabs, Filter, Sort, search and ⋯ are icons**: each tab shows its icon and its count, with its name in the tooltip. A dot on Filter or search says it is narrowing the list
- **A card's versions** sit in a small pill like the type pill, and open a list in the panel's own menu style. The list names each file by its version, else its own title, instead of Civitai's shared title, and a long name shows whole
- **A download shows in its own button**: a clock while it waits, a ring that spins while it starts, fills as it downloads and spins again while the file is checked, then a check mark. The bar along the row is gone
- **A deleted file keeps its row, marked Deleted**, until the next check, even after a restart. Its release is offered as new again
- **Download, Not interested, Delete, Archive, Unarchive, Stop and Cancel are icon buttons**, each with a tooltip, and so are Delete, Download, Cancel and Stop in the Gallery. A failed download or move shows why in place of the version name, with **Retry**, instead of opening a line under the row
- **Delete asks in words**: after the first click, "Click again to delete" shows in red, in the row's status line on the Updates cards and over the picture on the Gallery cards, until it lapses
- **An archived file Civitai no longer has says Error or No match**, with "archived" after the date and the lookup's message in the tooltip. It still stays out of the Issues tab
- **An archive drive that isn't connected greys out what needs it**: archived rows say "Z: offline", and their Delete and Unarchive, and Archive on this drive's rows, stay in place but greyed, with "Z: isn't connected". The panel asks the drive again every 10 seconds while it is open, and at once when you press a greyed button
- **Files Hugging Face, ai-toolkit or civarchive identified are no longer Issues**: they keep the **Found** label, now with a neutral dot. A 404 is still an issue
- The sidebar label is **Studio**, on one line, with a new icon: rings drawing into a tunnel
- **A Warp bundle travels in the node's output**: it no longer expires after an hour or gets evicted when many warps exist, and its models are freed when ComfyUI drops the output. A downstream Warp copies the bundle before adding its own inputs, so an upstream output is never changed
- **`<lora:name>` loads at weight 1.0**, as in A1111. The tag is removed from the prompt text like any other, and the editor colours, counts and nudges it like any other tag
- **A LoRA that fails to load stops the run** with an error naming the LoRA, instead of a warning in the log and a picture made without it
- **Check for Updates tells a failure from "No match on Civitai"**: when Civitai is rate-limiting, rejects the API key or is down, the file shows as an error. When Civitai sends `Retry-After`, the check waits that long (1 to 120 seconds), and all pending lookups wait together
- **Scan and Check for Updates refuse to start while an interrupted rename waits** for Finish or Undo, because they would record the temporary names. Finishing or undoing a rename, Delete and editing a rename decision cannot overlap a running job or each other: a second tab gets "busy"
- **Prompt Writer chats are merged when saved**, chat by chat, so two ComfyUI tabs no longer overwrite each other's chats. A chat you delete in one tab stays deleted
- **On Linux, file names that differ only in letter case are different files** throughout the updater: rename, delete, archive and duplicates. Windows and macOS behave as before
- **The Gallery and the model lists work when ComfyUI is served under a URL sub-path**, for example behind a reverse proxy at `/comfy/`

### Fixed

- **Check with archive keeps the last results when a folder of the archive can't be read**, for example when the network drive drops out during the listing, instead of saving a listing with whole folders missing
- **A download on a base model with no code yet is named like the rest**: it takes the AI's code, says so in its row, and keeps that code for the base's next downloads. When your library keeps one folder per base, it goes into a new folder named after the code. Before, it kept Civitai's file name beside the version you had
- **Undo after an interrupted rename restores chained, swapped and three-way renames.** An interrupted Delete can be finished, and Undo no longer says a file is in the Recycle Bin when it was never moved there
- **Moving a file to the Recycle Bin is checked**: if the file is still there afterwards, the step is reported as failed instead of done
- **Saved-image metadata**: an upscaler is no longer credited as the checkpoint, LoRAs from a switched-off second list are left out, and in a JPEG the generation info is written to the Exif block where A1111-style readers look
- **Reasoning text no longer ends up in the prompt** when a model sends only a closing `</think>`
- **Prompt Writer timeouts give the normal timeout message** on Python 3.9
- **The migration from WarpPipe and Civitai Updater no longer copies back files you deleted** when an earlier start hit an error. It retries only the items that failed
- **A naming job removed from ComfyUI's queue is reported** instead of waited on forever, and `--listen ::` is handled
- **A late reply from an earlier Rename dry run no longer replaces the rows of the current one**
- **Settings saved in quick succession arrive in order**, so an older save can no longer overwrite a newer one
- **A creator's avatar that fails to load falls back to their initial** on the Updates cards
- **The Prompt Writer leaves a picture out of a request** when the chosen model is known not to see images, and says so
- **On a ComfyUI that does not say which prompt a preview belongs to, Warp Send shows the preview of the run that is executing**, not the newest one in the queue

## [1.1.0] - 2026-11-23

### Security

- **The Prompt Writer's and the Gallery's routes now need the panel's header**, as the updater's always did. Before, another web page open in the same browser could save a Prompt Writer key, or have ComfyUI send a prompt with pictures from its output folder to an address of that page's choosing. All `/warp-studio/llm/*` routes, `/warp-studio/loras`, `/models`, `/embeddings`, `/loras/missing` and `/model/base` refuse a request without `X-Civitai-Updater: 1`, a cross-site request, and a POST that isn't `application/json`
- **The Prompt Writer sends only to providers you chose**: NanoGPT, a server on this computer, or a host you saved a key for under ⚙. ComfyUI's settings can be changed by other code, so an address there alone is no longer enough. Another provider shows "… has no saved key"; save its key once (any text, for one that needs none) and it works as before. Addresses with a user name, a backslash, `?` or `#` are refused, and so is a redirect from a provider to this computer or the local network
- **Model names stay inside the model folders**: a name with a drive, a leading slash or a `..` step finds nothing, and a lookup that answers with a path outside ComfyUI's folders for that type is refused. This covers `/warp-studio/model/base`, the thumbnails and the LoRA tags in prompts
- **Thumbnails** refuse requests from other sites, so a web page can't use them to learn which models you have (when ComfyUI is opened on this computer or over https; browsers don't say where a request came from over plain http on a LAN), and answer only for a model file's name
- A **Network and privacy** section in the README lists every host Warp Studio talks to and what it sends

### Added

- A **Gallery** tab, first in the sidebar panel: your LoRAs as cards with previews, search, and filters by type and base model.
- A target node: the selected Prompt + LoRAs node, or else the last one you used. The cards' marks show which one. A line shows only when nothing can be added: **Select a Prompt + LoRAs node** or **No Prompt + LoRAs node in this workflow**.
- **A click on a Gallery card goes in three steps**, and never deletes a line. It adds `<lora:name:1.00>` as a new line at the end of the node's LoRA list (✓), parks it as `// <lora:…>` (a hollow mark), then switches it on again. The marks follow the list when you edit it by hand. The second-pass list gets the LoRA only when it is on and was the last list you typed in
- **Models and Embeddings** in the Gallery, with a switch at the top. A click on a model sets the selected Load Checkpoint or Load Diffusion Model node; a click on an embedding adds `embedding:name` to the prompt once
- **Stacked versions**: one card per Civitai model per base, with a **n versions ▾** chip to pick one. Its click, marks and Delete act for that version
- **Bands fold** when you click the base header, and stay folded after a reload. The band matching the target node's model is marked **for this workflow** and follows workflow switches
- **A toolbar on every tab**: 🔍, **Filter** and **Sort** in the Gallery; **Filter**, **Sort** and ⓘ in Updates and Issues; **Filter** in Rename. The ⓘ holds when it was last checked, the counts, "Changes detected" and **Check again**. The Gallery's cards use the file's `creator - title - version (base)` name, and the search also finds Civitai's old model name
- **A download clicked while another job runs waits** as "Waiting for the check" (or the dry run, the rename, the metadata fetch, the naming model download) and starts when that job ends. **Cancel** removes it. Waiting downloads are kept in memory, so a ComfyUI restart drops them
- **Browse LoRAs** on a Prompt + LoRAs node opens the panel on the Gallery with that node as the target.
- **Download** and **Replace** on the Updates cards. Downloads run on the server, one at a time, with a queue, **Stop**, progress in the job bar and a SHA-256 check. Replace sends the old version to the Recycle Bin only after the new file is checked and in place. A release in early access shows **Early access**. Most adult models need the Civitai API key.
- **Include downloadable** in the Gallery's **Filter**, offered only when some LoRAs have an info file here but no weights: they show as dimmed cards with **Download**, which puts the file next to the info file under the same name.
- **Delete** on Gallery cards: **Delete?** for four seconds, then the weights and their sidecars go to the Recycle Bin, weights first.
- **A model you downloaded stays in Updates until the next check**, its new version marked **Downloaded**, so the old version can still be removed from the card. It survives a ComfyUI restart.
- **Delete on a card's version rows** in Updates and Issues, for every file on this drive: the same **Delete?** and Recycle Bin as the Gallery. Archived rows and info files alone have none.
- **Check with archive**, in the new **⋯** menu once you set an **Archive Folder** (Warp Studio → Civitai Path Sources). It runs the normal check, then looks up the models you moved to another drive, from their `.civitai.info` files. It takes about 7 minutes more for 1,100 models and only reads: nothing in the archive is written, renamed or deleted. New versions of archived models show in Updates marked **Archived**, with **Download** (to this drive) and **Hide**. The same version on both drives is listed in Issues as **Duplicate**, and an info file left on this drive for a model in the archive as **Info only**. The results are kept until the next Check with archive
- **Gallery sorts by Civitai's numbers**: **Most downloaded**, **Most liked** and **Most comments**, with the number on each card. Check for Updates fills them in, so run one check after updating

### Changed

- The sidebar panel is called **Warp Studio**, not Civitai.
- The Browse LoRAs pop-up is gone; the Gallery replaces it.
- The panel has a header with the title and a ⚙. The settings card moved behind the ⚙: model scope, **Force rehash**, **Refetch metadata** and the resolved roots. The subtitle and the Gallery's "Adds to" line are gone, and **Added** is no longer flashed
- **Check for Updates** and **Fetch Missing Metadata** moved to the top of Updates and Issues. On fresh saved results, Check for Updates shows "Results from … ago" with **Check again** for about five seconds. The "cached" pill and the status line are gone
- The job bar sits under the tabs, in every tab, only while a job runs. Errors stay inline
- Updates rows are one line again: **Download**, **Replace** and **Hide** sit at the right end, and a long version name ends in "…"
- **Fetch Missing Metadata** moved into the **⋯** menu next to Check for Updates. The check already writes the info and preview of every file it identifies; the fetch is for files Civitai doesn't serve and for re-fetching existing info
- The Hide list's restore button now says **Unhide**

### Fixed

- The Updates list no longer jumps during a check: the thin loading bar stays off for the reloads a check makes, the list reloads only when the count changes, and unchanged cards stay in place

## [1.0.0] - 2026-11-18

Warp Studio is WarpPipe and Civitai Updater in one package. Nothing looks
different: the nodes, the Prompt Writer, the LoRA browser and the **Civitai**
sidebar panel work as before.

What changed is the name. The package is `warp-studio`. Settings sit under
**Warp Studio** in ComfyUI's settings, and the updater's groups are "Civitai
Network", "Civitai General", "Civitai Path Sources" and so on. HTTP routes start
with `/warp-studio/`, and the updater's with `/warp-studio/updater/`. Data is kept in
`ComfyUI/user/warp-studio/`: on the first start, settings, chats, API keys, the
request log, hashes and the updater's data are copied over from the old packages
(the old files stay where they were). Warp Studio switches itself off, with a
message, while WarpPipe before 5.1.0 or Civitai Updater before 1.10.0 is still
active.

### New for Civitai Updater users

Everything since 1.9.2.

#### Added

- **A Rename view** next to **Updates** and **Issues** renames your model files after their current Civitai releases, as `creator - title - version [precision] (base)`, all lowercase. Precision is given only to checkpoints and UNets, never to LoRAs. It is read from the file, or for a metadata-only entry taken from Civitai's file info when the release has a single main model file. Sidecars, previews and any other file sharing the model's name are renamed with it
- **A local naming model** cleans the names. ComfyUI's built-in **Generate Text** node runs it through ComfyUI's queue, so its jobs show in the queue history. Pick it under **Civitai Rename** in the settings, or download Comfy-Org's `qwen3.5_9b_int8_convrot.safetensors` (9.75 GB) from the view. A ComfyUI without Generate Text cannot run the renamer, and the view says so
- **A dry run** lists every old name next to its new one and changes nothing. You review it, one card per model as in **Updates** (flags, edits, **Keep current name**, **Ask again**, extra copies to remove), and then apply it: the button says what it will do, as in **Rename 12 · remove 2**, and asks once before **Apply**. Edits and applied names are remembered per model; applied names stay locked until **Ask again**
- **Kept, not renamed**: models Civitai no longer serves, the VAE folder, files whose Civitai match is not the release's main model file or whose type does not fit the folder, and anything you keep
- **A rename cut off by a crash or restart** can be finished or undone from the Rename view. Extra copies you remove go to the Recycle Bin, through the new `send2trash` requirement
- **Clashes are asked about once more** before they are flagged: two versions of a model that would get the same name, and two models by one creator that would get the same title under the same base code. Still clashing, the rows are flagged and not ticked
- **The maker of a re-uploaded official model** is read from "originally posted/released ..." lines and the owners of its Hugging Face, GitHub or ModelScope links. An official file whose maker is not found is flagged, so you set the creator yourself; a maker from the description offers **Use <maker>** or **Use <uploader>**
- **Flagged rows** show the model's Civitai title and uploader, and a clash names the other file or model. **Keep this name** is now **Keep current name**
- **A preview fallback** for files Civitai can't serve. **Fetch Missing Metadata** asks other sources in order, and the first answer wins: your own **ai-toolkit** trainings (their sample images), **Hugging Face** authors and repos (matched by file hash) and **civarchive** (by hash; off until you turn it on). A hit writes a preview and fills only the empty fields of the info file; it never replaces a preview you have and never changes a file Civitai identifies. Hashes no source knew are not asked about again for 30 days. The sources are set under **Civitai Preview Fallback** in the settings, and the panel shows where a file was found
- **The renamer names those files too**: a file the preview fallback identified is named from the info it found. These rows start unticked, and a title that runs words together is asked about once more

#### Changed

- A card in **Updates** lists its versions as one list, newest on top. Saved files, new releases and hidden releases are in release-date order, so the newest release no longer sits under the oldest saved file
- The loading spinner and bar are calmer, and the bar stops when the panel is hidden. Cards rise in after a page reload
- There is no backwards compatibility in the renamer: saved workflows and images that use the old names show those models as missing until you re-pick them
- The naming model gets roughly three in four names exactly right on models it has not seen in testing. Review the list before you apply it

### New for WarpPipe users

#### Added

- **The Prompt Writer shows a chat's history as a graph**: the versions stay in the order they were made, numbered v1, v2, v3, with a line graph on their left like git history that shows which version came from which. The version the next request edits has a ring on its dot, and it and its path back to the start are lit. **A click on a dot makes that version the input** of the next request, so the list under **Edit …** holds only that one version, the current prompt and a new prompt
- **Branches fold**: the − beside a version's dot in the graph folds the versions made from it that lead away from where you are working, and its card shows how many (`+2`); + shows them again. The newest version, the one the next request edits and their paths never fold away. Folds are saved with the chat; picking a folded version under **What the next request does** shows it again
- **Hand edits are versions**: typing in the newest version and clicking away keeps what the AI wrote and adds your text as a new version under it (a hollow dot). Until it is sent or written from, more typing changes that hand edit itself
- **Edit current prompt makes the node's prompt a version**: if it is a version of the chat, that version is edited; if it is a tweak of one (at most 60% of the words changed), it becomes a hand edit of it, "in the node"; anything else starts a new line "from" the node (a square dot). So the prompt you edited can be chosen again after **Send to ComfyUI** has replaced it
- **A ⋮ menu on every version** with **Generation info**, **Use as input**, **Retry**, **Recreate** and **Delete**, each with a line that says what it does. **Retry** writes a version the AI wrote again at once, from the same request, and replaces it in place with the same number (not once other versions were made from it; a question or a failure on the way still ends in that version). **Recreate** opens the version's request in a field where it was shown, to change or leave as it is, and writes a new version beside it from the same version and images; it replaces **Change the request**, which went through the input. Both use the model and settings chosen now. **Delete** asks first, in the menu, and removes the version with every version made from it; the other versions keep their numbers
- **Generation info**: everything about how a version came to be, together: what it was made from, when, the model, temperature, thinking level, LoRAs offered and server, its cost, time and tokens, your request and the questions on the way, the prompt it edited, the system prompt's text as it was read for that write, and the thinking. The text is kept once per chat, and the request log still holds only the file's name. Versions from before show the model and the system prompt's name
- **Version titles**: while a version is written, the title model names it in a few words, like a chat: what it shows for a new prompt, what it changes for an edit. A Recreate with the request unchanged keeps the title. Versions from before are named once, in the background, when the Prompt Writer opens after ComfyUI was restarted with this version

#### Changed

- **The ✨ AI button is now ✨ AI Prompt Writer**, centred just above the prompt box in the empty middle of the node's last row of slots, so it no longer covers the text and takes no room from it. On a narrow node it says only **✨ AI**
- **Send to ComfyUI (Group)** (until now **Send to prompt**) is the one button under an open version, named for the group or node chosen under **For**. The rest moved into the version's ⋮, replacing the pencil and the Again arrow
- **Calmer versions**: each version is one line, its number and title, and only one is open at a time; opening one closes the other, and the line you clicked stays where it is. Where a version came from is in the graph and its generation info. Above an open version's prompt, **Request** (your request and the questions on the way, open until you close it), **Changes** (`+38 −12`; replaces **Show changes**) and **LoRAs** (how many were on and how many are suggested), so opening them moves nothing. The LoRA choice in the input is no longer filled in blue
- **The input box** has its settings (images, what the next request does, LoRAs) as a bar along its top and **↑** in the corner of the text, and lines up with the versions above it
- **Version numbers are saved with the chat**, so deleting one leaves a gap instead of renumbering the rest
- **Older chats are converted once when opened**: the node prompt each **Edit current prompt** started from, kept until now only as "The current prompt it edited", becomes a version (or points to the one it equals), so their numbers may shift once. A file converted this way still opens in 5.0.0, which shows the new versions without a request
- **A click outside the Prompt Writer closes it**, like Esc and ×. Only a press that starts and ends outside counts, so selecting text and letting go past the edge leaves it open. Writing goes on, and what you typed is still there when you open it again
- **A version's cost, time, tokens and thinking** are in its generation info, instead of a line at its top
- **Thinking stays closed** while the model writes too; open its switch to watch. Once opened, it stays open while the card updates

#### Fixed

- **An empty chat picked from the list** follows the Prompt + LoRAs you opened the Prompt Writer from, as **New chat** does. It kept the node it was first opened for, so **Edit current prompt** and **Send to ComfyUI** could name another group than the one you came from

---

The changelogs of the two packages before they merged are kept in
[docs/warppipe/CHANGELOG.md](docs/warppipe/CHANGELOG.md) and
[docs/civitai-updater/CHANGELOG.md](docs/civitai-updater/CHANGELOG.md).
