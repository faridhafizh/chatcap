#!/usr/bin/env bash
# Build the fat (offline) Chatcap .deb package from a staged runtime.
#
# Usage:
#   packaging/linux/build_deb.sh <version> <wheel> [output-dir]
#
# Requires: python3, uv (or $UV), dpkg-deb. Run on Debian/Ubuntu — CI uses
# ubuntu-22.04 for broad glibc compatibility. The runtime (Python + PySide6
# + chatcap) is bundled under /opt/chatcap, so no Python is needed on the
# target machine.
set -euo pipefail

VERSION="${1:?usage: build_deb.sh VERSION WHEEL [OUT_DIR]}"
WHEEL="${2:?usage: build_deb.sh VERSION WHEEL [OUT_DIR]}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
OUT_DIR="${3:-$ROOT/build}"
STAGE="$ROOT/build/stage-deb"
PKG="$ROOT/build/deb-pkg"

case "$(uname -m)" in
  x86_64 | amd64) ARCH="amd64" ;;
  aarch64 | arm64) ARCH="arm64" ;;
  *)
    echo "error: unsupported architecture: $(uname -m)" >&2
    exit 1
    ;;
esac

if ! command -v dpkg-deb >/dev/null 2>&1; then
  echo "error: dpkg-deb not found (run this on Debian/Ubuntu)" >&2
  exit 1
fi

PYTHON_BIN="${PYTHON:-python3}"
"$PYTHON_BIN" "$ROOT/packaging/stage.py" \
  --version "$VERSION" --method deb --wheel "$WHEEL" --out "$STAGE"

rm -rf "$PKG"
mkdir -p \
  "$PKG/opt/chatcap" \
  "$PKG/usr/local/bin" \
  "$PKG/usr/share/applications" \
  "$PKG/usr/share/icons/hicolor/128x128/apps" \
  "$PKG/usr/share/doc/chatcap" \
  "$PKG/DEBIAN"

cp -a "$STAGE/." "$PKG/opt/chatcap/"
chmod 0755 "$PKG/opt/chatcap/bin/chatcap" "$PKG/opt/chatcap/bin/chatcap-gui"

ln -sfn /opt/chatcap/bin/chatcap "$PKG/usr/local/bin/chatcap"
ln -sfn /opt/chatcap/bin/chatcap-gui "$PKG/usr/local/bin/chatcap-gui"

install -m 0644 "$SCRIPT_DIR/chatcap.desktop" "$PKG/usr/share/applications/chatcap.desktop"
install -m 0644 "$SCRIPT_DIR/chatcap-gui.desktop" "$PKG/usr/share/applications/chatcap-gui.desktop"
install -m 0644 "$SCRIPT_DIR/chatcap.png" "$PKG/usr/share/icons/hicolor/128x128/apps/chatcap.png"
cp "$ROOT/LICENSE" "$PKG/usr/share/doc/chatcap/copyright"

SIZE_KB="$(du -sk "$PKG" | cut -f1)"

cat >"$PKG/DEBIAN/control" <<EOF
Package: chatcap
Version: $VERSION
Section: utils
Priority: optional
Architecture: $ARCH
Maintainer: Farid Hafizh <faridhafizh@users.noreply.github.com>
Installed-Size: $SIZE_KB
Depends: libc6, libgcc-s1, libgl1, libegl1, libxkbcommon0, libdbus-1-3, libfontconfig1, libglib2.0-0, libxcb-cursor0, libx11-6, libx11-xcb1, libxcb1, libxi6, libxrender1, libxrandr2, libxfixes3
Description: Capture YouTube live chat and comments
 Chatcap captures YouTube live chat and video comments in real time or
 from replays, saves them as JSON or SQLite, and includes offline
 analytics, a terminal UI, a desktop GUI and a browser extension.
EOF

cat >"$PKG/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
chmod 0755 /opt/chatcap/bin/chatcap /opt/chatcap/bin/chatcap-gui 2>/dev/null || true
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database -q /usr/share/applications || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -q -t /usr/share/icons/hicolor || true
fi
exit 0
EOF

cat >"$PKG/DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database -q /usr/share/applications || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -q -t /usr/share/icons/hicolor || true
fi
exit 0
EOF
chmod 0755 "$PKG/DEBIAN/postinst" "$PKG/DEBIAN/postrm"

mkdir -p "$OUT_DIR"
DEB="$OUT_DIR/chatcap_${VERSION}_${ARCH}.deb"
dpkg-deb --build --root-owner-group "$PKG" "$DEB"
echo "Built $DEB"
