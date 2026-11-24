"""Test doubles and helpers for Pepper greeter.

``main.py`` is loaded by path. ``SpecRobot`` (where there is one) stands in for a robot: the real
adapter class, autospecced, recording every call. ``run_steps`` runs the app's ``setup()`` and
``loop()`` as the SDK does, waiting each tick for the call the app has in flight on its own thread;
``built_manifest`` runs ``monorobot build`` on a copy of the app.

Run with the engine's Python: ``"$MR/.venv/bin/python" -m pytest -q``.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tarfile
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

APP_DIR = Path(__file__).resolve().parents[1]
APP_CLASS = "PepperGreeter"
TOKEN_VARS = ("MONOROBOT_GITHUB_TOKEN", "MONOROBOT_SIGNING_KEY", "GH_TOKEN", "GITHUB_TOKEN", "HF_TOKEN")
# The sim-only interlock and its two switches: on in every test and in every engine a test starts.
SIM_ONLY_SWITCHES = {"MONOROBOT_SIM_ONLY": "1", "MONOROBOT_USB_WATCH": "0", "MONOROBOT_FAKE_CAMERAS": "0"}


def load_main() -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"{APP_DIR.name.replace('-', '_')}_main", APP_DIR / "main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module          # dataclasses look their module up by name
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def main() -> ModuleType:
    return load_main()


@pytest.fixture(autouse=True)
def _sandbox_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """HOME and MONOROBOT_HOME point into the test's temp folder, checked before the test starts. No tokens,
    and the sim-only interlock is on: no serial port, no USB watcher, no real camera."""
    (tmp_path / "home").mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MONOROBOT_HOME", str(tmp_path / "monorobot-home"))
    for name in ("HOME", "MONOROBOT_HOME"):
        assert Path(os.environ[name]).resolve().is_relative_to(tmp_path.resolve()), f"{name} is outside the temp folder"
    for name in TOKEN_VARS:
        monkeypatch.delenv(name, raising=False)
    for name, value in SIM_ONLY_SWITCHES.items():
        monkeypatch.setenv(name, value)


class SpecRobot:
    """A double of the real adapter class of ``robot_type`` (``create_autospec``): a method the adapter doesn't
    have, or a call its signature doesn't take, fails the test. Every call is recorded in ``calls`` as
    ``(name, args, kwargs)``. Methods answer True unless ``answers`` says otherwise (a value, or a callable
    called with the call's arguments); ``raises`` makes one raise."""

    def __init__(self, robot_type: str, answers: dict[str, Any] | None = None,
                 raises: dict[str, BaseException] | None = None) -> None:
        import inspect
        from unittest.mock import create_autospec

        from monorobot.hal.registry import get_adapter_class

        cls = get_adapter_class(robot_type)
        mock = create_autospec(cls, instance=True)
        for name, member in inspect.getmembers(cls):
            if not name.startswith("_") and inspect.isfunction(member):
                getattr(mock, name).return_value = True
        for name, answer in (answers or {}).items():
            method = getattr(mock, name)          # AttributeError for a method the adapter doesn't have
            if callable(answer):
                method.side_effect = answer
            else:
                method.return_value = answer
        for name, exc in (raises or {}).items():
            getattr(mock, name).side_effect = exc
        self._mock = mock
        self.robot_type = robot_type

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self._mock, name)

    @property
    def calls(self) -> list[tuple[str, tuple, dict]]:
        return [(name, tuple(args), dict(kwargs)) for name, args, kwargs in self._mock.mock_calls if "." not in name]

    def names(self) -> list[str]:
        return [name for name, *_ in self.calls]


def make_app(main: ModuleType, robot: Any, robot_type: str) -> Any:
    """The app on ``robot``, configured from its own ``robot.yaml`` with ``robot_type`` as the run's type."""
    from monorobot.sdk.app_config import AppConfig

    config = AppConfig.load(APP_DIR / "robot.yaml")
    config.robot.type = robot_type
    app = getattr(main, APP_CLASS)(config)
    app.robot = robot
    calls: list[int] = []
    original = app.finish

    def finish() -> None:
        calls.append(app.tick)
        original()

    app.finish = finish
    app.finish_calls = calls
    return app


def run_ticks(app: Any, n: int, *, before_tick: Callable[[Any], None] | None = None) -> Any:
    """``setup()``, then ``loop()`` up to ``n`` times with ``app.tick`` advanced, as the SDK runs it. Stops after
    the tick that calls ``finish()``. No sleeping: the app counts ticks as its clock."""
    app.setup()
    for _ in range(n):
        if app.finish_calls:
            break
        if before_tick is not None:
            before_tick(app)
        app.loop()
        app.tick += 1
    return app


def run_steps(app: Any, n: int = 20000) -> Any:
    """``run_ticks``, waiting each tick for the call the app has in flight on its own thread."""
    return run_ticks(app, n, before_tick=lambda a: a.mover.join(5.0) if getattr(a, "mover", None) else None)


def built_manifest(tmp_path: Path) -> tuple[dict[str, Any], list[str]]:
    """Run ``monorobot build`` on a copy of the app folder; return the package's manifest and member names.

    The engine is the one running these tests. The build runs in a sandbox home with no tokens and the sim-only
    interlock on.
    """
    copy = tmp_path / "build" / APP_DIR.name
    shutil.copytree(APP_DIR, copy, ignore=shutil.ignore_patterns(".git", "dist", "__pycache__", ".pytest_cache"))
    home = tmp_path / "build-home"
    (home / "gh").mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if k not in TOKEN_VARS}
    env.update({"HOME": str(home), "MONOROBOT_HOME": str(home / ".monorobot"), "GH_CONFIG_DIR": str(home / "gh")})
    env.update(SIM_ONLY_SWITCHES)
    out = tmp_path / "build" / "out"
    proc = subprocess.run(
        [sys.executable, "-m", "monorobot", "build", str(copy), "--out-dir", str(out)],
        cwd=copy, env=env, capture_output=True, text=True, timeout=120, check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    packages = list(out.glob("*.mrbot"))
    assert len(packages) == 1, packages
    with tarfile.open(packages[0], "r:gz") as tar:
        names = tar.getnames()
        member = tar.extractfile("manifest.json")
        assert member is not None
        manifest = json.loads(member.read())
    return manifest, names
