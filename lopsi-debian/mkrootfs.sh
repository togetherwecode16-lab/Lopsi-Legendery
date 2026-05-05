#!/usr/bin/env bash
# Build a minimal Debian userland for Lopsi with mmdebstrap (https://github.com/Debian/mmdebstrap).
# Requires: root (sudo), mmdebstrap, and network access to Debian mirrors.
set -Eeuo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOTFS="${LOPSI_OUT:-$HERE/out}/rootfs"
SUITE="${LOPSI_SUITE:-bookworm}"
ARCH="${LOPSI_ARCH:-arm64}"
MIRROR="${LOPSI_MIRROR:-http://deb.debian.org/debian}"
OUT="${LOPSI_OUT:-$HERE/out}"

# Join packages file into comma-separated list for --include
mapfile -t _pkgs < <(grep -v '^\s*#' "$HERE/packages" | sed '/^\s*$/d' | tr -d '\r')
if [[ ${#_pkgs[@]} -eq 0 ]]; then
	echo "No packages in $HERE/packages" >&2
	exit 1
fi
INCLUDE=$(IFS=,; echo "${_pkgs[*]}")

# Bookworm+ firmware lives in non-free-firmware; broad hardware needs contrib too.
COMPONENTS="${LOPSI_COMPONENTS:-main,contrib,non-free,non-free-firmware}"

# Kernel for target arch (required for real hardware / QEMU -kernel)
case "$ARCH" in
	arm64) INCLUDE="$INCLUDE,linux-image-arm64" ;;
	amd64) INCLUDE="$INCLUDE,linux-image-amd64" ;;
	*)
		echo "LOPSI_ARCH=$ARCH: add linux-image-* to packages or extend mkrootfs.sh" >&2
		exit 1
		;;
esac

# x86-only (skip on arm64 Pi images, etc.)
case "$ARCH" in
amd64)
	INCLUDE="$INCLUDE,intel-microcode,amd64-microcode,intel-media-va-driver"
	;;
esac

# Proprietary NVIDIA stack (large + DKMS); optional: LOPSI_INCLUDE_NVIDIA=1 on amd64 images only.
if [[ "$ARCH" == "amd64" && "${LOPSI_INCLUDE_NVIDIA:-0}" == "1" ]]; then
	INCLUDE="$INCLUDE,nvidia-driver,nvidia-kernel-dkms"
fi

if [[ "$(id -u)" -ne 0 ]]; then
	echo "Run as root, e.g.: sudo LOPSI_ARCH=$ARCH LOPSI_SUITE=$SUITE $0" >&2
	exit 1
fi

if ! command -v mmdebstrap >/dev/null 2>&1; then
	echo "Install mmdebstrap: apt install mmdebstrap" >&2
	exit 1
fi

# Debian mirrors are signed with Debian keys. Ubuntu (and some others) only ship Ubuntu keys
# in apt by default — without this, apt in the chroot fails: NO_PUBKEY ... InRelease not signed.
DEBIAN_KEYRING="${LOPSI_DEBIAN_KEYRING:-}"
if [[ -z "$DEBIAN_KEYRING" || ! -f "$DEBIAN_KEYRING" ]]; then
	for candidate in \
		/usr/share/keyrings/debian-archive-keyring.gpg \
		/usr/share/keyrings/debian-archive-keyring.pgp; do
		if [[ -f "$candidate" ]]; then
			DEBIAN_KEYRING=$candidate
			break
		fi
	done
fi
if [[ -z "$DEBIAN_KEYRING" || ! -f "$DEBIAN_KEYRING" ]]; then
	cat >&2 <<'EOF'
Missing Debian archive OpenPGP keyring. mmdebstrap needs it to verify http://deb.debian.org/.

On Ubuntu or mixed systems, install:
  sudo apt install debian-archive-keyring

Then re-run. Or set LOPSI_DEBIAN_KEYRING to a .gpg file that contains Debian archive keys.
EOF
	exit 1
fi

# Reusing a non-empty or partial rootfs often breaks the next run: "mknod: File exists"
# then "hooklistener ... eof on socket". Start clean unless explicitly keeping it.
if [[ -d "$ROOTFS" && "${LOPSI_REUSE_ROOTFS:-0}" != "1" ]]; then
	echo "Removing existing $ROOTFS (set LOPSI_REUSE_ROOTFS=1 to keep and reuse)" >&2
	rm -rf "$ROOTFS"
fi

mkdir -p "$OUT" "$ROOTFS"

export LOPSI_MM_MIRROR="$MIRROR"
export LOPSI_MM_SUITE="$SUITE"

# --variant=minbase: smallest dpkg; then only what we list in --include
# --keyring: verify Debian InRelease (required if host is not Debian, or has no Debian keys)
# aptopt: avoid "couldn't be accessed by user _apt" on var/lib/apt/lists/partial
# essential-hook: force full components on the first real apt (non-free-firmware for firmware-*).
mmdebstrap \
	--arch="$ARCH" \
	--variant=minbase \
	--components="$COMPONENTS" \
	--keyring="$DEBIAN_KEYRING" \
	--aptopt='APT::Sandbox::User "root"' \
	--essential-hook="$HERE/mmdebstrap-essential-apt.sh" \
	--include="$INCLUDE" \
	--customize-hook="$HERE/customize-chroot.sh" \
	--skip=check/empty \
	"$SUITE" \
	"$ROOTFS" \
	"$MIRROR"

echo "Rootfs ready: $ROOTFS"
echo "Next: (optional) $HERE/mkimage.sh   then   $HERE/run-qemu.sh"
