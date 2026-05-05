# Lopsi Debian: minimal userland (mmdebstrap) + lopsi-ui overlay.
# Run each step on the host (Raspberry Pi 64-bit or other arm64, or set LOPSI_ARCH=amd64 on PC).

.PHONY: all help image build install

all: help

help:
	@echo "One-shot image for QEMU:"
	@echo "  make image                 # same as: sudo ./build-image.sh -> out/lopsi-debian.img"
	@echo "  make build                 # alias for image"
	@echo ""
	@echo "Or step by step:"
	@echo "1. sudo ./mkrootfs.sh        # mmdebstrap minbase + packages + Lopsi UI"
	@echo "2. sudo ./mkimage.sh         # pack out/rootfs into out/lopsi-debian.img"
	@echo "3. ./run-qemu.sh             # test in QEMU (needs linux-image in rootfs)"
	@echo ""
	@echo "Env: LOPSI_ARCH, LOPSI_SUITE, LOPSI_OUT, LOPSI_ROOT_PASSWORD, LOPSI_IMGSIZ, LOPSI_REUSE_ROOTFS"
	@echo "     LOPSI_DEBIAN_KEYRING (if deb.debian.org verify fails, default: /usr/share/keyrings/debian-archive-keyring.gpg)"
	@echo ""
	@echo "There is no 'install' onto the host OS; apply out/lopsi-debian.img in QEMU."

build: image

install:
	@echo "No host install rule: this repo only builds out/lopsi-debian.img for QEMU." >&2
	@echo "" >&2
	@echo "Run: sudo make image   # or sudo ./build-image.sh" >&2
	@echo "Then: ./run-qemu.sh" >&2

image:
	@cd "$(CURDIR)" && sudo ./build-image.sh
