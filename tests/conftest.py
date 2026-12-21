import importlib.util
import sys
import threading
import time
import types
import uuid
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class FakeTensor:
    def __init__(self, shape):
        self.shape = tuple(shape)


def _fake_numpy():
    numpy_module = types.ModuleType("numpy")
    numpy_module.uint8 = "uint8"
    numpy_module.clip = lambda value, _lo, _hi: value
    return numpy_module


def _install_fake_runtime(monkeypatch):
    torch_module = types.ModuleType("torch")
    torch_module.zeros = lambda shape: FakeTensor(shape)
    monkeypatch.setitem(sys.modules, "torch", torch_module)

    # numpy is not a dependency of this pack - it arrives with ComfyUI - so CI
    # does not install it and the save tests cannot import the real one.
    monkeypatch.setitem(sys.modules, "numpy", _fake_numpy())

    samplers_module = types.ModuleType("comfy.samplers")
    samplers_module.SAMPLER_NAMES = ["euler", "heun"]
    samplers_module.SCHEDULER_HANDLERS = {
        "normal": object(),
        "karras": object(),
        "simple": object(),
    }
    samplers_module.SCHEDULER_NAMES = list(samplers_module.SCHEDULER_HANDLERS)
    samplers_module.KSampler = type(
        "KSampler",
        (),
        {
            "SAMPLERS": samplers_module.SAMPLER_NAMES,
            "SCHEDULERS": samplers_module.SCHEDULER_NAMES,
        },
    )

    comfy_module = types.ModuleType("comfy")
    comfy_module.__path__ = []
    comfy_module.samplers = samplers_module
    monkeypatch.setitem(sys.modules, "comfy", comfy_module)
    monkeypatch.setitem(sys.modules, "comfy.samplers", samplers_module)


def load_warp_pipe(monkeypatch):
    _install_fake_runtime(monkeypatch)

    module_name = "_warppipe_test_" + uuid.uuid4().hex
    spec = importlib.util.spec_from_file_location(module_name, PROJECT_ROOT / "warp_pipe.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, module_name, module)
    spec.loader.exec_module(module)
    return module


def load_package(monkeypatch, data_dir):
    _install_fake_runtime(monkeypatch)

    module_name = "_warppipe_package_test_" + uuid.uuid4().hex
    spec = importlib.util.spec_from_file_location(
        module_name,
        PROJECT_ROOT / "__init__.py",
        submodule_search_locations=[str(PROJECT_ROOT)],
    )
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, module_name, module)
    if "folder_paths" not in sys.modules:
        # Outside ComfyUI the updater keeps its data in the package folder, which
        # here is the working copy.
        plugin = importlib.import_module(module_name + ".comfy_updater.plugin")
        monkeypatch.setattr(plugin, "data_dir_for", lambda _root: data_dir)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def warp_pipe(monkeypatch):
    return load_warp_pipe(monkeypatch)


@pytest.fixture
def package_loader(monkeypatch, tmp_path):
    return lambda: load_package(monkeypatch, tmp_path)


@pytest.fixture(scope="session", autouse=True)
def no_job_outlives_the_tests():
    """Fail the run when a test left updater jobs going.

    Two once restarted each other for the rest of the run, 300,000 threads that
    made GitHub need 14 minutes instead of one, with every test green.
    """
    yield
    end = time.monotonic() + 6  # a stand-in job waits at most 5 seconds
    while True:
        left = [t.name for t in threading.enumerate() if t.name.startswith("civitai-updater-")]
        if not left:
            return
        assert time.monotonic() < end, f"a test left a job running: {left[:3]}"
        time.sleep(0.05)
