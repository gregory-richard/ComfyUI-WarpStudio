import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

EXPECTED = {
    "Warp",
    "Unwarp",
    "Warp Provider",
    "FD Scheduler Adapter",
    "Dead End",
    "Warp Send",
    "Warp Compare",
    "Save Image Civitai",
    "Warp Lora Prompt",
    "CivitaiUpdaterStatus",
    "WarpStudioNamingAI",
}


def test_the_package_exports_every_node(package_loader):
    package = package_loader()
    assert set(package.NODE_CLASS_MAPPINGS) == EXPECTED
    assert set(package.NODE_DISPLAY_NAME_MAPPINGS) == EXPECTED
    assert package.WEB_DIRECTORY == "./web"
    # ComfyUI ignores comfy_entrypoint beside these mappings, so there is none.
    assert not hasattr(package, "comfy_entrypoint")
    assert set(package.__all__) == {
        "NODE_CLASS_MAPPINGS",
        "NODE_DISPLAY_NAME_MAPPINGS",
        "WEB_DIRECTORY",
    }


def test_pyproject_identity():
    text = (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    version = (PROJECT_ROOT / "version.txt").read_text(encoding="utf-8").strip()
    assert 'name = "warp-studio"' in text and f'version = "{version}"' in text
    assert 'DisplayName = "Warp Studio"' in text
    assert "simplifies model management, streamlines workflows, and makes prompting easier" in text


def test_the_package_ships_the_updater_data():
    """naming_ai.py reads prompts/naming_system.txt and base_types.py reads
    base_types.json at runtime; a wheel without them breaks AI naming and the
    updater."""
    text = (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"warp_studio.comfy_updater" = ["prompts/*.txt", "base_types.json"]' in text
    assert (PROJECT_ROOT / "comfy_updater" / "prompts" / "naming_system.txt").is_file()
    assert (PROJECT_ROOT / "comfy_updater" / "base_types.json").is_file()


def _fake_folder_paths(monkeypatch, tmp_path, folders):
    import sys
    import types

    custom = tmp_path / "custom_nodes"
    custom.mkdir()
    for folder, name, version in folders:
        path = custom / folder
        path.mkdir()
        (path / "pyproject.toml").write_text(
            f'[project]\nname = "{name}"\nversion = "{version}"\n', encoding="utf-8"
        )
    user = tmp_path / "user"
    user.mkdir()
    fake = types.ModuleType("folder_paths")
    fake.get_folder_paths = lambda kind: [str(custom)]
    fake.get_user_directory = lambda: str(user)
    monkeypatch.setitem(sys.modules, "folder_paths", fake)
    return custom, user


def test_package_stands_down_when_old_warppipe_present(package_loader, monkeypatch, tmp_path):
    import sys

    _, user = _fake_folder_paths(monkeypatch, tmp_path, [("warppipe", "warppipe", "5.0.0")])
    package = package_loader()
    assert package.NODE_CLASS_MAPPINGS == {}
    assert package.NODE_DISPLAY_NAME_MAPPINGS == {}
    assert package.WEB_DIRECTORY == "./standdown"
    assert f"{package.__name__}.warp_pipe" not in sys.modules
    assert not (user / "warp-studio" / "migrated.json").exists()


def test_package_loads_when_detection_raises(package_loader, monkeypatch, tmp_path):
    import pathlib

    _fake_folder_paths(monkeypatch, tmp_path, [("warppipe", "warppipe", "5.0.0")])
    real = pathlib.Path.iterdir

    def boom(self):
        if self.name == "custom_nodes":
            raise PermissionError("nope")
        return real(self)

    monkeypatch.setattr(pathlib.Path, "iterdir", boom)
    package = package_loader()
    assert set(package.NODE_CLASS_MAPPINGS) == EXPECTED


def test_civitai_updater_192_is_active(package_loader, monkeypatch, tmp_path):
    import sys

    _, user = _fake_folder_paths(
        monkeypatch, tmp_path, [("civitai-updater", "civitai-updater", "1.9.2")]
    )
    package = package_loader()
    assert package.NODE_CLASS_MAPPINGS == {}
    assert package.NODE_DISPLAY_NAME_MAPPINGS == {}
    assert package.WEB_DIRECTORY == "./standdown"
    assert f"{package.__name__}.comfy_updater.plugin" not in sys.modules
    assert not (user / "warp-studio" / "migrated.json").exists()


def test_package_runs_and_migrates_beside_goodbye_releases(package_loader, monkeypatch, tmp_path):
    custom, user = _fake_folder_paths(
        monkeypatch,
        tmp_path,
        [("warppipe", "warppipe", "5.1.0"), ("civitai-updater", "civitai-updater", "1.10.0")],
    )
    updater = custom / "civitai-updater"
    (updater / "comfy_updater").mkdir()
    (updater / "comfy_updater" / "plugin.py").write_text("# plugin\n", encoding="utf-8")
    (updater / ".civitai_updater").mkdir()
    (updater / ".civitai_updater" / "config.json").write_text('{"apiKey": "x"}', encoding="utf-8")

    package = package_loader()
    assert set(package.NODE_CLASS_MAPPINGS) == EXPECTED
    assert set(package.NODE_DISPLAY_NAME_MAPPINGS) == EXPECTED
    assert package.WEB_DIRECTORY == "./web"
    # The updater loads the copied config at once and writes it back with its defaults.
    copied = user / "warp-studio" / "updater" / "config.json"
    assert json.loads(copied.read_text(encoding="utf-8"))["apiKey"] == "x"
    assert (user / "warp-studio" / "migrated.json").is_file()
