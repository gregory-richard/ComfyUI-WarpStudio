import asyncio
import fnmatch
import hashlib
import inspect
import json
import os
import pathlib
import re
import sys
import time
import types
import uuid

import pytest

NODE_IDS = {
    "Warp",
    "Unwarp",
    "Warp Provider",
    "FD Scheduler Adapter",
    "Dead End",
    "Save Image Civitai",
    "Warp Lora Prompt",
    "Warp Send",
    "Warp Compare",
}


class FakeTensor:
    """A batch that only knows its shape; Warp Compare's saving is faked."""

    def __init__(self, shape):
        self.shape = tuple(shape)

    def __len__(self):
        return self.shape[0]


class _Pixels:
    """Just enough array to carry an image through save_images.

    warp_pipe does `np.clip(255.0 * image.cpu().numpy(), 0, 255).astype(np.uint8)`
    and hands the result to Pillow, which these tests fake. Nothing here computes
    anything: it exists so the arithmetic resolves, the same way conftest's numpy
    stub exists so the import does.
    """

    def __init__(self, shape):
        self.shape = tuple(shape)

    def __rmul__(self, _other):
        return self

    __mul__ = __rmul__

    def astype(self, _dtype):
        return self

    def tobytes(self):
        height, width, channels = self.shape
        return bytes(height * width * channels)

    @property
    def __array_interface__(self):
        # One test writes a real JPEG with real Pillow to read its EXIF back.
        # This is the protocol Image.fromarray consumes, so it works without
        # numpy: unsigned bytes, in the shape a black image would have. Strides
        # are given because that is what makes Pillow take the tobytes() route
        # rather than expecting a buffer object.
        _height, width, channels = self.shape
        return {
            "shape": self.shape,
            "typestr": "|u1",
            "strides": (width * channels, channels, 1),
            "data": self.tobytes(),
            "version": 3,
        }


class ImageTensor:
    """What an IMAGE input looks like to the save node: HxWxC, .cpu().numpy()."""

    def __init__(self, shape=(8, 8, 3)):
        self.shape = tuple(shape)

    def cpu(self):
        return self

    def numpy(self):
        return _Pixels(self.shape)


def test_legacy_registration_and_node_contracts(warp_pipe):
    assert set(warp_pipe.NODE_CLASS_MAPPINGS) == NODE_IDS
    assert set(warp_pipe.NODE_DISPLAY_NAME_MAPPINGS) == NODE_IDS

    for node_class in warp_pipe.NODE_CLASS_MAPPINGS.values():
        assert isinstance(vars(node_class)["INPUT_TYPES"], classmethod)
        assert callable(getattr(node_class, node_class.FUNCTION))
        assert len(node_class.RETURN_TYPES) == len(node_class.RETURN_NAMES)

    assert warp_pipe.DeadEnd().dead_end() == ()
    assert warp_pipe.NODE_DISPLAY_NAME_MAPPINGS["Warp Send"] == "🌀 Warp Send"
    assert warp_pipe.NODE_DISPLAY_NAME_MAPPINGS["Warp Compare"] == "🌀 Warp Compare"
    assert "Warp Result" not in warp_pipe.NODE_CLASS_MAPPINGS
    assert warp_pipe.WarpCompare.OUTPUT_NODE is True
    assert warp_pipe.WarpCompare.RETURN_TYPES == ()
    assert warp_pipe.WarpCompare.CATEGORY == "Custom/WarpPipe Nodes"
    assert not getattr(warp_pipe.WarpSend, "OUTPUT_NODE", False)
    assert warp_pipe.WarpSend.RETURN_NAMES == ("warp", "index")


def test_custom_validation_only_bypasses_link_type_checks(warp_pipe):
    for node_class in (warp_pipe.Warp, warp_pipe.FDSchedulerAdapter, warp_pipe.DeadEnd):
        signature = inspect.signature(node_class.VALIDATE_INPUTS)
        assert list(signature.parameters) == ["input_types"]

    assert warp_pipe.Warp.VALIDATE_INPUTS({"image": "IMAGE"}) is True
    assert warp_pipe.Warp.VALIDATE_INPUTS({"sampler_name": ["external_sampler"]}) is True
    assert "expected 'IMAGE'" in warp_pipe.Warp.VALIDATE_INPUTS({"image": "MODEL"})


def test_warp_round_trip_preserves_falsey_values_and_inheritance(warp_pipe):
    first_signal = warp_pipe.Warp().warp(
        prompt_positive="",
        seed=0,
        cfg=0.0,
        sampler_name="euler",
        scheduler="normal",
    )[0]
    second_signal = warp_pipe.Warp().warp(
        warp=first_signal,
        prompt_negative="later",
    )[0]

    values = dict(zip(warp_pipe.Unwarp.RETURN_NAMES, warp_pipe.Unwarp().unwarp(second_signal)))
    assert values["prompt_positive"] == ""
    assert values["prompt_negative"] == "later"
    assert values["seed"] == 0
    assert values["cfg"] == 0.0
    assert values["sampler_name"] == "euler"
    assert values["scheduler"] == "normal"


def test_unwarp_returns_none_for_absent_or_missing_fields(warp_pipe):
    assert all(value is None for value in warp_pipe.Unwarp().unwarp())

    signal = warp_pipe.Warp().warp(model_1=object())[0]
    values = dict(zip(warp_pipe.Unwarp.RETURN_NAMES, warp_pipe.Unwarp().unwarp(signal)))
    assert values["model_1"] is not None
    assert values["sampler_name"] is None
    assert values["scheduler"] is None
    assert values["width"] is None
    assert values["height"] is None


def test_the_signal_carries_the_bundle_and_no_global_holds_it(warp_pipe):
    # A global keyed by id outlived ComfyUI's cache for an hour (keeping models
    # alive) or got pruned under a cached output still pointing at it.
    model = object()
    signal = warp_pipe.Warp().warp(model_1=model, seed=4)[0]

    assert signal["id"]
    assert signal[warp_pipe.WARP_VALUES_KEY] == {"model_1": model, "seed": 4}
    for name in ("warp_storage", "_storage_timestamps", "cleanup_warp_storage"):
        assert not hasattr(warp_pipe, name)


def test_unwarp_reads_the_values_from_the_signal(warp_pipe):
    signal = {"id": "elsewhere", warp_pipe.WARP_VALUES_KEY: {"seed": 9, "cfg": 3.5}}

    values = dict(zip(warp_pipe.Unwarp.RETURN_NAMES, warp_pipe.Unwarp().unwarp(signal)))

    assert values["seed"] == 9
    assert values["cfg"] == 3.5
    assert values["model_1"] is None


@pytest.mark.parametrize("signal", ["not a dict", {"id": "gone"}, {"id": "x", "values": None}])
def test_unwarp_of_a_signal_without_values_warns_and_returns_empty(warp_pipe, caplog, signal):
    with caplog.at_level("WARNING"):
        result = warp_pipe.Unwarp().unwarp(signal)

    assert all(value is None for value in result)
    assert "Warp data not found" in caplog.text


def test_chained_warps_inherit_and_override_without_touching_upstream(warp_pipe):
    upstream = warp_pipe.Warp().warp(model_1="the-model", seed=1, prompt_positive="a portrait")[0]
    before = dict(upstream[warp_pipe.WARP_VALUES_KEY])

    downstream = warp_pipe.Warp().warp(warp=upstream, seed=2, cfg=6.0)[0]

    values = dict(zip(warp_pipe.Unwarp.RETURN_NAMES, warp_pipe.Unwarp().unwarp(downstream)))
    assert values["model_1"] == "the-model"
    assert values["prompt_positive"] == "a portrait"
    assert values["seed"] == 2
    assert values["cfg"] == 6.0
    # ComfyUI hands the same cached upstream output to every later run.
    assert upstream[warp_pipe.WARP_VALUES_KEY] == before


def test_two_runs_of_one_warp_leave_the_earlier_output_intact(warp_pipe):
    # ComfyUI may still hold the first run's output for another consumer.
    node = warp_pipe.Warp()
    first = node.warp(seed=1, prompt_positive="first")[0]
    second = node.warp(seed=2)[0]

    assert first[warp_pipe.WARP_VALUES_KEY] == {"seed": 1, "prompt_positive": "first"}
    assert second[warp_pipe.WARP_VALUES_KEY] == {"seed": 2}
    assert first[warp_pipe.WARP_VALUES_KEY] is not second[warp_pipe.WARP_VALUES_KEY]


def test_provider_parses_presets_and_builds_expected_latent(warp_pipe):
    result = warp_pipe.WarpProvider().provide(
        batch_size=2,
        size_preset="Widescreen | 16:9 | 1920 × 1080 | 2.07 MP",
    )

    assert result[0]["samples"].shape == (2, 4, 135, 240)
    assert result[-2:] == (1920, 1080)


def test_the_latent_says_which_ratio_it_was_made_at(warp_pipe):
    # ComfyUI's samplers resize an empty latent to the model's own grid only
    # when it carries this - EmptyLatentImage sets the same 8. Without it a
    # sixteenth-size model (FLUX.2, MOSS-Image) rendered at twice the size.
    latent = warp_pipe.WarpProvider().provide(size_preset=warp_pipe.DEFAULT_SIZE_PRESET)[0]

    assert latent["downscale_ratio_spacial"] == 8
    assert latent["samples"].shape == (1, 4, 128, 128)


def test_every_preset_suits_a_sixteenth_size_latent(warp_pipe):
    options = warp_pipe.WarpProvider.INPUT_TYPES()["optional"]["size_preset"][0]

    assert options[-1] == "Custom"
    assert len(set(options)) == len(options)
    for label in options[:-1]:
        width, height = warp_pipe._parse_size_preset(label)
        assert width % 16 == 0 and height % 16 == 0, label
        assert f"{width}×{height}" in label


def test_preset_labels_are_short_and_say_size_and_megapixels(warp_pipe):
    for label in warp_pipe.SIZE_PRESETS:
        # Readable in a 280px combo: no column padding, nothing but the size.
        assert "  " not in label
        assert len(label) <= 26, label
        assert re.fullmatch(r"\d+:\d+ · \d+×\d+ · \d\.\d MP", label), label

    assert warp_pipe.DEFAULT_SIZE_PRESET == "1:1 · 1024×1024 · 1.0 MP"
    assert warp_pipe.DEFAULT_SIZE_PRESET in warp_pipe.SIZE_PRESETS


@pytest.mark.parametrize(
    ("saved", "expected"),
    [
        # Exactly as 4.1 wrote them, padding and all.
        ("Portrait (high-res)         |  3:4   |  1152 ×  1536  |  1.77 MP", (1152, 1536)),
        ("Photo portrait (high-res)   |  2:3   |  1024 ×  1536  |  1.57 MP", (1024, 1536)),
        ("Square (SDXL native)        |  1:1   |  1024 ×  1024  |  1.05 MP", (1024, 1024)),
        ("Instagram landscape (hi-res)|  5:4   |  1536 ×  1224  |  1.88 MP", (1536, 1232)),
        # The four that were not multiples of 16 move to the nearest that is.
        ("Instagram portrait (hi-res) |  4:5   |  1224 ×  1536  |  1.88 MP", (1232, 1536)),
        ("Instagram portrait (max)    |  4:5   |  1640 ×  2048  |  3.36 MP", (1632, 2048)),
        ("Photo portrait (max)        |  2:3   |  1368 ×  2048  |  2.80 MP", (1360, 2048)),
        ("Mobile/Stories (Full HD)    |  9:16  |  1080 ×  1920  |  2.07 MP", (1088, 1920)),
        ("Widescreen (1080p)          |  16:9  |  1920 ×  1080  |  2.07 MP", (1920, 1088)),
    ],
)
def test_a_preset_saved_by_an_earlier_version_still_loads(warp_pipe, saved, expected):
    upgraded = warp_pipe.upgrade_size_preset(saved)

    assert upgraded in warp_pipe.SIZE_PRESETS
    assert warp_pipe.SIZE_PRESETS[upgraded] == expected
    assert warp_pipe._parse_size_preset(saved) == expected
    assert warp_pipe.WarpProvider.VALIDATE_INPUTS(saved) is True
    assert warp_pipe.WarpProvider().provide(size_preset=saved)[-2:] == expected


def test_every_old_preset_has_a_place_in_the_new_list(warp_pipe):
    for size in warp_pipe._LEGACY_SIZES.values():
        assert size in warp_pipe.SIZE_PRESETS.values()


def test_validation_refuses_a_preset_nobody_ever_offered(warp_pipe):
    validate = warp_pipe.WarpProvider.VALIDATE_INPUTS

    assert validate(warp_pipe.DEFAULT_SIZE_PRESET) is True
    assert validate("Custom") is True
    assert validate(None) is True  # linked from another node
    assert "unknown size preset" in validate("Poster | 2:1 | 2048 × 1024")
    # Today's labels are left alone, and so is anything unrecognised.
    assert warp_pipe.upgrade_size_preset("3:4 · 1152×1536 · 1.8 MP") == "3:4 · 1152×1536 · 1.8 MP"
    assert warp_pipe.upgrade_size_preset("Poster | 2:1") == "Poster | 2:1"


def test_v3_provider_validates_like_the_legacy_one(warp_pipe_loader):
    warp_pipe = warp_pipe_loader(enable_v3=True)
    old = "Portrait (classic)          |  3:4   |   768 ×  1024  |  0.79 MP"

    assert warp_pipe.WarpProviderV3.validate_inputs(old) is True
    assert "unknown" in warp_pipe.WarpProviderV3.validate_inputs("nonsense")
    latent = warp_pipe.WarpProviderV3.execute(size_preset=old)[0]
    assert latent["downscale_ratio_spacial"] == 8
    assert latent["samples"].shape == (1, 4, 128, 96)


@pytest.mark.parametrize(
    ("width", "height", "batch_size", "exception"),
    [
        (63, 1024, 1, ValueError),
        (1025, 1024, 1, ValueError),
        (1024, 1024, 0, ValueError),
        (1024.0, 1024, 1, TypeError),
    ],
)
def test_empty_latent_rejects_invalid_linked_values(
    warp_pipe, width, height, batch_size, exception
):
    with pytest.raises(exception):
        warp_pipe._create_empty_latent(width, height, batch_size)


def test_scheduler_fallbacks_are_registered_and_coerced(warp_pipe):
    for scheduler in warp_pipe.RES4LYF_SCHEDULERS:
        assert scheduler in warp_pipe.SAFE_SCHEDULERS
        assert scheduler in warp_pipe.comfy.samplers.SCHEDULER_HANDLERS
        assert warp_pipe.coerce_scheduler(scheduler) == scheduler

    assert warp_pipe.coerce_scheduler("unknown") == "karras"
    assert warp_pipe.coerce_sampler("unknown") == "euler"
    assert warp_pipe.coerce_scheduler_fd("AYS SDXL") == "AYS SDXL"


def test_v3_entrypoint_schemas_and_execution(warp_pipe_loader):
    warp_pipe = warp_pipe_loader(enable_v3=True)

    assert hasattr(warp_pipe, "comfy_entrypoint")
    assert not hasattr(warp_pipe, "NODE_CLASS_MAPPINGS")

    extension = asyncio.run(warp_pipe.comfy_entrypoint())
    nodes = asyncio.run(extension.get_node_list())
    schemas = [node.GET_SCHEMA() for node in nodes]

    # Every node, not a subset: registering only some of them under V3 means a
    # saved workflow using one of the others silently fails to open.
    assert {schema.node_id for schema in schemas} == NODE_IDS
    combo_outputs = [
        output for schema in schemas for output in schema.outputs if output.io_type == "COMBO"
    ]
    assert combo_outputs
    assert all(output.options for output in combo_outputs)

    signal = warp_pipe.WarpV3.execute(prompt_positive="hello")[0]
    values = warp_pipe.UnwarpV3.execute(signal)
    assert values[10] == "hello"

    # The V3 copy carries the bundle in the signal just as the V1 node does.
    chained = warp_pipe.WarpV3.execute(warp=signal, seed=5)[0]
    values = dict(zip(warp_pipe.Unwarp.RETURN_NAMES, warp_pipe.UnwarpV3.execute(chained)))
    assert (values["prompt_positive"], values["seed"]) == ("hello", 5)
    assert "seed" not in signal[warp_pipe.WARP_VALUES_KEY]


@pytest.mark.parametrize("enable_v3", [False, True])
def test_package_exports_only_one_registration_path(package_loader, enable_v3):
    package = package_loader(enable_v3=enable_v3)

    # __all__ ordering carries no meaning, so compare membership rather than
    # sequence; the point of this test is which path is exported, not its order.
    if enable_v3:
        assert set(package.__all__) == {"comfy_entrypoint", "WEB_DIRECTORY"}
        assert not hasattr(package, "NODE_CLASS_MAPPINGS")
    else:
        assert set(package.NODE_CLASS_MAPPINGS) == NODE_IDS | {
            "CivitaiUpdaterStatus",
            "WarpStudioNamingAI",
        }
        assert set(package.__all__) == {
            "NODE_CLASS_MAPPINGS",
            "NODE_DISPLAY_NAME_MAPPINGS",
            "WEB_DIRECTORY",
        }


# ---------------------------------------------------------------------------
# Civitai metadata
# ---------------------------------------------------------------------------

RGTHREE_GRAPH = {
    "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "sdxl/base.safetensors"}},
    "2": {
        "class_type": "LoraLoader",
        "inputs": {"lora_name": "style/abstract.safetensors", "strength_model": 0.8},
    },
    "3": {
        "class_type": "Power Lora Loader (rgthree)",
        "inputs": {
            "lora_1": {"lora": "detail.safetensors", "strength": 0.6, "on": True},
            "lora_2": {"lora": "off.safetensors", "strength": 1.0, "on": False},
            "lora_3": {"lora": "None", "strength": 1.0, "on": True},
        },
    },
}


def test_collect_graph_resources_reads_standard_and_stacked_loaders(warp_pipe):
    checkpoint, loras = warp_pipe.collect_graph_resources(RGTHREE_GRAPH)

    assert checkpoint == "sdxl/base.safetensors"
    assert loras == [("style/abstract.safetensors", 0.8), ("detail.safetensors", 0.6)]


def test_collect_graph_resources_tolerates_junk(warp_pipe):
    assert warp_pipe.collect_graph_resources(None) == (None, [])
    assert warp_pipe.collect_graph_resources({"a": "not-a-node"}) == (None, [])
    assert warp_pipe.collect_graph_resources({"a": {"class_type": "X"}}) == (None, [])


def test_extract_lora_tags(warp_pipe):
    tags = warp_pipe.extract_lora_tags("a cat <lora:foo:0.5> and <lora:bar:1.2>")

    assert tags == [("foo", 0.5), ("bar", 1.2)]
    assert warp_pipe.extract_lora_tags(None) == []
    assert warp_pipe.extract_lora_tags("no tags here") == []


def test_build_parameters_matches_a1111_shape(warp_pipe):
    text = warp_pipe.build_civitai_parameters(
        positive="a portrait",
        negative="blurry",
        steps=30,
        sampler_name="dpmpp_2m",
        scheduler="karras",
        cfg=7.0,
        seed=123,
        width=1024,
        height=768,
        model_name="sdxl/base.safetensors",
        model_hash="67ab2fd8ec",
        loras=[("AbstractPainting", 0.8, "df7c757437")],
    )
    lines = text.split("\n")

    assert lines[0] == "a portrait <lora:AbstractPainting:0.8>"
    assert lines[1] == "Negative prompt: blurry"
    assert "Steps: 30" in lines[2]
    assert "Schedule type: karras" in lines[2]
    assert "Size: 1024x768" in lines[2]
    assert "Model hash: 67ab2fd8ec" in lines[2]
    assert "Model: base" in lines[2]
    assert 'Lora hashes: "AbstractPainting: df7c757437"' in lines[2]


def test_build_parameters_does_not_duplicate_existing_tags(warp_pipe):
    text = warp_pipe.build_civitai_parameters(
        positive="a cat <lora:foo:0.5>",
        loras=[("foo", 0.5, "aaaaaaaaaa")],
    )

    assert text.split("\n")[0].count("<lora:foo") == 1


def test_build_parameters_omits_missing_fields(warp_pipe):
    text = warp_pipe.build_civitai_parameters(positive="just a prompt")

    assert "Negative prompt:" not in text
    assert "Lora hashes" not in text
    assert "Steps:" not in text


def test_sidecar_hash_is_preferred_over_rehashing(warp_pipe, tmp_path):
    model = tmp_path / "some_lora.safetensors"
    model.write_bytes(b"pretend weights")
    sidecar = tmp_path / "some_lora.civitai.info"
    sidecar.write_text(
        json.dumps({"files": [{"hashes": {"SHA256": "DF7C757437EF3696E76EE5CC18C06368"}}]}),
        encoding="utf-8",
    )

    # Ten characters, lowercased - the AutoV2 form Civitai indexes on.
    assert warp_pipe.model_autov2(str(model)) == "df7c757437"


def test_falls_back_to_hashing_when_no_sidecar(warp_pipe, tmp_path):
    model = tmp_path / "bare.safetensors"
    model.write_bytes(b"pretend weights")

    expected = hashlib.sha256(b"pretend weights").hexdigest()[:10]
    assert warp_pipe.model_autov2(str(model)) == expected


def test_missing_file_hashes_to_none(warp_pipe, tmp_path):
    assert warp_pipe.model_autov2(str(tmp_path / "nope.safetensors")) is None
    assert warp_pipe.model_autov2(None) is None


def test_save_node_contract(warp_pipe):
    node = warp_pipe.NODE_CLASS_MAPPINGS["Save Image Civitai"]

    assert node.OUTPUT_NODE is True
    assert node.RETURN_TYPES == ()
    hidden = node.INPUT_TYPES()["hidden"]
    assert hidden["prompt"] == "PROMPT"
    assert hidden["extra_pnginfo"] == "EXTRA_PNGINFO"


def test_the_two_embeds_are_separate_switches(warp_pipe):
    # One toggle used to do both. They are wanted apart: the generation info is
    # what a site reads, while the workflow is the whole pipeline, which you may
    # not want to hand over with the picture.
    required = warp_pipe.NODE_CLASS_MAPPINGS["Save Image Civitai"].INPUT_TYPES()["required"]

    assert required["embed_metadata"][0] == "BOOLEAN"
    assert required["embed_workflow"][0] == "BOOLEAN"
    assert required["embed_metadata"][1]["default"] is True
    assert required["embed_workflow"][1]["default"] is True


def test_saving_writes_only_what_was_asked_for(warp_pipe, monkeypatch, tmp_path):
    written = []

    class FakePngInfo:
        def __init__(self):
            self.keys = []

        def add_text(self, key, value):
            self.keys.append(key)

    class FakeImage:
        @staticmethod
        def fromarray(array):
            class Saved:
                def save(self, path, *args, **kwargs):
                    keys = sorted(kwargs["pnginfo"].keys) if "pnginfo" in kwargs else []
                    written.append({"path": path, "keys": keys, "exif": "exif" in kwargs})

            return Saved()

    folder_paths = types.ModuleType("folder_paths")
    folder_paths.get_output_directory = lambda: str(tmp_path)
    folder_paths.get_save_image_path = lambda prefix, out, w, h: (
        str(tmp_path),
        "img",
        1,
        "",
        prefix,
    )
    pil = types.ModuleType("PIL")
    pil_image = types.ModuleType("PIL.Image")
    pil_image.fromarray = FakeImage.fromarray
    pil_png = types.ModuleType("PIL.PngImagePlugin")
    pil_png.PngInfo = FakePngInfo
    pil.Image = pil_image
    pil.PngImagePlugin = pil_png
    for name, module in {
        "folder_paths": folder_paths,
        "PIL": pil,
        "PIL.Image": pil_image,
        "PIL.PngImagePlugin": pil_png,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)

    node = warp_pipe.SaveImageCivitai()
    graph = {"1": {"class_type": "SaveImageCivitai", "inputs": {}}}

    node.save_images(images=[ImageTensor()], embed_metadata=True, embed_workflow=True, prompt=graph)
    node.save_images(
        images=[ImageTensor()], embed_metadata=True, embed_workflow=False, prompt=graph
    )
    node.save_images(
        images=[ImageTensor()], embed_metadata=False, embed_workflow=True, prompt=graph
    )
    node.save_images(
        images=[ImageTensor()], embed_metadata=False, embed_workflow=False, prompt=graph
    )

    assert [w["keys"] for w in written] == [
        ["parameters", "prompt"],
        ["parameters"],
        ["prompt"],
        [],
    ]
    assert all(w["path"].endswith(".png") for w in written)


def test_jpeg_keeps_the_generation_info_but_cannot_keep_the_workflow(
    warp_pipe, monkeypatch, tmp_path
):
    # A real file, read back the way anything else would read it.
    from PIL import Image

    folder_paths = types.ModuleType("folder_paths")
    folder_paths.get_output_directory = lambda: str(tmp_path)
    folder_paths.get_save_image_path = lambda prefix, out, w, h: (
        str(tmp_path),
        "img",
        1,
        "",
        prefix,
    )
    folder_paths.get_filename_list = lambda folder: []
    monkeypatch.setitem(sys.modules, "folder_paths", folder_paths)

    warp = warp_pipe.Warp().warp(prompt_positive="a portrait", seed=123, steps_1=30)[0]
    result = warp_pipe.SaveImageCivitai().save_images(
        images=[ImageTensor()],
        warp=warp,
        file_format="jpeg",
        embed_metadata=True,
        embed_workflow=True,
    )

    saved = result["ui"]["images"][0]["filename"]
    assert saved.endswith(".jpg")

    # UserComment is an Exif-IFD tag; IFD0 is not where readers look for it.
    exif = Image.open(tmp_path / saved).getexif()
    assert 0x9286 not in exif
    comment = exif.get_ifd(0x8769).get(0x9286)
    assert comment[:8] == b"UNICODE\0"
    text = comment[8:].decode("utf-16-be")
    assert text.startswith("a portrait")
    assert "Seed: 123" in text

    # The workflow was asked for and cannot be given, so it says so rather than
    # letting the reader believe the file carries one.
    assert "nowhere to keep a ComfyUI workflow" in result["ui"]["warppipe_note"][0]


def test_the_preview_can_be_turned_off_without_affecting_the_save(warp_pipe, monkeypatch, tmp_path):
    saved = []

    class Saved:
        def save(self, path, *args, **kwargs):
            saved.append(path)

    class FakePngInfo:
        def __init__(self):
            self.keys = []

        def add_text(self, key, value):
            self.keys.append(key)

    folder_paths = types.ModuleType("folder_paths")
    folder_paths.get_output_directory = lambda: str(tmp_path)
    folder_paths.get_save_image_path = lambda prefix, out, w, h: (
        str(tmp_path),
        "img",
        1,
        "",
        prefix,
    )
    folder_paths.get_filename_list = lambda folder: []
    pil = types.ModuleType("PIL")
    pil_image = types.ModuleType("PIL.Image")
    pil_image.fromarray = lambda array: Saved()
    pil_png = types.ModuleType("PIL.PngImagePlugin")
    pil_png.PngInfo = FakePngInfo
    for name, module in {
        "folder_paths": folder_paths,
        "PIL": pil,
        "PIL.Image": pil_image,
        "PIL.PngImagePlugin": pil_png,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)

    node = warp_pipe.SaveImageCivitai()
    shown = node.save_images(images=[ImageTensor()], preview=True)
    quiet = node.save_images(images=[ImageTensor()], preview=False)

    assert len(shown["ui"]["images"]) == 1
    assert quiet["ui"]["images"] == []
    # Both wrote a file; only the reporting differs.
    assert len(saved) == 2


def test_civitai_reads_resources_from_the_hashes_field(warp_pipe):
    # Civitai's own extension writes "Hashes", keyed model / lora:<name>, and
    # links resources from it. "Lora hashes" is A1111's separate convention;
    # writing only that named the checkpoint and credited no LoRA at all.
    text = warp_pipe.build_civitai_parameters(
        positive="a portrait",
        model_name="sdxl/base.safetensors",
        model_hash="8e4eeda70d",
        loras=[("detail tweaker", 0.8, "6f6061f493")],
    )
    field = text.split("Hashes: ")[1].split(", Version")[0]

    assert json.loads(field) == {"model": "8e4eeda70d", "lora:detail tweaker": "6f6061f493"}
    # Kept as well, for anything reading A1111's spelling.
    assert 'Lora hashes: "detail tweaker: 6f6061f493"' in text


def test_a_lora_the_workflow_names_but_does_not_have_is_not_credited(warp_pipe, monkeypatch):
    # A folder renamed or a version replaced leaves the workflow naming a file
    # that is not there. It was never applied, so crediting it would describe an
    # image that was not made.
    module = types.ModuleType("folder_paths")
    module.get_filename_list = lambda folder: ["real.safetensors"]
    module.get_full_path = lambda folder, name: (
        "/models/loras/real.safetensors" if name == "real.safetensors" else None
    )
    monkeypatch.setitem(sys.modules, "folder_paths", module)

    graph = {
        "1": {
            "class_type": "Power Lora Loader (rgthree)",
            "inputs": {
                "lora_1": {"on": True, "lora": "real.safetensors", "strength": 0.5},
                "lora_2": {"on": True, "lora": "vanished.safetensors", "strength": 0.5},
            },
        },
        "9": {"class_type": "SaveImageCivitai", "inputs": {"images": ["1", 0]}},
    }

    text = warp_pipe.SaveImageCivitai().build_metadata(prompt=graph, unique_id="9")

    assert "real" in text
    assert "vanished" not in text


def test_build_metadata_combines_warp_values_and_graph(warp_pipe):
    warp = warp_pipe.Warp().warp(
        prompt_positive="a portrait",
        prompt_negative="blurry",
        seed=123,
        steps_1=30,
        cfg=7.0,
        width=1024,
        height=768,
    )[0]

    text = warp_pipe.SaveImageCivitai().build_metadata(warp=warp, prompt=RGTHREE_GRAPH)

    assert text.startswith("a portrait")
    assert "Negative prompt: blurry" in text
    assert "Steps: 30" in text
    assert "Seed: 123" in text
    assert "Size: 1024x768" in text
    # Names come through even when the files are absent and cannot be hashed.
    assert "<lora:abstract:0.8>" in text
    assert "<lora:detail:0.6>" in text


# A Flux-style graph: a UNet loader, a stacked LoRA loader with one slot off,
# and a second unrelated branch that must not leak into the metadata.
BRANCHED_GRAPH = {
    "10": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux/krea2.safetensors"}},
    "11": {
        "class_type": "Power Lora Loader (rgthree)",
        "inputs": {
            "model": ["10", 0],
            "lora_1": {"lora": "detail.safetensors", "strength": 0.7, "on": True},
            "lora_2": {"lora": "unused.safetensors", "strength": 1.0, "on": False},
        },
    },
    "12": {"class_type": "KSampler", "inputs": {"model": ["11", 0]}},
    "13": {"class_type": "VAEDecode", "inputs": {"samples": ["12", 0]}},
    "20": {
        "class_type": "CheckpointLoaderSimple",
        "inputs": {"ckpt_name": "sdxl/other.safetensors"},
    },
    "21": {
        "class_type": "LoraLoader",
        "inputs": {"model": ["20", 0], "lora_name": "wrong.safetensors", "strength_model": 1.0},
    },
    "99": {"class_type": "Save Image Civitai", "inputs": {"images": ["13", 0]}},
}


def test_unet_loaders_are_detected_not_just_checkpoints(warp_pipe):
    model, _ = warp_pipe.collect_graph_resources(BRANCHED_GRAPH, start_id="99")

    assert model == "flux/krea2.safetensors"


def test_tracing_ignores_branches_that_did_not_make_the_image(warp_pipe):
    _, loras = warp_pipe.collect_graph_resources(BRANCHED_GRAPH, start_id="99")

    assert loras == [("detail.safetensors", 0.7)]


def test_without_a_start_id_the_whole_graph_is_considered(warp_pipe):
    _, loras = warp_pipe.collect_graph_resources(BRANCHED_GRAPH)
    names = [name for name, _ in loras]

    assert "wrong.safetensors" in names


def _folders(monkeypatch, files):
    """Stand in for ComfyUI's folder_paths, with files in named folders."""
    module = types.ModuleType("folder_paths")
    module.get_full_path = lambda folder, name: (
        f"/models/{folder}/{name}" if name in files.get(folder, ()) else None
    )
    monkeypatch.setitem(sys.modules, "folder_paths", module)


def test_a_loader_from_an_unknown_pack_is_still_recognised(warp_pipe, monkeypatch):
    # No ckpt_name, no unet_name, no model_name - an input this code has never
    # heard of. What settles it is that the file resolves in a model folder.
    _folders(monkeypatch, {"checkpoints": {"sdxl/base.safetensors"}})
    graph = {
        "1": {
            "class_type": "SomeoneElsesLoader",
            "inputs": {"the_weights_i_want": "sdxl/base.safetensors"},
        },
        "9": {"class_type": "SaveImageCivitai", "inputs": {"images": ["1", 0]}},
    }

    model, _ = warp_pipe.collect_graph_resources(graph, start_id="9")

    assert model == "sdxl/base.safetensors"


def test_a_lora_is_not_mistaken_for_the_model(warp_pipe, monkeypatch):
    # Both end in .safetensors and neither input is a name this code knows.
    # Where the file lives is what tells them apart.
    _folders(
        monkeypatch,
        {"checkpoints": {"sdxl/base.safetensors"}, "loras": {"some lora.safetensors"}},
    )
    graph = {
        "1": {"class_type": "OddLoader", "inputs": {"weights": "sdxl/base.safetensors"}},
        "2": {"class_type": "OddLoraLoader", "inputs": {"extra": "some lora.safetensors"}},
        "9": {"class_type": "SaveImageCivitai", "inputs": {"a": ["1", 0], "b": ["2", 0]}},
    }

    model, _ = warp_pipe.collect_graph_resources(graph, start_id="9")

    assert model == "sdxl/base.safetensors"


def test_a_name_fed_in_from_another_node_is_found(warp_pipe, monkeypatch):
    # ckpt_name converted to an input and driven by a string node: the loader
    # itself now holds a link, not a name, so the name is found where it is.
    _folders(monkeypatch, {"checkpoints": {"sdxl/base.safetensors"}})
    graph = {
        "1": {"class_type": "StringLiteral", "inputs": {"string": "sdxl/base.safetensors"}},
        "2": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ["1", 0]}},
        "9": {"class_type": "SaveImageCivitai", "inputs": {"images": ["2", 0]}},
    }

    model, _ = warp_pipe.collect_graph_resources(graph, start_id="9")

    assert model == "sdxl/base.safetensors"


@pytest.mark.parametrize(
    ("label", "node", "expected"),
    [
        (
            "ComfyUI's own loader",
            {
                "class_type": "LoraLoader",
                "inputs": {"lora_name": "a.safetensors", "strength_model": 0.8},
            },
            [("a.safetensors", 0.8)],
        ),
        (
            "a stacker numbering its slots",
            {
                "class_type": "LoRA Stacker",
                "inputs": {
                    "lora_name_1": "c.safetensors",
                    "model_str_1": 0.9,
                    "lora_name_2": "d.safetensors",
                    "model_str_2": 0.5,
                    "lora_name_3": "None",
                },
            },
            [("c.safetensors", 0.9), ("d.safetensors", 0.5)],
        ),
        (
            "a loader spelling strength its own way",
            {
                "class_type": "Lora Loader (WAS)",
                "inputs": {"lora_name": "g.safetensors", "lora_model_strength": 1.2},
            },
            [("g.safetensors", 1.2)],
        ),
        (
            "a stacked loader with a slot switched off",
            {
                "class_type": "Power Lora Loader (rgthree)",
                "inputs": {
                    "lora_1": {"on": True, "lora": "e.safetensors", "strength": 0.6},
                    "lora_2": {"on": False, "lora": "off.safetensors", "strength": 1},
                },
            },
            [("e.safetensors", 0.6)],
        ),
        (
            "tags in someone else's prompt node",
            {"class_type": "Power Prompt (rgthree)", "inputs": {"prompt": "a cat <lora:f:0.4>"}},
            [("f", 0.4)],
        ),
    ],
)
def test_loras_are_found_however_the_pack_spells_them(warp_pipe, label, node, expected):
    graph = {"1": node, "9": {"class_type": "SaveImageCivitai", "inputs": {"images": ["1", 0]}}}

    _, loras = warp_pipe.collect_graph_resources(graph, start_id="9")

    assert loras == expected, label


def test_a_switch_contributes_only_the_branch_it_took(warp_pipe):
    # A switch wires every branch and runs one. Walking into the others credits
    # an image with LoRAs from a pipeline it never went through - which is how
    # an upload ends up listing models that are not in the prompt at all.
    graph = {
        "1": {"class_type": "INTConstant", "inputs": {"value": 2}},
        "10": {
            "class_type": "Power Lora Loader (rgthree)",
            "inputs": {"lora_1": {"on": True, "lora": "branch one.safetensors", "strength": 1}},
        },
        "20": {
            "class_type": "Power Lora Loader (rgthree)",
            "inputs": {"lora_1": {"on": True, "lora": "branch two.safetensors", "strength": 0.5}},
        },
        "30": {
            "class_type": "ImpactSwitch",
            "inputs": {"select": ["1", 0], "input1": ["10", 0], "input2": ["20", 0]},
        },
        "9": {"class_type": "SaveImageCivitai", "inputs": {"images": ["30", 0]}},
    }

    _, loras = warp_pipe.collect_graph_resources(graph, start_id="9")

    assert [name for name, _ in loras] == ["branch two.safetensors"]


def test_an_unreadable_switch_still_contributes_everything(warp_pipe):
    # The selector cannot be resolved here, and guessing would drop resources
    # that were really used, so every branch is kept as it always was.
    graph = {
        "10": {
            "class_type": "Power Lora Loader (rgthree)",
            "inputs": {"lora_1": {"on": True, "lora": "one.safetensors", "strength": 1}},
        },
        "20": {
            "class_type": "Power Lora Loader (rgthree)",
            "inputs": {"lora_1": {"on": True, "lora": "two.safetensors", "strength": 1}},
        },
        "30": {
            "class_type": "ImpactSwitch",
            "inputs": {"select": ["99", 0], "input1": ["10", 0], "input2": ["20", 0]},
        },
        "9": {"class_type": "SaveImageCivitai", "inputs": {"images": ["30", 0]}},
    }

    _, loras = warp_pipe.collect_graph_resources(graph, start_id="9")

    assert sorted(name for name, _ in loras) == ["one.safetensors", "two.safetensors"]


def test_the_nearest_loader_is_the_one_recorded(warp_pipe):
    # A refiner in front of a base: the picture came out of the refiner.
    graph = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "base.safetensors"}},
        "2": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": "refiner.safetensors", "hint": ["1", 0]},
        },
        "9": {"class_type": "SaveImageCivitai", "inputs": {"images": ["2", 0]}},
    }

    model, _ = warp_pipe.collect_graph_resources(graph, start_id="9")

    assert model == "refiner.safetensors"


def test_trace_upstream_walks_links(warp_pipe):
    reachable = warp_pipe.trace_upstream(BRANCHED_GRAPH, "99")

    assert {"99", "13", "12", "11", "10"} <= set(reachable)
    assert "20" not in reachable
    assert "21" not in reachable
    # Mapped to how far back each one is, so the nearest loader can be picked.
    assert reachable["99"] == 0
    assert reachable["13"] < reachable["10"]


def test_trace_upstream_handles_unknown_start(warp_pipe):
    assert warp_pipe.trace_upstream(BRANCHED_GRAPH, None) is None
    assert warp_pipe.trace_upstream(BRANCHED_GRAPH, "does-not-exist") is None


# ---------------------------------------------------------------------------
# Prompt + LoRAs
# ---------------------------------------------------------------------------

# Long, foldered names like the ones a real loras folder holds.
LORA_ON_DISK = "sdxl/w4r10ck - detail tweaker (sdxl).safetensors"
OTHER_LORA = "ill/somebody - other thing (ill).safetensors"


@pytest.fixture
def lora_folder(monkeypatch, tmp_path):
    """A loras folder holding one real file with a Civitai sidecar."""
    weights = tmp_path / "detail.safetensors"
    weights.write_bytes(b"weights")
    (tmp_path / "detail.civitai.info").write_text(
        json.dumps(
            {
                "files": [{"hashes": {"SHA256": "ABCDEF0123456789"}}],
                "trainedWords": ["detail tweaker, sharp focus"],
            }
        ),
        encoding="utf-8",
    )

    module = types.ModuleType("folder_paths")
    module.get_filename_list = lambda kind: [LORA_ON_DISK, OTHER_LORA]
    module.get_full_path = lambda kind, name: str(weights) if name == LORA_ON_DISK else None
    monkeypatch.setitem(sys.modules, "folder_paths", module)
    return weights


def test_a_tag_may_name_any_unambiguous_fragment(warp_pipe, lora_folder):
    names = [LORA_ON_DISK, OTHER_LORA]

    assert warp_pipe.resolve_lora_name(LORA_ON_DISK, names) == LORA_ON_DISK
    assert warp_pipe.resolve_lora_name("detail tweaker", names) == LORA_ON_DISK
    assert warp_pipe.resolve_lora_name("w4r10ck - detail tweaker (sdxl)", names) == LORA_ON_DISK


def test_ambiguous_or_unknown_tags_are_skipped(warp_pipe, caplog):
    names = ["a/thing one.safetensors", "b/thing two.safetensors"]

    assert warp_pipe.resolve_lora_name("thing", names) is None
    assert warp_pipe.resolve_lora_name("nothing like this", names) is None
    assert warp_pipe.resolve_lora_name("", names) is None


def test_strip_lora_tags_removes_only_the_tags(warp_pipe):
    # strip_lora_tags is deliberately literal; clean_prompt does the tidying.
    text = "a portrait <lora:foo:0.8> in the rain <lora:bar:1>"

    assert warp_pipe.strip_lora_tags(text) == "a portrait  in the rain "
    assert warp_pipe.strip_lora_tags(None) == ""
    assert warp_pipe.clean_prompt(text) == "a portrait in the rain"


def test_trigger_words_are_split_out_of_the_sidecar(warp_pipe, lora_folder):
    payload = warp_pipe.read_civitai_sidecar(str(lora_folder))

    assert warp_pipe.trigger_words_in(payload) == ["detail tweaker", "sharp focus"]


def test_plan_resolves_the_file_and_never_hashes_it(warp_pipe, lora_folder, monkeypatch):
    # Applying a LoRA needs its path and weight. Hashing it here read whole
    # files before the first image; Save Image (Civitai) does that when it saves.
    monkeypatch.setattr(warp_pipe, "model_autov2", lambda path: pytest.fail("hashed"))

    resolved = warp_pipe.WarpLoraPrompt().plan("a portrait <lora:detail tweaker:0.8>")

    assert resolved == [{"name": LORA_ON_DISK, "path": str(lora_folder), "weight": 0.8}]


def test_the_node_adds_nothing_to_the_prompt(warp_pipe, lora_folder):
    # The LoRA declares trigger words and they are not appended. Putting them
    # in is the writer's own move - Tab on a tag, or the strip - so that they
    # can be read and placed. Some creators write whole sentences there, and
    # sending one nobody chose is not a small addition.
    _, _, prompt, _ = warp_pipe.WarpLoraPrompt().apply(text="a portrait <lora:detail tweaker:0.8>")

    assert prompt == "a portrait"


def test_trigger_words_already_written_are_left_alone(warp_pipe, lora_folder):
    _, _, prompt, _ = warp_pipe.WarpLoraPrompt().apply(
        text="a portrait, sharp focus <lora:detail tweaker:0.8>"
    )

    assert prompt == "a portrait, sharp focus"


def test_a_switched_off_lora_is_not_applied(warp_pipe, lora_folder):
    resolved = warp_pipe.WarpLoraPrompt().plan("a portrait\n// <lora:detail tweaker:0.8>")

    assert resolved == []


def test_the_graph_ignores_a_switched_off_tag(warp_pipe, lora_folder):
    # The graph is the only record once the node carries no warp, so a tag
    # behind a // must not be credited for an image it did not touch.
    graph = {
        "1": {
            "class_type": "Warp Lora Prompt",
            "inputs": {"text": "a portrait\n// <lora:detail tweaker:0.8>"},
        }
    }

    _, loras = warp_pipe.collect_graph_resources(graph)

    assert loras == []


def test_an_unresolvable_tag_fails_the_run(warp_pipe, lora_folder):
    # Generating without a LoRA the prompt asked for gives a wrong image and
    # wrong metadata, so this is louder than a console warning on purpose.
    with pytest.raises(warp_pipe.LoraTagError, match="matches no file"):
        warp_pipe.WarpLoraPrompt().apply(text="a portrait <lora:ghost:1>")


def test_an_ambiguous_tag_names_the_candidates(warp_pipe):
    names = [
        "sdxl/creator - secret sauce (sdxl).safetensors",
        "flux2/creator - secret sauce (flux2).safetensors",
    ]

    with pytest.raises(warp_pipe.LoraTagError) as excinfo:
        warp_pipe.resolve_lora_name("secret sauce", names, strict=True)

    assert "matches 2 files" in str(excinfo.value)
    assert "secret sauce (sdxl)" in str(excinfo.value)


def test_a_folder_prefix_disambiguates(warp_pipe):
    names = [
        "sdxl/creator - secret sauce (sdxl).safetensors",
        "flux2/creator - secret sauce (flux2).safetensors",
    ]

    assert warp_pipe.resolve_lora_name("sdxl/", names) == names[0]
    assert warp_pipe.resolve_lora_name("flux2/creator", names) == names[1]


def test_slash_direction_does_not_matter(warp_pipe):
    # Filenames come back with backslashes on Windows; nobody types those.
    names = [r"sdxl\creator - thing (sdxl).safetensors"]

    assert warp_pipe.resolve_lora_name("sdxl/creator - thing (sdxl)", names) == names[0]
    assert warp_pipe.resolve_lora_name("SDXL/CREATOR - THING (SDXL)", names) == names[0]


def test_lora_tags_in_text_are_found_without_a_warp(warp_pipe, lora_folder):
    # The Prompt + LoRAs node keeps its tags in a text input, so the graph still
    # records them even when its warp output is left unconnected.
    graph = {
        "5": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux/krea2.safetensors"}},
        "6": {
            "class_type": "Warp Lora Prompt",
            "inputs": {"model": ["5", 0], "text": "a portrait <lora:detail tweaker:0.8>"},
        },
        "7": {"class_type": "KSampler", "inputs": {"model": ["6", 0]}},
        "9": {"class_type": "Save Image Civitai", "inputs": {"images": ["7", 0]}},
    }

    text = warp_pipe.SaveImageCivitai().build_metadata(warp=None, prompt=graph, unique_id="9")

    assert "Model: krea2" in text
    # The fragment in the tag is expanded to the real file, then hashed.
    assert 'Lora hashes: "w4r10ck - detail tweaker (sdxl): abcdef0123"' in text


def test_every_node_has_a_documentation_page():
    docs = pathlib.Path(__file__).resolve().parents[1] / "web" / "docs"
    documented = {path.stem for path in docs.glob("*.md")}

    assert NODE_IDS <= documented


def test_save_node_is_idle_when_nothing_is_connected(warp_pipe):
    # Bypassing an upstream branch should leave this node idle rather than
    # failing the whole prompt on a missing required input.
    node = warp_pipe.NODE_CLASS_MAPPINGS["Save Image Civitai"]
    assert "images" in node.INPUT_TYPES()["optional"]
    assert "images" not in node.INPUT_TYPES()["required"]

    # Idle rather than failed - a bypassed branch upstream is a normal reason -
    # but it says so, because a silent success is indistinguishable from a save.
    for empty in (None, []):
        result = warp_pipe.SaveImageCivitai().save_images(images=empty)
        assert result["ui"]["images"] == []
        assert "no file was written" in result["ui"]["warppipe_note"][0]


def test_a_typo_suggests_the_right_file(warp_pipe):
    names = [
        "krea2/loraholic - fake breast slider - v1 (krea2).safetensors",
        "sdxl/w4r10ck - detail tweaker (sdxl).safetensors",
    ]

    with pytest.raises(warp_pipe.LoraTagError) as excinfo:
        warp_pipe.resolve_lora_name(
            "loraholic - fake brest slider - v1 (krea2)", names, strict=True
        )
    assert "loraholic - fake breast slider - v1 (krea2)" in str(excinfo.value)

    # A typo in a short fragment is matched against the name's parts.
    with pytest.raises(warp_pipe.LoraTagError) as excinfo:
        warp_pipe.resolve_lora_name("detial tweaker", names, strict=True)
    assert "detail tweaker" in str(excinfo.value)


def test_apply_to_clip_is_exposed_and_defaults_on(warp_pipe):
    spec = warp_pipe.WarpLoraPrompt.INPUT_TYPES()["required"]["apply_to_clip"]

    assert spec[0] == "BOOLEAN"
    assert spec[1]["default"] is True
    assert spec[1]["label_off"] == "model only"


def test_model_only_leaves_the_clip_untouched(warp_pipe, lora_folder, monkeypatch):
    seen = {}
    sentinel_clip = object()

    def fake_load(model, clip, lora, s_model, s_clip, lora_metadata=None):
        seen["clip_arg"] = clip
        seen["strength_clip"] = s_clip
        return "patched-model", None if clip is None else "patched-clip"

    comfy_sd = types.ModuleType("comfy.sd")
    comfy_sd.load_lora_for_models = fake_load
    comfy_utils = types.ModuleType("comfy.utils")
    comfy_utils.load_torch_file = lambda p, safe_load=True, return_metadata=True: ({}, None)
    # "import comfy.sd" resolves through the parent package, so it needs one.
    comfy_pkg = types.ModuleType("comfy")
    comfy_pkg.__path__ = []
    comfy_pkg.sd = comfy_sd
    comfy_pkg.utils = comfy_utils
    monkeypatch.setitem(sys.modules, "comfy", comfy_pkg)
    monkeypatch.setitem(sys.modules, "comfy.sd", comfy_sd)
    monkeypatch.setitem(sys.modules, "comfy.utils", comfy_utils)

    model, clip, _, _ = warp_pipe.WarpLoraPrompt().apply(
        text="x <lora:detail tweaker:0.8>",
        apply_to_clip=False,
        model="a-model",
        clip=sentinel_clip,
    )

    assert seen["clip_arg"] is None
    assert seen["strength_clip"] == 0.0
    assert model == "patched-model"
    assert clip is sentinel_clip  # untouched


STAMP = time.struct_time((2026, 8, 28, 17, 28, 56, 0, 240, 0))


def test_date_pattern_uses_dotnet_field_letters(warp_pipe):
    # MM is the month, mm the minute - the case is the only thing telling them apart.
    assert warp_pipe.format_date_pattern("yy-MM-dd hh-mm-ss", STAMP) == "26-08-28 17-28-56"
    assert warp_pipe.format_date_pattern("yyyy", STAMP) == "2026"
    assert warp_pipe.format_date_pattern("MM/mm", STAMP) == "08/28"


def test_filename_prefix_expands_date_tokens(warp_pipe):
    assert (
        warp_pipe.expand_filename_prefix("%date:yy-MM-dd hh-mm-ss%", STAMP) == "26-08-28 17-28-56"
    )
    assert warp_pipe.expand_filename_prefix("%date:yyyy%_%date:MM%", STAMP) == "2026_08"


def test_a_prefix_without_tokens_is_untouched(warp_pipe):
    assert warp_pipe.expand_filename_prefix("WarpPipe", STAMP) == "WarpPipe"
    assert warp_pipe.expand_filename_prefix("", STAMP) == ""
    # ComfyUI's own tokens are left for it to expand.
    assert (
        warp_pipe.expand_filename_prefix("shot_%width%x%height%", STAMP) == "shot_%width%x%height%"
    )


def test_slashes_survive_so_subfolders_still_work(warp_pipe):
    assert (
        warp_pipe.expand_filename_prefix("Krea2/%date:yyyy-MM-dd%/x", STAMP) == "Krea2/2026-08-28/x"
    )


def test_characters_illegal_in_a_filename_are_replaced(warp_pipe):
    # A colon is the natural thing to type for a time, and is illegal on Windows.
    assert warp_pipe.expand_filename_prefix("%date:hh:mm%", STAMP) == "17-28"


# ---------------------------------------------------------------------------
# LoRA library index
# ---------------------------------------------------------------------------


def test_filename_parsing_follows_the_collection_convention(warp_pipe):
    parsed = warp_pipe.parse_lora_filename(r"krea2\alejnd77 - real cum - beta (krea2).safetensors")

    assert parsed["folder"] == "krea2"
    assert parsed["creator"] == "alejnd77"
    assert parsed["name"] == "real cum"
    assert parsed["version"] == "beta"
    assert parsed["tagged_base"] == "krea2"


def test_filename_parsing_without_a_version(warp_pipe):
    parsed = warp_pipe.parse_lora_filename(r"krea2\aiguild - galaxyace (krea2).safetensors")

    assert parsed["creator"] == "aiguild"
    assert parsed["name"] == "galaxyace"
    assert parsed["version"] is None


def test_filename_parsing_keeps_extra_middle_parts_in_the_name(warp_pipe):
    parsed = warp_pipe.parse_lora_filename(
        r"ill\suteka434 - hentai comic random generator - full color - v2.0 (ill).safetensors"
    )

    assert parsed["name"] == "hentai comic random generator - full color"
    assert parsed["version"] == "v2.0"


def test_a_filename_with_no_structure_degrades_to_its_stem(warp_pipe):
    parsed = warp_pipe.parse_lora_filename("oddball.safetensors")

    assert parsed["name"] == "oddball"
    assert parsed["creator"] is None
    assert parsed["folder"] == ""


def test_preview_is_found_beside_the_model(warp_pipe, tmp_path):
    model = tmp_path / "thing.safetensors"
    model.write_bytes(b"w")
    assert warp_pipe.lora_preview_path(str(model)) is None

    preview = tmp_path / "thing.preview.png"
    preview.write_bytes(b"not really a png")
    assert warp_pipe.lora_preview_path(str(model)) == str(preview)
    assert warp_pipe.lora_preview_path(None) is None


def test_index_carries_what_the_browser_needs(warp_pipe, lora_folder):
    entries = warp_pipe.lora_index()

    assert {e["id"] for e in entries} == {LORA_ON_DISK, OTHER_LORA}
    detail = next(e for e in entries if e["id"] == LORA_ON_DISK)
    assert detail["folder"] == "sdxl"
    assert detail["creator"] == "w4r10ck"
    assert detail["name"] == "detail tweaker"
    assert detail["triggers"] == ["detail tweaker", "sharp focus"]
    assert detail["has_preview"] is False


def _missing_folder(monkeypatch, tmp_path):
    """A loras folder with one info file and no weights, behind a fake folder_paths."""
    root = tmp_path / "loras"
    (root / "pony").mkdir(parents=True)
    info = root / "pony" / "maker - glow - v1 (pony).civitai.info"
    info.write_text(
        json.dumps(
            {
                "modelId": 101,
                "id": 201,
                "model": {"name": "Glow"},
                "files": [{"name": "glow.safetensors", "primary": True}],
            }
        ),
        encoding="utf-8",
    )
    module = types.ModuleType("folder_paths")
    module.get_folder_paths = lambda kind: [str(root)]
    module.get_filename_list = lambda kind: []
    module.get_full_path = lambda kind, name: None
    monkeypatch.setitem(sys.modules, "folder_paths", module)
    return root, info


def test_missing_index_lists_info_files_without_weights(warp_pipe, tmp_path, monkeypatch):
    _missing_folder(monkeypatch, tmp_path)

    entries = warp_pipe.missing_lora_index()

    assert len(entries) == 1
    entry = entries[0]
    assert entry["missing"] is True
    assert entry["id"] == os.path.join("pony", "maker - glow - v1 (pony).safetensors")
    assert entry["creator"] == "maker"
    assert entry["name"] == "glow"
    assert entry["title"] == "Glow"
    assert entry["kind"] == "loras"
    assert all("missing" not in each for each in warp_pipe.lora_index())


def test_missing_entries_link_their_thumbnail_by_kind(warp_pipe, tmp_path, monkeypatch):
    _root, info = _missing_folder(monkeypatch, tmp_path)
    assert warp_pipe.missing_lora_index()[0]["thumbnail"] is None

    (info.parent / "maker - glow - v1 (pony).preview.png").write_bytes(b"p")
    entry = warp_pipe.missing_lora_index()[0]

    assert entry["thumbnail"].startswith("/warp-studio/lora/thumbnail?name=")
    assert entry["thumbnail"].endswith("&kind=missing")


def test_thumbnail_source_for_each_kind(warp_pipe, tmp_path, monkeypatch):
    _root, info = _missing_folder(monkeypatch, tmp_path)
    preview = info.parent / "maker - glow - v1 (pony).preview.png"
    preview.write_bytes(b"p")
    name = os.path.join("pony", "maker - glow - v1 (pony).safetensors")

    assert os.path.normcase(warp_pipe.thumbnail_source(name, "missing")) == os.path.normcase(
        str(preview)
    )
    assert warp_pipe.thumbnail_source("../x.safetensors", "missing") is None
    assert warp_pipe.thumbnail_source(name, "other") is None


def test_thumbnail_is_cached_and_much_smaller(warp_pipe, tmp_path, monkeypatch):
    pytest.importorskip("PIL")
    from PIL import Image

    preview = tmp_path / "big.preview.png"
    Image.new("RGB", (832, 1152), (90, 110, 130)).save(preview)
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(warp_pipe, "_thumbnail_dir", lambda: str(cache))

    first = warp_pipe.thumbnail_for(str(preview))
    assert first and os.path.isfile(first)
    assert os.path.getsize(first) < os.path.getsize(preview)
    with Image.open(first) as thumb:
        assert max(thumb.size) <= warp_pipe.THUMBNAIL_SIZE

    # Second call reuses the file rather than re-encoding.
    assert warp_pipe.thumbnail_for(str(preview)) == first


def test_a_thumbnail_never_starts_ghostscript(warp_pipe, tmp_path, monkeypatch):
    # Pillow reads PostScript by starting Ghostscript, whatever the file is called, and a
    # preview can come with a shared model.
    pytest.importorskip("PIL")
    from PIL import EpsImagePlugin, Image

    preview = tmp_path / "shared.preview.png"
    Image.new("RGB", (8, 8)).save(preview, "EPS")
    started = []
    monkeypatch.setattr(
        EpsImagePlugin,
        "Ghostscript",
        lambda *args, **kwargs: started.append(args) or Image.new("RGB", (8, 8)).im,
    )
    monkeypatch.setattr(warp_pipe, "_thumbnail_dir", lambda: str(tmp_path))

    assert warp_pipe.thumbnail_for(str(preview)) is None
    assert started == []


def test_a_broken_image_does_not_break_the_listing(warp_pipe, tmp_path, monkeypatch):
    preview = tmp_path / "broken.preview.png"
    preview.write_bytes(b"this is not an image")
    cache = tmp_path / "cache2"
    cache.mkdir()
    monkeypatch.setattr(warp_pipe, "_thumbnail_dir", lambda: str(cache))

    assert warp_pipe.thumbnail_for(str(preview)) is None


# ---------------------------------------------------------------------------
# Prompt text: notes and tags
# ---------------------------------------------------------------------------


def test_notes_after_a_double_slash_are_not_sent(warp_pipe):
    assert warp_pipe.clean_prompt("cat // trying the warm one") == "cat"
    assert warp_pipe.clean_prompt("cat, // note\n// another\ndog") == "cat,\ndog"
    assert warp_pipe.clean_prompt("  // only a note  ") == ""


def test_removing_a_tag_does_not_leave_debris(warp_pipe):
    # The gap a removed tag leaves would otherwise show as " ," or a double comma.
    assert warp_pipe.clean_prompt("a portrait <lora:x:0.8>, dramatic") == "a portrait, dramatic"
    assert warp_pipe.clean_prompt("a, <lora:x:1> <lora:y:1> b") == "a, b"
    assert warp_pipe.clean_prompt("<lora:only:1>") == ""


def test_a_tag_without_a_weight_means_full_strength(warp_pipe):
    # A1111 reads <lora:name> as weight 1. Unmatched, it was neither applied
    # nor stripped, so the tag itself was sent to the text encoder.
    assert warp_pipe.extract_lora_tags("a <lora:detail tweaker> b <lora:sub/v1.5:0.4>") == [
        ("detail tweaker", 1.0),
        ("sub/v1.5", 0.4),
    ]
    assert warp_pipe.clean_prompt("a portrait <lora:detail tweaker>, dramatic") == (
        "a portrait, dramatic"
    )
    # Something after the name that is not a weight is still not a tag.
    assert warp_pipe.extract_lora_tags("<lora:name:strong>") == []
    assert warp_pipe.extract_lora_tags("<lora:a:0.8:0.5>") == [("a", 0.8)]


def test_a_weightless_tag_is_applied_at_one_to_model_and_clip(warp_pipe, lora_folder, monkeypatch):
    seen = {}

    def fake_load(model, clip, lora, s_model, s_clip, lora_metadata=None):
        seen["strengths"] = (s_model, s_clip)
        return "patched-model", "patched-clip"

    comfy_sd = types.ModuleType("comfy.sd")
    comfy_sd.load_lora_for_models = fake_load
    comfy_utils = types.ModuleType("comfy.utils")
    comfy_utils.load_torch_file = lambda p, safe_load=True, return_metadata=True: ({}, None)
    comfy_pkg = types.ModuleType("comfy")
    comfy_pkg.__path__ = []
    comfy_pkg.sd = comfy_sd
    comfy_pkg.utils = comfy_utils
    monkeypatch.setitem(sys.modules, "comfy", comfy_pkg)
    monkeypatch.setitem(sys.modules, "comfy.sd", comfy_sd)
    monkeypatch.setitem(sys.modules, "comfy.utils", comfy_utils)

    model, clip, prompt, _ = warp_pipe.WarpLoraPrompt().apply(
        text="x <lora:detail tweaker>", model="a-model", clip="a-clip"
    )

    assert seen["strengths"] == (1.0, 1.0)
    assert (model, clip, prompt) == ("patched-model", "patched-clip", "x")


def test_deliberate_line_breaks_survive(warp_pipe):
    assert warp_pipe.clean_prompt("keep\nmy\nlines") == "keep\nmy\nlines"


def test_a_tag_inside_a_note_is_not_loaded(warp_pipe, lora_folder):
    # Commenting a LoRA out should stop it applying, not just hide it.
    resolved = warp_pipe.WarpLoraPrompt().plan(
        warp_pipe.strip_comments("a portrait // <lora:detail tweaker:0.8>")
    )

    assert resolved == []


def test_blank_lines_the_writer_put_there_survive(warp_pipe):
    # A long prompt is kept readable with blank lines between its sections.
    # Losing them ran every section together; keeping every one of them would
    # space the prompt out differently each time a tag moved.
    prompt = (
        "// overview\n"
        "a candid photo\n"
        "\n"
        "// subject\n"
        "18 years old\n"
        "\n"
        "\n"
        "// tags\n"
        "<lora:a:1.0>\n"
        "\n"
        "<lora:b:1.0> keyword"
    )

    assert warp_pipe.clean_prompt(prompt) == "a candid photo\n\n18 years old\n\nkeyword"


def test_the_node_sends_the_cleaned_prompt(warp_pipe, lora_folder):
    _, _, prompt, _ = warp_pipe.WarpLoraPrompt().apply(
        text="a portrait <lora:detail tweaker:0.8>, lit // remember to try 0.6"
    )

    # The tag and the note are gone, and nothing has been put in their place.
    assert prompt == "a portrait, lit"


def test_embeddings_are_indexed_like_loras(warp_pipe, monkeypatch, tmp_path):
    embedding = tmp_path / "creator - lazy neg - v3 (ill).safetensors"
    embedding.write_bytes(b"e")
    module = types.ModuleType("folder_paths")
    module.get_filename_list = lambda kind: (
        [r"ill\creator - lazy neg - v3 (ill).safetensors"] if kind == "embeddings" else []
    )
    module.get_full_path = lambda kind, name: str(embedding) if kind == "embeddings" else None
    monkeypatch.setitem(sys.modules, "folder_paths", module)

    entries = warp_pipe.embedding_index()

    assert len(entries) == 1
    assert entries[0]["kind"] == "embeddings"
    assert entries[0]["creator"] == "creator"
    assert entries[0]["name"] == "lazy neg"


# ---------------------------------------------------------------------------
# Portability: other people name their files differently
# ---------------------------------------------------------------------------


def test_an_index_entry_has_its_base_type(warp_pipe, monkeypatch, tmp_path):
    weights = tmp_path / "maker - glow - v1.safetensors"
    weights.write_bytes(b"w")
    (tmp_path / "maker - glow - v1.civitai.info").write_text(
        json.dumps({"baseModel": "ZImageTurbo"}), encoding="utf-8"
    )
    _index_folder(monkeypatch, {"loras": {weights.name: str(weights)}})

    entry = warp_pipe.lora_index()[0]

    # Civitai's own spelling, no longer folded; the type is what groups.
    assert entry["base_model"] == "ZImageTurbo"
    assert entry["base_type"] == "z-image-turbo"
    assert entry["base_label"] == "Z-Image Turbo"


def test_a_base_the_table_does_not_know_has_no_type(warp_pipe):
    entry = warp_pipe._index_entry(
        "a.safetensors", None, {"baseModel": "  Some   New Base "}, "loras", "loras"
    )

    assert entry["base_model"] == "Some New Base"
    assert (entry["base_type"], entry["base_label"]) == (None, None)


def test_a_file_with_no_sidecar_takes_its_type_from_its_folder(warp_pipe, monkeypatch, tmp_path):
    weights = tmp_path / "plain.safetensors"
    weights.write_bytes(b"w")
    name = "z-image-turbo/plain.safetensors"
    _index_folder(monkeypatch, {"loras": {name: str(weights)}})

    entry = warp_pipe.lora_index()[0]

    assert entry["base_model"] is None
    assert (entry["base_type"], entry["base_label"]) == ("z-image-turbo", "Z-Image Turbo")


def test_a_sidecar_base_beats_the_folder(warp_pipe):
    entry = warp_pipe._index_entry(
        "krea-2/a.safetensors", None, {"baseModel": "Pony"}, "loras", "loras"
    )

    assert entry["base_type"] == "pony"


def test_a_folder_that_is_not_a_tag_gives_no_type(warp_pipe):
    entry = warp_pipe._index_entry("misc/a.safetensors", None, {}, "loras", "loras")

    assert (entry["base_type"], entry["base_label"]) == (None, None)


def test_the_base_route_answers_with_the_type(warp_pipe, monkeypatch, tmp_path):
    weights = tmp_path / "glow.safetensors"
    weights.write_bytes(b"w")
    (tmp_path / "glow.civitai.info").write_text(
        json.dumps({"baseModel": "Krea 2 Turbo"}), encoding="utf-8"
    )
    _index_folder(monkeypatch, {"loras": {"glow.safetensors": str(weights)}})

    answer = warp_pipe.model_base_info("glow.safetensors")

    assert answer["found"] is True
    assert answer["base_model"] == "Krea 2 Turbo"
    assert answer["base_type"]["tag"] == "krea-2"
    assert answer["base_type"]["label"] == "Krea 2"
    assert isinstance(answer["base_type"]["loraFrom"], list)
    assert answer["from_folder"] is False


def test_the_base_route_reads_a_type_from_the_folder(warp_pipe, monkeypatch, tmp_path):
    weights = tmp_path / "x.safetensors"
    weights.write_bytes(b"w")
    name = "z-image-turbo/x.safetensors"
    _index_folder(monkeypatch, {"diffusion_models": {name: str(weights)}})

    answer = warp_pipe.model_base_info(name)

    assert answer["base_model"] is None
    assert answer["base_type"]["tag"] == "z-image-turbo"
    assert answer["from_folder"] is True


def test_the_base_route_for_an_unknown_file(warp_pipe, monkeypatch):
    _index_folder(monkeypatch, {})

    assert warp_pipe.model_base_info("nope.safetensors") == {
        "name": "nope.safetensors",
        "found": False,
        "base_model": None,
        "base_type": None,
        "from_folder": False,
    }


def test_a_filename_without_the_convention_keeps_its_whole_name(warp_pipe):
    for name in ["myLoRA.safetensors", "style/some_lora_v2.safetensors", "AAA_BBB-CCC.safetensors"]:
        parsed = warp_pipe.parse_lora_filename(name)
        assert parsed["creator"] is None
        assert parsed["name"] == os.path.splitext(os.path.basename(name))[0]


def test_index_says_whether_a_name_was_structured(warp_pipe, monkeypatch, tmp_path):
    plain = tmp_path / "myLoRA.safetensors"
    plain.write_bytes(b"w")
    module = types.ModuleType("folder_paths")
    module.get_filename_list = lambda kind: ["myLoRA.safetensors"] if kind == "loras" else []
    module.get_full_path = lambda kind, name: str(plain) if kind == "loras" else None
    monkeypatch.setitem(sys.modules, "folder_paths", module)

    entry = warp_pipe.lora_index()[0]

    assert entry["structured"] is False
    assert entry["name"] == "myLoRA"


def test_loras_input_is_applied_alongside_the_prompt(warp_pipe, lora_folder):
    node = warp_pipe.WarpLoraPrompt()

    resolved = node.plan("a portrait", loras="<lora:detail tweaker:0.8>")

    assert len(resolved) == 1
    assert resolved[0]["weight"] == 0.8


def test_the_prompt_is_unchanged_by_the_loras_input(warp_pipe, lora_folder):
    _, _, prompt, _ = warp_pipe.WarpLoraPrompt().apply(
        text="a photo in a kitchen", loras="<lora:detail tweaker:0.8>"
    )

    # The legacy field applies its LoRA and leaves the prompt alone.
    assert prompt == "a photo in a kitchen"


def test_a_lora_is_not_applied_twice_if_it_is_in_both(warp_pipe, lora_folder):
    resolved = warp_pipe.WarpLoraPrompt().plan(
        "a portrait <lora:detail tweaker:0.5>", loras="<lora:detail tweaker:0.8>"
    )

    assert len(resolved) == 1
    # The interface's list wins, since that is what the rows show.
    assert resolved[0]["weight"] == 0.8


def test_a_switched_off_lora_is_a_commented_line(warp_pipe, lora_folder):
    # The interface switches a LoRA off by commenting its line out, which the
    # backend already treats as absent - so there is one rule, not two.
    listing = "// <lora:detail tweaker:0.8>\n<lora:detail tweaker:0.4>"

    resolved = warp_pipe.WarpLoraPrompt().plan("a portrait", loras=listing)

    assert len(resolved) == 1
    assert resolved[0]["weight"] == 0.4


def test_every_line_of_the_list_is_read(warp_pipe, lora_folder):
    resolved = warp_pipe.WarpLoraPrompt().plan(
        "a portrait", loras="<lora:detail tweaker:0.8>\n<lora:ghost:1.0>"
    )

    # The unknown one is skipped with a warning; the known one still applies.
    assert [r["weight"] for r in resolved] == [0.8]


@pytest.fixture
def lora_calls(monkeypatch):
    """Record what would be patched, instead of loading any weights."""
    calls = []

    def fake_load(model, clip, lora, s_model, s_clip, lora_metadata=None):
        calls.append({"model": model, "clip": clip, "strength": s_model, "strength_clip": s_clip})
        return f"{model}+lora", None if clip is None else f"{clip}+lora"

    comfy_sd = types.ModuleType("comfy.sd")
    comfy_sd.load_lora_for_models = fake_load
    comfy_utils = types.ModuleType("comfy.utils")
    comfy_utils.load_torch_file = lambda p, safe_load=True, return_metadata=True: ({}, None)
    # "import comfy.sd" resolves through the parent package, so it needs one.
    comfy_pkg = types.ModuleType("comfy")
    comfy_pkg.__path__ = []
    comfy_pkg.sd = comfy_sd
    comfy_pkg.utils = comfy_utils
    monkeypatch.setitem(sys.modules, "comfy", comfy_pkg)
    monkeypatch.setitem(sys.modules, "comfy.sd", comfy_sd)
    monkeypatch.setitem(sys.modules, "comfy.utils", comfy_utils)
    return calls


def test_each_list_patches_its_own_model(warp_pipe, lora_folder, lora_calls):
    # A two-pass sampler - base then turbo, high noise then low - runs each
    # pass on its own files at its own weights. The same LoRA at two weights
    # is the ordinary case here, not an edge one.
    model, _, _, model_2 = warp_pipe.WarpLoraPrompt().apply(
        text="a portrait",
        loras="<lora:detail tweaker:1.0>",
        loras_2_on=True,
        loras_2="<lora:detail tweaker:0.4>",
        model="zib",
        model_2="zit",
        clip="clip",
    )

    assert [(c["model"], c["strength"]) for c in lora_calls] == [("zib", 1.0), ("zit", 0.4)]
    assert model == "zib+lora"
    assert model_2 == "zit+lora"


class _Patcher:
    """The part of ComfyUI's ModelPatcher that says whether weights are the same."""

    def __init__(self):
        self.patches_uuid = uuid.uuid4()


class _Clip:
    def __init__(self):
        self.patcher = _Patcher()


@pytest.fixture
def patchers(lora_calls, monkeypatch):
    """ComfyUI's behaviour: every patched clone gets a new random patches_uuid."""

    def fake_load(model, clip, lora, s_model, s_clip, lora_metadata=None):
        return None if model is None else _Patcher(), None if clip is None else _Clip()

    monkeypatch.setattr(sys.modules["comfy.sd"], "load_lora_for_models", fake_load)


def test_editing_the_prompt_keeps_the_patched_weights(warp_pipe, lora_folder, patchers):
    # ComfyUI reloads a model whose patches_uuid is not the one it has loaded.
    # Every edit of the text runs this node again, so without a lasting id each
    # one reloaded the whole model for the LoRAs it already had.
    base, base_2, clip = _Patcher(), _Patcher(), _Clip()

    def run(text, weight="0.8"):
        model, new_clip, _, model_2 = warp_pipe.WarpLoraPrompt().apply(
            text=text,
            loras=f"<lora:detail tweaker:{weight}>",
            loras_2_on=True,
            loras_2=f"<lora:detail tweaker:{weight}>",
            model=base,
            model_2=base_2,
            clip=clip,
        )
        return model.patches_uuid, new_clip.patcher.patches_uuid, model_2.patches_uuid

    first = run("a portrait")

    assert run("a landscape") == first
    assert len({*first, base.patches_uuid, base_2.patches_uuid, clip.patcher.patches_uuid}) == 6
    assert not set(run("a portrait", weight="0.7")) & set(first)


def test_a_changed_file_or_base_model_is_patched_anew(warp_pipe, lora_folder, patchers):
    base = _Patcher()

    def run(model):
        text = "x <lora:detail tweaker:0.8>"
        return warp_pipe.WarpLoraPrompt().apply(text=text, model=model)[0].patches_uuid

    first = run(base)
    assert run(_Patcher()) != first

    lora_folder.write_bytes(b"a new version of the file")
    assert run(base) != first


def test_only_the_first_list_patches_the_clip(warp_pipe, lora_folder, lora_calls):
    # One CLIP is encoded once and shared by both passes, so patching it with
    # both stacks would describe neither of them.
    _, clip, _, _ = warp_pipe.WarpLoraPrompt().apply(
        text="a portrait",
        loras="<lora:detail tweaker:1.0>",
        loras_2_on=True,
        loras_2="<lora:detail tweaker:0.4>",
        model="zib",
        model_2="zit",
        clip="clip",
    )

    assert [c["clip"] for c in lora_calls] == ["clip", None]
    assert clip == "clip+lora"


def test_an_empty_second_list_applies_nothing(warp_pipe, lora_folder, lora_calls):
    _, _, _, model_2 = warp_pipe.WarpLoraPrompt().apply(
        text="a portrait",
        loras="<lora:detail tweaker:1.0>",
        loras_2_on=True,
        model="zib",
        model_2="zit",
    )

    # Not "the same again": a pass gets what its own box says, and that box is
    # on screen beside the first, so an empty one is a visible decision.
    assert model_2 == "zit"
    assert len(lora_calls) == 1


def test_a_switched_off_second_list_is_not_read(warp_pipe, lora_folder, lora_calls):
    # The box is hidden while the switch is off, and a hidden box that still
    # loaded LoRAs would be the one thing this node exists to prevent.
    _, _, _, model_2 = warp_pipe.WarpLoraPrompt().apply(
        text="a portrait",
        loras_2="<lora:detail tweaker:0.4>",
        model="zib",
        model_2="zit",
    )

    assert model_2 == "zit"
    assert lora_calls == []


def test_the_second_list_leaves_the_prompt_alone(warp_pipe, lora_folder):
    _, _, prompt, _ = warp_pipe.WarpLoraPrompt().apply(
        text="a photo in a kitchen", loras_2_on=True, loras_2="<lora:detail tweaker:0.4>"
    )

    assert prompt == "a photo in a kitchen"


def test_model_2_is_the_last_output(warp_pipe):
    # Outputs are restored by position. In front of the existing three, model_2
    # would land every link in a workflow saved before it on the wrong socket.
    assert warp_pipe.WarpLoraPrompt.RETURN_NAMES == ("model", "clip", "prompt", "model_2")


def test_index_carries_the_civitai_title_and_link(warp_pipe, monkeypatch, tmp_path):
    model = tmp_path / "creator - thing - v1 (sdxl).safetensors"
    model.write_bytes(b"w")
    (tmp_path / "creator - thing - v1 (sdxl).civitai.info").write_text(
        json.dumps({"modelId": 2237913, "id": 2951752, "model": {"name": "Proper Title"}}),
        encoding="utf-8",
    )
    module = types.ModuleType("folder_paths")
    module.get_filename_list = lambda kind: (
        ["creator - thing - v1 (sdxl).safetensors"] if kind == "loras" else []
    )
    module.get_full_path = lambda kind, name: str(model) if kind == "loras" else None
    monkeypatch.setitem(sys.modules, "folder_paths", module)

    entry = warp_pipe.lora_index()[0]

    assert entry["title"] == "Proper Title"
    # Adult models live on civitai.red, and that host serves the rest as well.
    assert entry["url"] == "https://civitai.red/models/2237913?modelVersionId=2951752"


def test_a_file_with_no_sidecar_has_no_title_or_link(warp_pipe, lora_folder):
    other = next(e for e in warp_pipe.lora_index() if e["id"] == OTHER_LORA)

    assert other["title"] is None
    assert other["url"] is None


# --- regressions ------------------------------------------------------------


def test_both_registration_paths_cover_every_node(warp_pipe_loader):
    """V3 mode once registered five of the seven nodes.

    Nothing said so: a workflow using Save Image (Civitai) simply failed to
    open. Both paths are built from NODE_DEFINITIONS now, and this is what
    holds them there.
    """
    legacy = warp_pipe_loader(enable_v3=False)
    assert set(legacy.NODE_CLASS_MAPPINGS) == set(legacy.NODE_DEFINITIONS)
    assert set(legacy.NODE_DISPLAY_NAME_MAPPINGS) == set(legacy.NODE_DEFINITIONS)

    v3 = warp_pipe_loader(enable_v3=True)
    nodes = asyncio.run(asyncio.run(v3.comfy_entrypoint()).get_node_list())
    assert {node.GET_SCHEMA().node_id for node in nodes} == set(v3.NODE_DEFINITIONS)


def test_the_v3_save_node_writes_the_same_ui_payload(warp_pipe_loader):
    warp_pipe = warp_pipe_loader(enable_v3=True)

    # No images is the bypassed-branch case, which reports rather than fails.
    output = warp_pipe.SaveImageCivitaiV3.execute(images=None, filename_prefix="x")

    assert output.metadata["ui"]["images"] == []
    assert "warppipe_note" in output.metadata["ui"]


def test_the_v3_prompt_node_strips_tags_and_notes_like_the_legacy_one(warp_pipe_loader):
    warp_pipe = warp_pipe_loader(enable_v3=True)

    text = "a portrait // try 0.6\n<lora:nothing here:0.8>\ndramatic lighting"
    assert tuple(warp_pipe.WarpLoraPromptV3.execute(text=text)) == tuple(
        warp_pipe.WarpLoraPrompt().apply(text=text)
    )


def test_the_nearest_model_wins_and_ties_keep_graph_order(warp_pipe):
    """min() over whole tuples broke ties on the filename, not on the graph.

    With no start_id every node sits at distance 0, so a two-checkpoint
    workflow credited whichever name sorted first rather than the first one
    the graph listed.
    """
    graph = {
        "9": {"inputs": {"ckpt_name": "zeta.safetensors"}},
        "1": {"inputs": {"ckpt_name": "alpha.safetensors"}},
    }
    assert warp_pipe.collect_graph_resources(graph)[0] == "zeta.safetensors"

    # With distances to compare, the nearest still wins over the graph order.
    nearer = {
        "1": {"inputs": {"ckpt_name": "far.safetensors"}},
        "2": {"inputs": {"model": ["1", 0]}},
        "3": {"inputs": {"ckpt_name": "near.safetensors"}},
        "4": {"inputs": {"a": ["2", 0], "b": ["3", 0]}},
    }
    assert warp_pipe.collect_graph_resources(nearer, start_id="4")[0] == "near.safetensors"


def test_the_safe_lists_do_not_track_later_additions_by_other_packs(warp_pipe):
    """They were the very lists other packs append to, not copies of them.

    coerce_scheduler exists to keep an unknown name out of a workflow, and it
    cannot do that while its allowlist grows behind it.
    """
    import comfy.samplers

    comfy.samplers.KSampler.SCHEDULERS.append("added_by_another_pack")
    comfy.samplers.KSampler.SAMPLERS.append("also_added_later")

    assert "added_by_another_pack" not in warp_pipe.SAFE_SCHEDULERS
    assert warp_pipe.coerce_scheduler("added_by_another_pack") == "karras"
    assert warp_pipe.coerce_sampler("also_added_later") == "euler"


def test_trigger_words_come_from_a_sidecar_already_read(warp_pipe):
    """Indexing a library read every sidecar twice: once for the payload and
    once more for its trigger words."""
    payload = {"trainedWords": ["one, two", "three", 4]}

    assert warp_pipe.trigger_words_in(payload) == ["one", "two", "three"]
    assert warp_pipe.trigger_words_in(None) == []


def test_the_library_index_reads_each_sidecar_once(warp_pipe, lora_folder, monkeypatch):
    opened = []
    real_open = warp_pipe.read_civitai_sidecar

    def counted(path):
        opened.append(path)
        return real_open(path)

    monkeypatch.setattr(warp_pipe, "read_civitai_sidecar", counted)
    warp_pipe.lora_index()

    assert len(opened) == len(set(opened))


def test_a_cache_write_that_fails_leaves_no_partial_file(warp_pipe, tmp_path):
    target = str(tmp_path / "cache.json")

    def explode(temporary):
        with open(temporary, "w", encoding="utf-8") as handle:
            handle.write("half a fi")
        raise OSError("disk full")

    assert warp_pipe._write_atomically(target, explode) is False
    assert not os.path.exists(target)
    # And nothing is left behind to be picked up as a stray file either.
    assert list(tmp_path.iterdir()) == []

    def succeed(temporary):
        with open(temporary, "w", encoding="utf-8") as handle:
            handle.write('{"ok": true}')

    assert warp_pipe._write_atomically(target, succeed) is True
    assert json.loads(pathlib.Path(target).read_text(encoding="utf-8")) == {"ok": True}


def test_the_package_ships_every_file_the_frontend_needs():
    """WEB_DIRECTORY points ComfyUI at ./web, and the wheel once carried only
    the documentation in it - no JavaScript at all, so an installed copy had no
    prompt UI, no library browser and no save-node labels."""
    root = pathlib.Path(__file__).resolve().parents[1]
    declared = re.search(
        r"^warp_studio = \[(.*?)\]", (root / "pyproject.toml").read_text(encoding="utf-8"), re.M
    )
    assert declared, "package-data for warp_studio not found in pyproject.toml"
    globs = re.findall(r'"([^"]+)"', declared.group(1))

    shipped = [
        path.relative_to(root).as_posix() for path in (root / "web").rglob("*") if path.is_file()
    ]
    assert shipped, "no files under web/ to check"

    for path in shipped:
        assert any(fnmatch.fnmatch(path, pattern) for pattern in globs), (
            f"{path} is in web/ but no package-data glob matches it, "
            f"so it will be missing from the built wheel"
        )


# --- Warp Send / Warp Compare ------------------------------------------------


def _fake_previews(monkeypatch, warp_pipe):
    def fake(images, prefix):
        return [
            {"filename": f"{prefix}_{i}.png", "subfolder": "", "type": "temp"}
            for i in range(images.shape[0])
        ]

    monkeypatch.setattr(warp_pipe, "save_temp_previews", fake)


def test_warp_send_passes_warp_and_index_through(warp_pipe):
    warp = object()

    assert warp_pipe.WarpSend().passthrough(warp, 7, "Krea 2") == (warp, 7)


def test_warp_compare_payload(warp_pipe, monkeypatch):
    _fake_previews(monkeypatch, warp_pipe)

    ui = warp_pipe.WarpCompare().compare(
        before=FakeTensor((2, 8, 8, 3)), after=FakeTensor((2, 8, 8, 3))
    )["ui"]

    assert set(ui) == {"before", "after"}
    assert len(ui["before"]) == 2
    assert len(ui["after"]) == 2
    assert ui["before"][0]["type"] == "temp"


def test_warp_compare_absent_side_is_empty_list(warp_pipe, monkeypatch):
    _fake_previews(monkeypatch, warp_pipe)

    ui = warp_pipe.WarpCompare().compare(after=FakeTensor((1, 8, 8, 3)))["ui"]

    assert ui["before"] == []
    assert len(ui["after"]) == 1
    assert warp_pipe.WarpCompare().compare()["ui"] == {"before": [], "after": []}
    assert warp_pipe.WarpCompare().compare(before=FakeTensor((0, 8, 8, 3)))["ui"]["before"] == []


def test_save_temp_previews_writes_one_temp_file_per_image(warp_pipe, monkeypatch, tmp_path):
    written = []

    class FakeImage:
        @staticmethod
        def fromarray(array):
            class Saved:
                def save(self, path, *args, **kwargs):
                    pathlib.Path(path).write_bytes(b"png")
                    written.append(path)

            return Saved()

    folder_paths = types.ModuleType("folder_paths")
    folder_paths.get_temp_directory = lambda: str(tmp_path)
    folder_paths.get_save_image_path = lambda prefix, out, w, h: (
        str(tmp_path),
        prefix,
        1,
        "sub",
        prefix,
    )
    pil = types.ModuleType("PIL")
    pil_image = types.ModuleType("PIL.Image")
    pil_image.fromarray = FakeImage.fromarray
    pil.Image = pil_image
    for name, module in {
        "folder_paths": folder_paths,
        "PIL": pil,
        "PIL.Image": pil_image,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)

    refs = warp_pipe.save_temp_previews([ImageTensor(), ImageTensor(), ImageTensor()], "WarpA")

    assert len(refs) == 3
    assert all(r["type"] == "temp" and r["subfolder"] == "sub" for r in refs)
    assert len({r["filename"] for r in refs}) == 3
    assert all(r["filename"].startswith("WarpA_") for r in refs)
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(r["filename"] for r in refs)
    assert len(written) == 3


def test_the_v3_send_and_compare_nodes_match_the_legacy_ones(warp_pipe_loader, monkeypatch):
    warp_pipe = warp_pipe_loader(enable_v3=True)
    _fake_previews(monkeypatch, warp_pipe)

    warp = object()
    assert tuple(warp_pipe.WarpSendV3.execute(warp=warp, index=3, name="x")) == (warp, 3)
    output = warp_pipe.WarpCompareV3.execute(after=FakeTensor((1, 8, 8, 3)))
    assert output.metadata["ui"]["before"] == []
    assert len(output.metadata["ui"]["after"]) == 1
    assert warp_pipe.WarpCompareV3.GET_SCHEMA().metadata["is_output_node"] is True


def test_the_hash_cache_is_written_into_the_warp_studio_folder(warp_pipe, tmp_path, monkeypatch):
    import types

    fake = types.ModuleType("folder_paths")
    fake.get_user_directory = lambda: str(tmp_path)
    monkeypatch.setitem(sys.modules, "folder_paths", fake)
    monkeypatch.setattr(warp_pipe, "_hash_cache", {"a": "b"})
    warp_pipe._persist_hash_cache()
    assert (tmp_path / "warp-studio" / "hashes.json").is_file()


def _index_folder(monkeypatch, files):
    """A fake folder_paths over {folder key: {name: real path}}."""
    module = types.ModuleType("folder_paths")
    module.get_filename_list = lambda kind: list(files.get(kind, {}))
    module.get_full_path = lambda kind, name: files.get(kind, {}).get(name)
    monkeypatch.setitem(sys.modules, "folder_paths", module)


def test_index_entry_carries_civitai_ids_and_dates(warp_pipe, monkeypatch, tmp_path):
    known = tmp_path / "maker - glow - v2 (krea2).safetensors"
    known.write_bytes(b"w")
    (tmp_path / "maker - glow - v2 (krea2).civitai.info").write_text(
        json.dumps({"modelId": 11, "id": 22, "publishedAt": "2026-01-02T03:04:05.000Z"}),
        encoding="utf-8",
    )
    bare = tmp_path / "plain.safetensors"
    bare.write_bytes(b"w")
    _index_folder(monkeypatch, {"loras": {known.name: str(known), bare.name: str(bare)}})

    entries = {e["id"]: e for e in warp_pipe.lora_index()}

    one = entries[known.name]
    assert (one["model_id"], one["version_id"]) == (11, 22)
    assert one["published"] == "2026-01-02T03:04:05.000Z"
    assert one["added"].endswith("+00:00")
    none = entries["plain.safetensors"]
    assert (none["model_id"], none["version_id"], none["published"]) == (None, None, None)
    assert none["added"].endswith("+00:00")


def test_published_falls_back_to_created(warp_pipe, monkeypatch, tmp_path):
    weights = tmp_path / "glow.safetensors"
    weights.write_bytes(b"w")
    (tmp_path / "glow.civitai.info").write_text(
        json.dumps({"createdAt": "2025-05-06T07:08:09.000Z"}), encoding="utf-8"
    )
    _index_folder(monkeypatch, {"loras": {weights.name: str(weights)}})

    assert warp_pipe.lora_index()[0]["published"] == "2025-05-06T07:08:09.000Z"


def test_a_missing_entry_has_no_added_date(warp_pipe):
    entry = warp_pipe._index_entry(
        "glow.safetensors", "/nowhere/glow.safetensors", {"id": 5}, "loras", "missing"
    )

    assert entry["version_id"] == 5
    assert entry["added"] is None


def test_models_index_lists_checkpoints_and_diffusion_models(warp_pipe, monkeypatch, tmp_path):
    ckpt = tmp_path / "maker - base - v1 (sdxl).safetensors"
    unet = tmp_path / "maker - base - v1 (zit).safetensors"
    ckpt.write_bytes(b"w")
    unet.write_bytes(b"w")
    _index_folder(
        monkeypatch,
        {"checkpoints": {ckpt.name: str(ckpt)}, "diffusion_models": {unet.name: str(unet)}},
    )

    entries = warp_pipe.models_index()

    assert sorted(e["kind"] for e in entries) == ["checkpoints", "diffusion_models"]


def test_thumbnail_source_for_model_kinds(warp_pipe, monkeypatch, tmp_path):
    unet = tmp_path / "maker - base - v1 (zit).safetensors"
    unet.write_bytes(b"w")
    preview = tmp_path / "maker - base - v1 (zit).preview.png"
    preview.write_bytes(b"png")
    _index_folder(monkeypatch, {"diffusion_models": {unet.name: str(unet)}})

    assert warp_pipe.thumbnail_source(unet.name, "diffusion_models") == str(preview)
    assert warp_pipe.thumbnail_source(unet.name, "vae") is None


def test_a_cached_upstream_warp_is_read_on_every_downstream_run(warp_pipe):
    # An upstream Warp that ComfyUI caches never runs again. A downstream one
    # re-running on every seed change reads the same cached output each time.
    upstream = warp_pipe.Warp().warp(model_1="the-model", prompt_positive="a portrait")[0]

    downstream = warp_pipe.Warp()
    downstream.warp(warp=upstream, seed=1)
    downstream.warp(warp=upstream, seed=2)
    signal = downstream.warp(warp=upstream, seed=3)[0]
    values = dict(zip(warp_pipe.Unwarp.RETURN_NAMES, warp_pipe.Unwarp().unwarp(signal)))
    assert values["model_1"] == "the-model"
    assert values["seed"] == 3
    assert "seed" not in upstream[warp_pipe.WARP_VALUES_KEY]


@pytest.mark.parametrize("signal", [{"id": "gone"}, "not a dict", {"values": ["a list"]}])
def test_a_missing_upstream_warp_is_reported(warp_pipe, caplog, signal):
    with caplog.at_level("WARNING"):
        result = warp_pipe.Warp().warp(warp=signal, seed=1)[0]

    assert "Warp data not found" in caplog.text
    assert result[warp_pipe.WARP_VALUES_KEY] == {"seed": 1}


def test_the_save_node_reads_the_values_from_the_signal(warp_pipe, caplog):
    signal = warp_pipe.Warp().warp(seed=1, prompt_positive="a portrait")[0]

    values = warp_pipe.SaveImageCivitai()._warp_values(signal)
    assert values["seed"] == 1
    values["seed"] = 99  # the save node's copy, not the shared bundle
    assert signal[warp_pipe.WARP_VALUES_KEY]["seed"] == 1

    with caplog.at_level("WARNING"):
        assert warp_pipe.SaveImageCivitai()._warp_values({"id": "gone"}) == {}
    assert "Warp data not found for ID: gone" in caplog.text
    assert warp_pipe.SaveImageCivitai()._warp_values(None) == {}


def test_an_upscaler_named_model_name_is_not_the_checkpoint(warp_pipe, monkeypatch):
    # UpscaleModelLoader, Impact's detectors and SAMLoader all call their input
    # model_name too. Nearest wins, so a hires fix credited the upscaler.
    _folders(
        monkeypatch,
        {"checkpoints": {"sdxl/base.safetensors"}, "upscale_models": {"4x-UltraSharp.pth"}},
    )
    graph = {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": "sdxl/base.safetensors"},
        },
        "2": {"class_type": "KSampler", "inputs": {"model": ["1", 0]}},
        "3": {"class_type": "UpscaleModelLoader", "inputs": {"model_name": "4x-UltraSharp.pth"}},
        "4": {
            "class_type": "ImageUpscaleWithModel",
            "inputs": {"upscale_model": ["3", 0], "image": ["2", 0]},
        },
        "9": {"class_type": "SaveImageCivitai", "inputs": {"images": ["4", 0]}},
    }

    model, _ = warp_pipe.collect_graph_resources(graph, start_id="9")

    assert model == "sdxl/base.safetensors"
    # A model_name that is a model still counts.
    assert warp_pipe.model_named_by({"model_name": "sdxl/base.safetensors"}) == (
        "sdxl/base.safetensors"
    )


def test_the_graph_ignores_a_switched_off_second_list(warp_pipe):
    # The node does not read loras_2 while loras_2_on is off, so it was never
    # applied and must not be credited.
    inputs = {
        "text": "a portrait",
        "loras": "<lora:detail tweaker:0.8>",
        "loras_2_on": False,
        "loras_2": "<lora:other thing:0.4>",
    }
    graph = {"1": {"class_type": "Warp Lora Prompt", "inputs": inputs}}

    _, loras = warp_pipe.collect_graph_resources(graph)
    assert loras == [("detail tweaker", 0.8)]

    inputs["loras_2_on"] = True
    _, loras = warp_pipe.collect_graph_resources(graph)
    assert loras == [("detail tweaker", 0.8), ("other thing", 0.4)]


def test_a_lora_that_will_not_load_fails_the_run(warp_pipe, lora_folder, monkeypatch):
    # A truncated download: generating without it while the metadata credits it
    # describes an image that was not made.
    def broken(path, safe_load=True, return_metadata=True):
        raise OSError("truncated file")

    comfy_sd = types.ModuleType("comfy.sd")
    comfy_sd.load_lora_for_models = lambda *args, **kwargs: ("m", "c")
    comfy_utils = types.ModuleType("comfy.utils")
    comfy_utils.load_torch_file = broken
    comfy_pkg = types.ModuleType("comfy")
    comfy_pkg.__path__ = []
    comfy_pkg.sd = comfy_sd
    comfy_pkg.utils = comfy_utils
    monkeypatch.setitem(sys.modules, "comfy", comfy_pkg)
    monkeypatch.setitem(sys.modules, "comfy.sd", comfy_sd)
    monkeypatch.setitem(sys.modules, "comfy.utils", comfy_utils)

    with pytest.raises(warp_pipe.LoraTagError, match="Could not apply LoRA") as raised:
        warp_pipe.WarpLoraPrompt().apply(text="x <lora:detail tweaker:0.8>", model="a-model")
    assert isinstance(raised.value.__cause__, OSError)


def test_without_comfy_a_lora_is_skipped_not_fatal(warp_pipe, lora_folder):
    # The conftest runtime has no comfy.sd: patching is a no-op there.
    model, _, _, _ = warp_pipe.WarpLoraPrompt().apply(
        text="x <lora:detail tweaker:0.8>", model="a-model"
    )

    assert model == "a-model"


def test_two_spellings_of_one_lora_apply_it_once(warp_pipe, lora_folder):
    # Both tags resolve to the same file; applying both doubled its strength.
    resolved = warp_pipe.WarpLoraPrompt().plan(
        "a portrait <lora:sdxl/detail tweaker:0.5>", loras="<lora:detail tweaker:0.8>"
    )

    assert [(entry["name"], entry["weight"]) for entry in resolved] == [(LORA_ON_DISK, 0.8)]


class _RecordingRoutes:
    def __init__(self):
        self.handlers = {}

    def _add(self, method, path):
        def decorator(handler):
            self.handlers[(method, path)] = handler
            return handler

        return decorator

    def get(self, path):
        return self._add("GET", path)

    def post(self, path):
        return self._add("POST", path)


def test_library_routes_do_their_disk_work_off_the_event_loop(warp_pipe, monkeypatch, tmp_path):
    from aiohttp.test_utils import make_mocked_request

    weights = tmp_path / "loras" / "a.safetensors"
    weights.parent.mkdir()
    weights.write_bytes(b"w")
    (tmp_path / "loras" / "a.preview.png").write_bytes(b"png")
    routes = _RecordingRoutes()
    server = types.ModuleType("server")
    server.PromptServer = types.SimpleNamespace(instance=types.SimpleNamespace(routes=routes))
    monkeypatch.setitem(sys.modules, "server", server)
    folder_paths = types.ModuleType("folder_paths")
    folder_paths.get_filename_list = lambda kind: []
    folder_paths.get_full_path = lambda kind, name: str(weights) if kind == "loras" else None
    folder_paths.get_folder_paths = lambda kind: [str(tmp_path / kind)]
    monkeypatch.setitem(sys.modules, "folder_paths", folder_paths)
    # Only the library routes are wanted here.
    monkeypatch.setattr(warp_pipe, "_register_prompt_writer_routes", lambda *args: None)

    def thumbnail_for(preview):
        return None

    monkeypatch.setattr(warp_pipe, "thumbnail_for", thumbnail_for)

    off_loop = []

    async def to_thread(func, *args):
        off_loop.append(func.__name__)
        return func(*args)

    monkeypatch.setattr(warp_pipe.asyncio, "to_thread", to_thread)
    warp_pipe._register_routes()
    panel = {"Host": "127.0.0.1:8188", "X-Civitai-Updater": "1"}
    for path, query in (
        ("/warp-studio/loras", ""),
        ("/warp-studio/embeddings", ""),
        ("/warp-studio/lora/thumbnail", "?name=a.safetensors&kind=loras"),
    ):
        request = make_mocked_request("GET", path + query, headers=panel)
        asyncio.run(routes.handlers[("GET", path)](request))

    assert off_loop == ["lora_index", "embedding_index", "thumbnail_for"]


def test_a_reference_image_is_found_past_a_root_on_another_drive(warp_pipe, monkeypatch, tmp_path):
    # commonpath raises across drives on Windows (--input-directory on D:, the
    # output on C:). That must cost only the root on the other drive.
    output = tmp_path / "output"
    output.mkdir()
    image = output / "ref.png"
    image.write_bytes(b"png")
    other_drive = os.path.realpath(str(tmp_path / "other-drive"))
    real_commonpath = os.path.commonpath

    def commonpath(paths):
        if any(os.path.normcase(other_drive) in os.path.normcase(str(p)) for p in paths):
            raise ValueError("Paths don't have the same drive")
        return real_commonpath(paths)

    folder_paths = types.ModuleType("folder_paths")
    folder_paths.exists_annotated_filepath = lambda name: True
    folder_paths.get_annotated_filepath = lambda name: str(image)
    folder_paths.get_input_directory = lambda: other_drive
    folder_paths.get_output_directory = lambda: str(output)
    folder_paths.get_temp_directory = lambda: str(tmp_path / "temp")
    folder_paths.get_user_directory = lambda: str(tmp_path)
    monkeypatch.setitem(sys.modules, "folder_paths", folder_paths)
    captured = {}
    prompt_writer = types.ModuleType("prompt_writer")
    prompt_writer.register = lambda routes, web, **kwargs: captured.update(kwargs)
    monkeypatch.setitem(sys.modules, "prompt_writer", prompt_writer)
    monkeypatch.setattr(os.path, "commonpath", commonpath)

    warp_pipe._register_prompt_writer_routes(None, None, types.SimpleNamespace())

    assert captured["image_path"]("ref.png") == os.path.realpath(image)


def test_a_known_filename_tag_decides_the_base_over_the_sidecar(warp_pipe):
    # The tag is the choice made for this file; Civitai's entry can be a
    # repost's or a creator's slip ("Qwen 2" for a Qwen 2.1 file).
    entry = warp_pipe._index_entry(
        "qwen-2.1/m (qwen-2.1).safetensors", None, {"baseModel": "Qwen 2"}, "loras", "loras"
    )

    assert entry["base_type"] == "qwen-2.1"
    assert entry["base_model"] == "Qwen 2"


def test_an_unknown_filename_tag_leaves_the_sidecar_in_charge(warp_pipe):
    entry = warp_pipe._index_entry(
        "qwen2.1/m (qwen2.1).safetensors", None, {"baseModel": "Qwen 2"}, "loras", "loras"
    )

    assert entry["base_type"] == "qwen-2"


def test_the_base_route_takes_the_type_from_a_known_tag(warp_pipe, monkeypatch, tmp_path):
    weights = tmp_path / "glow (ideogram-4.6).safetensors"
    weights.write_bytes(b"w")
    (tmp_path / "glow (ideogram-4.6).civitai.info").write_text(
        json.dumps({"baseModel": "Other"}), encoding="utf-8"
    )
    name = "ideogram-4.6/glow (ideogram-4.6).safetensors"
    _index_folder(monkeypatch, {"loras": {name: str(weights)}})

    answer = warp_pipe.model_base_info(name)

    assert answer["base_model"] == "Other"
    assert answer["base_type"]["tag"] == "ideogram-4.6"
    assert answer["from_folder"] is False
