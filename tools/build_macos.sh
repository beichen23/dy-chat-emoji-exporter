#!/usr/bin/env bash
set -euo pipefail

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "build_macos.sh must run on macOS" >&2
  exit 2
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PY="${PYTHON:-python3}"
VERSION="$("$PY" -c 'from exporter import __version__; print(__version__)')"

RAW_ARCH="${ARCH:-$(uname -m)}"
case "$RAW_ARCH" in
  arm64|aarch64)
    ARCH="arm64"
    LIPO_ARCH="arm64"
    ;;
  x86_64|amd64|x64)
    ARCH="x64"
    LIPO_ARCH="x86_64"
    ;;
  *)
    echo "unsupported macOS architecture: $RAW_ARCH" >&2
    exit 2
    ;;
esac

echo "Building DyEmojiExporter v$VERSION for macOS $ARCH ..."
"$PY" -m PyInstaller --noconfirm --clean --onedir --windowed \
  --name DyEmojiExporter \
  --osx-bundle-identifier com.beichen23.dyemojiexporter \
  --icon "$ROOT/assets/app.icns" \
  --add-data "$ROOT/assets:assets" \
  --collect-all playwright --collect-all PIL \
  --distpath "$ROOT/dist" --workpath "$ROOT/build" --specpath "$ROOT/build" \
  "$ROOT/main.py"

APP="$ROOT/dist/DyEmojiExporter.app"
PLIST="$APP/Contents/Info.plist"
"$PY" - "$PLIST" "$VERSION" <<'PY'
import plistlib
from pathlib import Path
import sys

plist = Path(sys.argv[1])
version = sys.argv[2]
with plist.open("rb") as stream:
    info = plistlib.load(stream)
info["CFBundleShortVersionString"] = version
info["CFBundleVersion"] = version
info["NSHighResolutionCapable"] = True
info["LSApplicationCategoryType"] = "public.app-category.utilities"
with plist.open("wb") as stream:
    plistlib.dump(info, stream, fmt=plistlib.FMT_XML)
PY

xattr -cr "$APP" 2>/dev/null || true
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict --verbose=2 "$APP"

MAIN_BINARY="$APP/Contents/MacOS/DyEmojiExporter"
ACTUAL_ARCHS="$(lipo -archs "$MAIN_BINARY")"
echo "Main executable architectures: $ACTUAL_ARCHS"
if [[ "$ACTUAL_ARCHS" != *"$LIPO_ARCH"* ]]; then
  echo "expected architecture $LIPO_ARCH, got: $ACTUAL_ARCHS" >&2
  exit 1
fi

SELFTEST_FILE="${RUNNER_TEMP:-/tmp}/dy_selftest_exe_${ARCH}.json"
set +e
"$MAIN_BINARY" --self-test "$SELFTEST_FILE"
SELFTEST_STATUS=$?
set -e
if [[ ! -f "$SELFTEST_FILE" ]]; then
  echo "self-test did not produce $SELFTEST_FILE (exit $SELFTEST_STATUS)" >&2
  exit 1
fi
"$PY" -X utf8 - "$SELFTEST_FILE" "$SELFTEST_STATUS" <<'PY'
import json
from pathlib import Path
import sys

result = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
print("Self-test result:", json.dumps(result, ensure_ascii=False, indent=2))
if sys.argv[2] != "0" or not result.get("ok"):
    raise SystemExit("built app self-test failed")
PY

"$PY" -X utf8 "$ROOT/tools/package_release.py" --platform macos --arch "$ARCH"
echo "macOS $ARCH build finished."
