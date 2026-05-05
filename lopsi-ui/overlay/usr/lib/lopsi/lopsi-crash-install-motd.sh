#!/bin/sh
# Install login MOTD fragment after reboot so users see recovery hint (PAM prints motd.d).
set -eu
RR=/ram_restore
SRC="$RR/motd_fragment"
DST=/etc/motd.d/01-lopsi-crash
if [ ! -f "$SRC" ]; then
	exit 0
fi
mkdir -p /etc/motd.d 2>/dev/null || exit 0
cp -f "$SRC" "$DST" 2>/dev/null || true
