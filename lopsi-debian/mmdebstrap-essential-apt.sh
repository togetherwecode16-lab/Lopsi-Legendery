#!/usr/bin/env bash
# mmdebstrap --essential-hook: after essential packages, before --include install.
# Some mmdebstrap/apt combinations leave sources without non-free-firmware, so firmware
# packages are "Unable to locate" even when --components=...non-free-firmware is set.
set -euo pipefail
ROOT="${1:-}"
if [[ -z "${ROOT}" || ! -d "${ROOT}" ]]; then
	echo "mmdebstrap-essential-apt: bad root" >&2
	exit 1
fi
MIRROR="${LOPSI_MM_MIRROR:-http://deb.debian.org/debian}"
SUITE="${LOPSI_MM_SUITE:-bookworm}"

install -d "${ROOT}/etc/apt"
install -d "${ROOT}/etc/apt/sources.list.d"
rm -f "${ROOT}/etc/apt/sources.list"
# Remove deb822 snippets that only enabled "main" (apt merges stanzas but may miss firmware).
if [[ -d "${ROOT}/etc/apt/sources.list.d" ]]; then
	find "${ROOT}/etc/apt/sources.list.d" -maxdepth 1 -name '*.sources' -exec rm -f {} +
fi
cat >"${ROOT}/etc/apt/sources.list" <<EOF
deb ${MIRROR} ${SUITE} main contrib non-free non-free-firmware
EOF
# Do not run chroot apt here: mmdebstrap's "essential" phase leaves a tree that often
# does not have apt-get yet; the next mmdebstrap step runs apt against this sources.list.
