"""Package the Windows executable and required notices for the GitHub Release."""

from __future__ import annotations

import hashlib
from pathlib import Path
import zipfile


ROOT = Path(__file__).resolve().parent.parent
VERSION = "1.2.0"
ARCHIVE = ROOT / "release" / f"dy收藏表情导出工具_v{VERSION}.zip"


def main() -> None:
    exe = ROOT / "dist" / "DyEmojiExporter.exe"
    if not exe.is_file():
        raise SystemExit(f"missing {exe}")
    ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(ARCHIVE, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.write(exe, exe.name)
        for name in ("使用说明.txt", "README.md", "LICENSE", "THIRD_PARTY_NOTICES.txt"):
            zf.write(ROOT / name, name)
        for license_path in sorted((ROOT / "licenses").iterdir()):
            if license_path.is_file():
                zf.write(license_path, f"licenses/{license_path.name}")
    digest = hashlib.sha256(ARCHIVE.read_bytes()).hexdigest()
    checksums = ARCHIVE.with_name("SHA256SUMS.txt")
    checksums.write_text(
        f"{hashlib.sha256(exe.read_bytes()).hexdigest()}  {exe.name}\n"
        f"{digest}  {ARCHIVE.name}\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"{ARCHIVE} ({ARCHIVE.stat().st_size} bytes) sha256={digest}")
    print(f"{checksums} ({checksums.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
