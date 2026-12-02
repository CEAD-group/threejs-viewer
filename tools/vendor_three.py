"""Vendor the three.js modules the viewer imports into viewer/static/three/.

Usage:
    uv run python tools/vendor_three.py

Downloads the npm tarball for ``THREE_VERSION`` in viewer/build.py, checks
its registry integrity hash, and copies the transitive import closure of
viewer.js and controls.js verbatim (package layout kept), plus three's
LICENSE. Run it after bumping ``THREE_VERSION`` or adding a ``three/addons``
import, then rebuild viewer.html. This is the only step that needs network.
"""

import base64
import hashlib
import importlib.util
import io
import json
import shutil
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD_PY = ROOT / "src" / "threejs_viewer" / "viewer" / "build.py"


def _load_build():
    spec = importlib.util.spec_from_file_location("viewer_build", BUILD_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as resp:
        return resp.read()


def main() -> None:
    build = _load_build()
    version = build.THREE_VERSION
    meta = json.loads(_fetch(f"https://registry.npmjs.org/three/{version}"))
    tarball = _fetch(meta["dist"]["tarball"])
    algo, _, expected = meta["dist"]["integrity"].partition("-")
    if (
        algo != "sha512"
        or base64.b64encode(hashlib.sha512(tarball).digest()).decode() != expected
    ):
        sys.exit(f"three@{version} tarball does not match its registry integrity")

    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as tf:
        files = {
            m.name.removeprefix("package/"): tf.extractfile(m).read()
            for m in tf.getmembers()
            if m.isfile()
        }

    def read(path):
        raw = files.get(path)
        return raw.decode("utf-8") if raw is not None else None

    paths = sorted(build.three_closure(read)) + ["LICENSE"]
    shutil.rmtree(build.THREE_DIR, ignore_errors=True)
    for path in paths:
        dest = build.THREE_DIR / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(files[path])
    print(f"Vendored {len(paths)} files of three@{version} into {build.THREE_DIR}")


if __name__ == "__main__":
    main()
