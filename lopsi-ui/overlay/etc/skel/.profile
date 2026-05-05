# Lopsi — user profile (Debian)
export PATH="/usr/local/bin:/usr/bin:/bin"

# Optional crash recovery: export LOPSI_AUTO_CRASH_RESTORE=1 to run lopsi-crash-restore when /ram_restore/restore.list exists.
if [ "${LOPSI_AUTO_CRASH_RESTORE:-0}" = "1" ] && [ -r /ram_restore/restore.list ] && command -v lopsi-crash-restore >/dev/null 2>&1; then
	lopsi-crash-restore || true
fi

# Keep HOME/USER in sync if OOBE renamed the account (same tty session as startx).
if [ -z "${DISPLAY-}" ] && [ "$(tty 2>/dev/null)" = "/dev/tty1" ]; then
	_HOME="$(getent passwd "$(id -u)" | cut -d: -f6)"
	_LOGIN="$(getent passwd "$(id -u)" | cut -d: -f1)"
	[ -n "$_HOME" ] && export HOME="$_HOME"
	[ -n "$_LOGIN" ] && export USER="$_LOGIN"
	unset _HOME _LOGIN
fi

# tty1 graphical: default Xorg+startx (reliable/QEMU). For Wayland cage: export LOPSI_SESSION=wayland (seatd + libseat).
if [ -z "${DISPLAY-}" ] && [ -z "${WAYLAND_DISPLAY-}" ] && [ "$(tty 2>/dev/null)" = "/dev/tty1" ]; then
	[ -f /usr/local/bin/lopsi-tty-hint.sh ] && . /usr/local/bin/lopsi-tty-hint.sh

	XDGROOT=/debug/logs/xdg
	mkdir -p "$XDGROOT" 2>/dev/null || true
	_u="$(id -u)"
	mkdir -p "$XDGROOT/uid-${_u}/state" "$XDGROOT/uid-${_u}/data" "$XDGROOT/uid-${_u}/cache" 2>/dev/null || true
	if [ -w "$XDGROOT/uid-${_u}/state" ] 2>/dev/null; then
		export XDG_STATE_HOME="$XDGROOT/uid-${_u}/state"
		export XDG_DATA_HOME="$XDGROOT/uid-${_u}/data"
		export XDG_CACHE_HOME="$XDGROOT/uid-${_u}/cache"
	fi

	if [ "${LOPSI_SESSION:-x11}" != "x11" ] && [ -x /usr/local/bin/lopsi-wayland-session ]; then
		exec /usr/local/bin/lopsi-wayland-session
	fi

	if [ -n "${HOME:-}" ] && [ -f "$HOME/.xinitrc" ] && command -v startx >/dev/null 2>&1; then
		exec startx || {
			echo "Lopsi: startx failed. Session log: ~/.xsession-errors  Mirror: /debug/logs/session/xsession-errors-latest.log  Xorg: /var/log/Xorg.0.log" >&2
			command -v lopsi-first-setup >/dev/null 2>&1 && lopsi-first-setup --recovery 2>/dev/null || true
			exec bash -l
		}
	fi
fi
