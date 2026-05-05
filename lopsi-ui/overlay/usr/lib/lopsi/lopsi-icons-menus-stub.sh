#!/bin/sh
# Placeholder for lopsi-icons-and-menus.service. Full window-manager chrome for arbitrary X11 clients
# requires a real WM/compositor; Lopsi draws titlebars inside Tk for its own windows only.
set -eu
RUN=/run/lopsi
mkdir -p "$RUN" 2>/dev/null || true
echo "$(date -Iseconds) lopsi-icons-and-menus stub (no external WM); Tk apps provide their own chrome." \
	>"$RUN/icons-menus-ready" 2>/dev/null || true
touch "$RUN/icons-menus-ready" 2>/dev/null || true
while sleep 300; do
	touch "$RUN/icons-menus-ready" 2>/dev/null || true
done
