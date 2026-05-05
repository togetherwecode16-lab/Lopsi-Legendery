#!/bin/sh
# Must delegate to Debian's xinit/Xsession chain (session log → Xsession.d → WM).
# A standalone WM here skips /etc/X11/Xsession entirely (~/.local churn, broken ERRFILE).
. /etc/X11/xinit/xinitrc
