"""Package the Windows or macOS build and required notices for a GitHub Release."""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import zipfile


ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from exporter import __version__ as VERSION


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_checksums(lines: list[str]) -> None:
    checksums = ROOT / "release" / "SHA256SUMS.txt"
    checksums.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"{checksums} ({checksums.stat().st_size} bytes)")


def _copy_docs(stage: Path) -> None:
    for name in ("使用说明.txt", "README.md", "LICENSE", "THIRD_PARTY_NOTICES.txt"):
        shutil.copy2(ROOT / name, stage / name)
    shutil.copytree(ROOT / "licenses", stage / "licenses", dirs_exist_ok=True)


def package_windows(arch: str) -> tuple[Path, list[str]]:
    exe = ROOT / "dist" / "DyEmojiExporter.exe"
    if not exe.is_file():
        raise SystemExit(f"missing {exe}")
    archive = ROOT / "release" / f"dy_emoji_exporter_v{VERSION}_windows_{arch}.zip"
    archive.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.write(exe, exe.name)
        for name in ("使用说明.txt", "README.md", "LICENSE", "THIRD_PARTY_NOTICES.txt"):
            zf.write(ROOT / name, name)
        for license_path in sorted((ROOT / "licenses").iterdir()):
            if license_path.is_file():
                zf.write(license_path, f"licenses/{license_path.name}")
    lines = [f"{_sha256(exe)}  {exe.name}", f"{_sha256(archive)}  {archive.name}"]
    print(f"{archive} ({archive.stat().st_size} bytes) sha256={_sha256(archive)}")
    return archive, lines


def package_macos(arch: str) -> tuple[Path, list[str]]:
    app = ROOT / "dist" / "DyEmojiExporter.app"
    if not app.is_dir():
        raise SystemExit(f"missing {app}")
    if shutil.which("ditto") is None:
        raise SystemExit("ditto is required to package the macOS app")
    name = f"dy_emoji_exporter_v{VERSION}_macos_{arch}"
    stage = ROOT / "build" / "macos-release" / name
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    subprocess.run(["ditto", str(app), str(stage / "DyEmojiExporter.app")], check=True)
    _copy_docs(stage)
    archive = ROOT / "release" / f"{name}.zip"
    archive.parent.mkdir(parents=True, exist_ok=True)
    if archive.exists():
        archive.unlink()
    subprocess.run(
        ["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(stage), str(archive)],
        check=True,
    )
    digest = _sha256(archive)
    lines = [f"{digest}  {archive.name}"]
    print(f"{archive} ({archive.stat().st_size} bytes) sha256={digest}")
    return archive, lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--platform",
        choices=("windows", "macos"),
        default="windows" if os.name == "nt" else "macos",
    )
    parser.add_argument("--arch", choices=("x64", "arm64"), default=None)
    args = parser.parse_args()
    machine = platform.machine().lower()
    arch = args.arch or ("arm64" if machine in ("arm64", "aarch64") else "x64")
    if args.platform == "windows":
        _archive, lines = package_windows(arch)
    else:
        _archive, lines = package_macos(arch)
    _write_checksums(lines)


if __name__ == "__main__":
    main()
