# Lopsi Legendery OS — minimal Debian userland (mmdebstrap) + lopsi-ui overlay.
# See: lopsi-debian/

.PHONY: all help image build install
.DEFAULT_GOAL := help

all: help

help:
	@$(MAKE) -C lopsi-debian help

build:
	@$(MAKE) -C lopsi-debian build

image:
	@$(MAKE) -C lopsi-debian image

install:
	@$(MAKE) -C lopsi-debian install

lopsi-debian-help:
	@$(MAKE) -C lopsi-debian help
