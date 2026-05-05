#!/bin/sh
# X session: Openbox (stable WM + ~/.config/openbox/rc.xml) OR Lopsi XWM, then Tk desktop.
# LOPSI_USE_OPENBOX=0 — skip Openbox, use lopsi-xwm if installed (Python WM).
# LOPSI_XWM_DISABLE=1 — no lopsi-xwm when Openbox is off.
export PATH="/usr/local/bin:/usr/bin:/bin"

if [ "${LOPSI_USE_OPENBOX:-1}" = "1" ] && [ -x /usr/bin/openbox ]; then
	openbox >/tmp/openbox.log 2>&1 &
	sleep 0.35
elif [ "${LOPSI_XWM_DISABLE:-0}" != "1" ] && [ -x /usr/local/bin/lopsi-xwm ]; then
	/usr/local/bin/lopsi-xwm &
	sleep 0.15
fi
exec /usr/local/bin/lopsi-session
