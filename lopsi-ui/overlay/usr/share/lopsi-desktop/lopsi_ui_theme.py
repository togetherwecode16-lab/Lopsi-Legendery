"""
Editable Lopsi desktop colors and paths (Tk theme base).
Change values here; lopsi_desktop.py imports them. Do not import lopsi_desktop from this file.
"""
from __future__ import annotations

# Palette (dark “navy / ice” default)
BG = "#16213e"
CARD = "#1a2540"
CARD_EDGE = "#2d3f66"
ENTRY_BG = "#0e1628"
FG = "#e8eaf0"
FG_MUTED = "#94a3b8"
ACCENT = "#7dd3fc"
BTN_2 = "#3d5280"
DESK_BAR_BG = "#0d1222"
DESK_BAR_HI = "#1a2540"
USER_MENU_FG = "#ff9f4a"

# System paths (not theme, but single place to edit)
MARKER = "/var/lib/lopsi/setup-complete"
LOG_CRASH = "/debug/logs/session/lopsi-desktop-crash.txt"
LOG_OOBE_GUI = "/tmp/lopsi-oobe-gui.log"
APPLY_BIN = "/usr/local/sbin/lopsi-apply-oobe"
OOBE_STEP1_FILE = "/tmp/lopsi-oobe-step1"
OOBE_STEP2_FILE = "/tmp/lopsi-oobe-step2"
OOBE_STEP3_FILE = "/tmp/lopsi-oobe-step3"
