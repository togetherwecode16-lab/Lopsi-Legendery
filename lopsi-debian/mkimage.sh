#!/usr/bin/env bash
# Pack a completed rootfs into a raw ext4 image (one GPT partition) labeled lopsiroot
# to match lopsi-ui/overlay/etc/fstab. Run as root after mkrootfs.sh.
set -Eeuo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${LOPSI_OUT:-$HERE/out}"
ROOTFS="${LOPSI_OUT:-$HERE/out}/rootfs"
IMGSZ="${LOPSI_IMGSIZ:-2G}"
IMG="${LOPSI_IMG:-$OUT/lopsi-debian.img}"
PARTLABEL="${LOPSI_PART_LABEL:-lopsiroot}"

if [[ "$(id -u)" -ne 0 ]]; then
	echo "Run as root: sudo $0" >&2
	exit 1
fi
if [[ ! -d "$ROOTFS" || ! -f "$ROOTFS/etc/debian_version" ]]; then
	echo "Missing rootfs at $ROOTFS (run ./mkrootfs.sh first)" >&2
	exit 1
fi

if ! command -v sfdisk &>/dev/null || ! command -v mkfs.ext4 &>/dev/null; then
	echo "Install: sfdisk (fdisk) util-linux, e2fsprogs" >&2
	exit 1
fi

mkdir -p "$OUT"
rm -f "$IMG"
truncate -s "$IMGSZ" "$IMG"

# Single Linux partition, GPT
sfdisk "$IMG" <<'EOF'
label: gpt
size=, type=linux
EOF

LOOP=
cleanup() {
	if [[ -n "$LOOP" ]]; then
		losetup -d "$LOOP" 2>/dev/null || true
		LOOP=
	fi
}
trap cleanup EXIT

LOOP=$(losetup -fP --show "$IMG")
PART="${LOOP}p1"
[[ -b "$PART" ]]

sync
mkfs.ext4 -F -L "$PARTLABEL" "$PART"
MNT=$(mktemp -d)
mount "$PART" "$MNT"
trap 'umount -f "$MNT" 2>/dev/null; rmdir "$MNT" 2>/dev/null; cleanup' EXIT

rsync -aHAX --info=progress2 --delete \
	--one-file-system --numeric-ids \
	"$ROOTFS"/ "$MNT"/

# Ensure we really use LABEL= in fstab
echo "LABEL=$PARTLABEL	/	ext4	errors=remount-ro	0	1" > "$MNT/etc/fstab"

umount -f "$MNT"
rmdir "$MNT" 2>/dev/null || true
trap cleanup EXIT
cleanup
trap - EXIT

# QEMU opens raw disk read-write (--drive cache=writeback); invoking user needs write permission.
chmod 755 "$OUT" 2>/dev/null || true
chmod 664 "$IMG" 2>/dev/null || true
if [[ -d "$ROOTFS/boot" ]]; then
	chmod 755 "$ROOTFS" 2>/dev/null || true
	chmod -R a+rX "$ROOTFS/boot"
fi

_uid="" _gid=""
if [[ -n "${SUDO_UID:-}" ]] && [[ "${SUDO_UID}" != "0" ]] && id -u "${SUDO_UID}" &>/dev/null; then
	_uid="$SUDO_UID"
	_gid="${SUDO_GID:-$SUDO_UID}"
elif [[ -n "${HERE:-}" ]]; then
	_uid="$(stat -c '%u' "$HERE" 2>/dev/null)" || _uid=""
	_gid="$(stat -c '%g' "$HERE" 2>/dev/null)" || _gid=""
	[[ "${_uid:-0}" == "0" ]] && _uid="" && _gid=""
fi
if [[ -n "${_uid}" ]]; then
	chown "${_uid}:${_gid:-${_uid}}" "$IMG"
else
	# Plain root shell / no usable owner hint (e.g. clone under /root): allow QEMU as any user on dev machines only
	chmod a+rw "$IMG" 2>/dev/null || true
	echo "mkimage.sh: warning set owner with: sudo chown \$USER \"$IMG\" (or sudo make image from your normal account)" >&2
fi

echo "Image ready: $IMG  (ext4 label: $PARTLABEL; boot with: ./run-qemu.sh)"
