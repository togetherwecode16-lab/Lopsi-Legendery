#!/usr/bin/env bash
# Boot the raw image in QEMU (aarch64 virt). For kernel+initrd, use files from
# the same rootfs build (under out/rootfs/boot/).
set -Eeuo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${LOPSI_OUT:-$HERE/out}"
IMG="${LOPSI_QEMU_IMG:-$OUT/lopsi-debian.img}"
K="$OUT/rootfs"
MEM="${LOPSI_QEMU_MEM:-1G}"
CPU="${LOPSI_QEMU_CPU:-cortex-a72}"

if [[ ! -f "$IMG" ]]; then
	echo "Build image first: sudo ./mkimage.sh" >&2
	exit 1
fi
if [[ ! -r "$IMG" || ! -w "$IMG" ]]; then
	echo "qemu must open $IMG read-write — fix ownership/mode:" >&2
	echo "  sudo chown \"\$(id -un):\$(id -gn)\" \"$IMG\"" >&2
	echo "Then re-run ./run-qemu.sh" >&2
	exit 1
fi

if [[ ! -d "$K/boot" ]]; then
	echo "No out/rootfs/boot — run sudo ./mkrootfs.sh" >&2
	exit 1
fi

# Pick kernel and newest initramfs for the suite in this rootfs
V32=$(ls -1v "$K/boot"/vmlinuz-* 2>/dev/null | tail -1)
I32=$(ls -1t "$K/boot"/initrd.img-* 2>/dev/null | head -1)
if [[ -z "$V32" || ! -f "$V32" ]]; then
	echo "No vmlinuz under $K/boot" >&2
	exit 1
fi
if [[ -z "$I32" || ! -f "$I32" ]]; then
	echo "No initrd in $K/boot" >&2
	exit 1
fi

# tty0: virtio-gpu / DRM fbcon appears in QEMU window; ttyAMA0: serial still works.
# Without console=tty0 the GTK surface often stays blank while login shows on serial.
APPEND="root=LABEL=lopsiroot ro net.ifnames=0 console=tty0 console=ttyAMA0,115200"
if [[ -n "${LOPSI_QEMU_APPEND:-}" ]]; then
	APPEND="$LOPSI_QEMU_APPEND"
fi

exec qemu-system-aarch64 -M virt,highmem=on -cpu "$CPU" -m "$MEM" \
	-kernel "$V32" -initrd "$I32" -append "$APPEND" \
	-drive file="$IMG",if=virtio,format=raw,cache=writeback \
	-device virtio-gpu-pci -device qemu-xhci -device usb-kbd -device usb-tablet \
	-netdev user,id=net0 -device virtio-net-pci,netdev=net0 \
	-serial mon:stdio -display "${LOPSI_QEMU_DISPLAY:-gtk}"
