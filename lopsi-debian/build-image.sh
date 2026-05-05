#!/usr/bin/env bash
# Build rootfs (mmdebstrap) and pack into a raw QEMU disk image.
# Requires: root, network, mmdebstrap, util-linux, e2fsprogs.
# Usage: sudo ./build-image.sh
set -Eeuo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

if [[ "$(id -u)" -ne 0 ]]; then
	echo "Run as root (needs chroot + loop device), e.g.: sudo $0" >&2
	exit 1
fi

echo "=== Step 1/2: rootfs (mmdebstrap) ==="
./mkrootfs.sh

echo ""
echo "=== Step 2/2: disk image (ext4) ==="
./mkimage.sh

OUT="${LOPSI_OUT:-$HERE/out}"
IMG="${LOPSI_IMG:-$OUT/lopsi-debian.img}"
echo ""
echo "=== Done ==="
echo "Image:  $IMG"
echo "Boot:   $HERE/run-qemu.sh"
echo "         (or: cd $HERE && ./run-qemu.sh)"
