"""The production install is hash-locked and complete (security review S10).

requirements.txt pins the direct dependencies only; about twenty runtime packages (anyio, h11,
python-dotenv, which parses the .env holding the secrets, websockets, certifi, cffi...) used to
float, and the production host installed requirements-dev.txt on top. requirements-lock.txt
pins the whole runtime closure with hashes (``npm run api:setup:prod``); these tests keep it in
step with requirements.txt and with the environment the test suite runs in.
"""

from __future__ import annotations

import itertools
import re
import tomllib
from importlib import metadata

from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from cofoundry_api.config import API_ROOT

DEV_ONLY = {"pytest", "pytest-asyncio", "pip-audit", "ruff", "pip", "setuptools", "wheel"}
_HASH = re.compile(r"--hash=sha256:([0-9a-f]{64})")


def read_lock(name: str) -> tuple[dict[str, tuple[Requirement, list[str]]], list[str]]:
    """{canonical name: (requirement, sha256 hashes)} and the ``-r`` includes of a lock file."""
    text = (API_ROOT / name).read_text(encoding="utf-8")
    logical: list[str] = []
    pending = ""
    for raw in text.splitlines():
        line = raw.split(" #", 1)[0].rstrip() if not raw.lstrip().startswith("#") else ""
        if not line and not pending:
            continue
        if line.endswith("\\"):
            pending += line[:-1] + " "
            continue
        logical.append((pending + line).strip())
        pending = ""
    entries: dict[str, tuple[Requirement, list[str]]] = {}
    includes: list[str] = []
    for line in filter(None, logical):
        if line.startswith("-r "):
            includes.append(line[3:].strip())
            continue
        spec = line.split(" --hash=", 1)[0].strip()
        req = Requirement(spec)
        entries[canonicalize_name(req.name)] = (req, _HASH.findall(line))
    return entries, includes


def _environments():
    for (platform, system, os_name), python in itertools.product(
            [("linux", "Linux", "posix"), ("win32", "Windows", "nt"), ("darwin", "Darwin", "posix")],
            ["3.12", "3.13", "3.14"]):
        env = dict(default_environment())
        env.update(sys_platform=platform, platform_system=system, os_name=os_name,
                   python_version=python, python_full_version=f"{python}.0",
                   platform_python_implementation="CPython", implementation_name="cpython")
        yield env


def _direct() -> dict[str, Requirement]:
    reqs = {}
    for line in (API_ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            r = Requirement(line)
            reqs[canonicalize_name(r.name)] = r
    return reqs


def runtime_closure(roots: list[Requirement]) -> dict[str, list[dict[str, str]]]:
    """Every package the roots need on Linux, Windows or macOS with CPython 3.12-3.14 (from the
    installed metadata), with the environments that need it."""
    needed: dict[str, list[dict[str, str]]] = {}
    for env in _environments():
        seen: dict[str, set[str]] = {}
        stack = [(r, set(r.extras)) for r in roots]
        while stack:
            req, extras = stack.pop()
            name = canonicalize_name(req.name)
            if name in seen and extras <= seen[name]:
                continue
            seen.setdefault(name, set()).update(extras)
            needed.setdefault(name, []).append(env)
            try:
                requires = metadata.distribution(name).requires or []
            except metadata.PackageNotFoundError:
                continue  # needed only elsewhere (uvloop on Windows): must still be locked
            for spec in requires:
                child = Requirement(spec)
                if child.marker is None or any(
                        child.marker.evaluate({**env, "extra": extra})
                        for extra in ["", *sorted(seen[name])]):
                    stack.append((child, set(child.extras)))
    return needed


def test_the_runtime_lock_pins_and_hashes_every_package_of_requirements_txt():
    lock, includes = read_lock("requirements-lock.txt")
    assert includes == []
    for name, (req, hashes) in lock.items():
        specs = list(req.specifier)
        assert len(specs) == 1 and specs[0].operator == "==", f"{name} is not pinned exactly"
        assert hashes, f"{name} has no sha256 hash"
    assert not DEV_ONLY & set(lock), "the production lock must not hold development tools"
    for name, req in _direct().items():
        assert name in lock, f"{name} (requirements.txt) is missing from requirements-lock.txt"
        locked = lock[name][0]
        assert str(locked.specifier) == str(req.specifier), name
        assert locked.extras == req.extras, name
    for name, envs in runtime_closure(list(_direct().values())).items():
        assert name in lock, (f"{name} is a runtime dependency missing from requirements-lock.txt; "
                              "regenerate it (header of the file)")
        marker = lock[name][0].marker
        if marker is not None:
            assert all(marker.evaluate({**e, "extra": ""}) for e in envs), name


def test_the_test_suite_runs_on_the_locked_versions():
    """The dev setup installs the lock first, so CI tests exactly what production installs."""
    lock, _ = read_lock("requirements-lock.txt")
    drift = {}
    for name, (req, _hashes) in lock.items():
        try:
            installed = metadata.version(name)
        except metadata.PackageNotFoundError:
            continue  # platform-specific (uvloop on Windows)
        pinned = next(iter(req.specifier)).version
        if installed != pinned:
            drift[name] = (installed, pinned)
    assert not drift, f"apps/api/.venv differs from requirements-lock.txt (run npm run api:setup): {drift}"


def test_the_sentry_lock_adds_the_pinned_sdk_and_its_dependencies_only():
    lock, includes = read_lock("requirements-sentry-lock.txt")
    assert includes == ["requirements-lock.txt"]
    runtime, _ = read_lock("requirements-lock.txt")
    assert not set(lock) & set(runtime)
    assert all(hashes for _req, hashes in lock.values())
    pinned = (API_ROOT / "requirements-sentry.txt").read_text(encoding="utf-8")
    extra = tomllib.loads((API_ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"]["optional-dependencies"]["sentry"][0]
    assert extra in pinned
    assert str(lock["sentry-sdk"][0]) == extra
    try:
        sdk_requires = [Requirement(r) for r in metadata.distribution("sentry-sdk").requires or []
                        if "extra ==" not in r]
        needed = {canonicalize_name(r.name) for r in sdk_requires}
    except metadata.PackageNotFoundError:
        needed = {"urllib3", "certifi"}  # sentry-sdk 2.x Requires-Dist (not installed here)
    assert needed <= set(lock) | set(runtime)
