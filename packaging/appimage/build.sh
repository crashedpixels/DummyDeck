#!/usr/bin/env bash
# Build DummyDeck-<version>-x86_64.AppImage.
#
#   packaging/appimage/build.sh <portable-python-dir> <appimagetool> [runtime-file]
#
# <portable-python-dir>: a relocatable CPython 3.12 for x86_64 Linux with Tk, e.g. from
#   python-build-standalone (`uv python install 3.12` puts one under ~/.local/share/uv/python).
# <appimagetool>: https://github.com/AppImage/appimagetool/releases (x86_64; the release workflow uses 1.9.1).
# [runtime-file]: optional AppImage type2 runtime, so appimagetool needs no download.
set -euo pipefail
PY_SRC=$(readlink -f "$1"); TOOL=$(readlink -f "$2"); RUNTIME=${3:+$(readlink -f "$3")}
HERE=$(cd "$(dirname "$0")" && pwd); ROOT=$(cd "$HERE/../.." && pwd)
VERSION=$(sed -n 's/^SERVER_VERSION = "\(.*\)"/\1/p' "$ROOT/desktop/dummydeck_server.py")
BUILD="$ROOT/dist/appimage-build"; APPDIR="$BUILD/DummyDeck.AppDir"; OUT="$ROOT/dist/DummyDeck-$VERSION-x86_64.AppImage"
rm -rf "$BUILD"; mkdir -p "$APPDIR/usr/share/dummydeck"

echo "== Python ($PY_SRC)"
cp -a "$PY_SRC" "$APPDIR/usr/python"
PY="$APPDIR/usr/python/bin/python3"
# Trim what DummyDeck never uses (tests, IDLE, headers, static libraries, pip itself).
L="$APPDIR/usr/python/lib/python3.12"
rm -rf "$L/test" "$L/idlelib" "$L/ensurepip" "$L/lib2to3" "$L/turtledemo" "$L/tkinter/test" \
       "$L"/config-3.12-* "$L/site-packages/pip" "$L"/site-packages/pip-* \
       "$APPDIR/usr/python/include" "$APPDIR/usr/python/share" \
       "$APPDIR/usr/python/bin/idle3"* "$APPDIR/usr/python/bin/pip"* "$APPDIR/usr/python/bin/2to3"*
find "$APPDIR/usr/python" -name '*.a' -delete
find "$APPDIR/usr/python" -name '__pycache__' -type d -prune -exec rm -rf {} +
"$PY" -E -s -m compileall -q -j 0 "$L" >/dev/null || true

echo "== DummyDeck $VERSION"
( cd "$ROOT/desktop" && tar --exclude='__pycache__' --exclude='tests' --exclude='images' \
    --exclude='config.json' --exclude='config.tmp' -cf - . ) | tar -xf - -C "$APPDIR/usr/share/dummydeck"
"$PY" -E -s -m compileall -q "$APPDIR/usr/share/dummydeck" >/dev/null

install -m 755 "$HERE/AppRun" "$APPDIR/AppRun"
install -m 644 "$HERE/dummydeck.desktop" "$APPDIR/dummydeck.desktop"
cp "$HERE/dummydeck.png" "$APPDIR/dummydeck.png"
ln -sf dummydeck.png "$APPDIR/.DirIcon"

echo "== Packing"
ARGS=(--no-appstream)
[ -n "$RUNTIME" ] && ARGS+=(--runtime-file "$RUNTIME")
ARCH=x86_64 "$TOOL" --appimage-extract-and-run "${ARGS[@]}" "$APPDIR" "$OUT" >/dev/null
chmod +x "$OUT"
echo "Built $OUT ($(du -h "$OUT" | cut -f1))"
