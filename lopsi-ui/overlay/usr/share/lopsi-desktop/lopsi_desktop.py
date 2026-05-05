#!/usr/bin/env python3
"""
Lopsi Legendery desktop — fullscreen Tk shell (OOBE + session). Edit colors/paths in lopsi_ui_theme.py (imported here).
Terminal: default is native xterm (shell lowers so Openbox/xterm is visible). Tk-hosted embed: LOPSI_TERM_HOSTED=1 (or LOPSI_TERM_NATIVE=0).
Bottom peek strip: LOPSI_DESK_EDGE=0 disables (default on; strip uses transparentcolor when supported). LOPSI_DESK_HIDE=none if UI is blank.
Desk bar hover: while the pointer is over the bar bbox, root is lift()+topmost so the bar stays in front until the cursor leaves (LOPSI_DESK_BAR_FOCUS_STEAL=1 also temp-steals X focus; default 0).
Bottom band / thin edge strip: no full-screen raise (stacking=False) unless the pointer is on the actual control bar widget tree.
"""
from __future__ import annotations

import json
import os
import pwd
import shlex
import signal
import subprocess
import tempfile
import threading
import time
import traceback

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from lopsi_ui_theme import (
    ACCENT,
    APPLY_BIN,
    BG,
    BTN_2,
    CARD,
    CARD_EDGE,
    DESK_BAR_BG,
    DESK_BAR_HI,
    ENTRY_BG,
    FG,
    FG_MUTED,
    LOG_CRASH,
    LOG_OOBE_GUI,
    MARKER,
    OOBE_STEP1_FILE,
    OOBE_STEP2_FILE,
    OOBE_STEP3_FILE,
    USER_MENU_FG,
)


def _oob_gui_log(msg: str) -> None:
    line = f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {msg}\n"
    for path in (LOG_OOBE_GUI, "/debug/logs/session/oobe-gui.log"):
        try:
            d = os.path.dirname(path)
            if d:
                os.makedirs(d, mode=0o755, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass


def _oob_read_log_tail(max_chars: int = 3500) -> str:
    """Best-effort tail of OOBE GUI log for error dialogs (Tk Message can hide details)."""
    parts: list[str] = []
    for path in (LOG_OOBE_GUI, "/debug/logs/session/oobe-gui.log"):
        try:
            with open(path, "rb") as f:
                f.seek(0, os.SEEK_END)
                sz = f.tell()
                f.seek(max(0, sz - 8000))
                raw = f.read().decode(errors="replace")
        except OSError:
            continue
        if raw.strip():
            parts.append(f"--- {path} (tail) ---\n{raw.strip()[-max_chars:]}")
            break
    return "\n".join(parts) if parts else "(Log file not readable yet.)"


def _oob_one_line(field: str) -> str:
    return " ".join(field.replace("\r", " ").split())


def _oob_username_ok(u: str) -> bool:
    if not u or u == "root":
        return False
    if len(u) > 32 or not (("a" <= u[0] <= "z") or u[0] == "_"):
        return False
    for c in u[1:]:
        if c.isdigit() or c == "-" or ("a" <= c <= "z") or c == "_":
            continue
        return False
    return True


def _path_search_dirs() -> list[str]:
    # X sessions often set a minimal PATH without /usr/sbin (where Debian puts sudo).
    standard = (
        "/usr/local/sbin",
        "/usr/local/bin",
        "/usr/sbin",
        "/usr/bin",
        "/sbin",
        "/bin",
    )
    seen: set[str] = set()
    out: list[str] = []
    for d in os.environ.get("PATH", "").split(os.pathsep):
        d = d.strip()
        if d and d not in seen:
            seen.add(d)
            out.append(d)
    for d in standard:
        if d not in seen:
            seen.add(d)
            out.append(d)
    return out if out else list(standard)


def _path_for_exec() -> str:
    return os.pathsep.join(_path_search_dirs())


def _x11_focus_window_id() -> int | None:
    """Current X11 input-focus window id, or None (PointerRoot / unavailable)."""
    try:
        from Xlib import X  # type: ignore[import-untyped]
        from Xlib.display import Display  # type: ignore[import-untyped]
        from Xlib.error import XError  # type: ignore[import-untyped]
    except ImportError:
        return None
    try:
        d = Display()
        r = d.get_input_focus()
        fw = r.focus
        if fw in (X.PointerRoot, X.NONE, None):
            return None
        wid = getattr(fw, "id", None)
        if wid is None:
            return None
        return int(wid)
    except (OSError, TypeError, ValueError, XError):
        return None


def _x11_focus_set_window(wid: int) -> None:
    """Best-effort X11 focus to an existing window id (e.g. restore after desk bar hover)."""
    if wid <= 0:
        return
    try:
        from Xlib import X  # type: ignore[import-untyped]
        from Xlib.display import Display  # type: ignore[import-untyped]
        from Xlib.error import XError  # type: ignore[import-untyped]
    except ImportError:
        return
    try:
        d = Display()
        w = d.create_resource_object("window", wid)
        d.set_input_focus(w, X.RevertToPointerRoot, X.CurrentTime)
        d.sync()
    except (OSError, TypeError, ValueError, XError):
        pass


def _which(name: str) -> str | None:
    for d in _path_search_dirs():
        p = os.path.join(d, name)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


def _ps_bin() -> str:
    for p in ("/usr/bin/ps", "/bin/ps"):
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return _which("ps") or "ps"


def _ps_env() -> dict[str, str]:
    """Stable, English ps column headers for Management Viewer."""
    e = os.environ.copy()
    e.setdefault("LANG", "C")
    e.setdefault("LC_ALL", "C")
    return e


def _term_use_native_xterm() -> bool:
    """Prefer real xterm under lopsi-xwm; Tk -into embed is opt-in (LOPSI_TERM_HOSTED=1)."""
    if os.environ.get("LOPSI_TERM_HOSTED", "").strip() == "1":
        return False
    v = os.environ.get("LOPSI_TERM_NATIVE", "").strip()
    if v == "0":
        return False
    if v == "1":
        return True
    return True


def _desk_bottom_band_px() -> int:
    """Screen px from bottom used to peek the desk bar over native windows."""
    try:
        return max(72, int(os.environ.get("LOPSI_DESK_BOTTOM_BAND", "120")))
    except ValueError:
        return 120


def _desk_edge_strip_px() -> int:
    """Height of the invisible topmost strip at the screen bottom (native xterm / external windows)."""
    try:
        return max(4, int(os.environ.get("LOPSI_DESK_EDGE_PX", "14")))
    except ValueError:
        return 14


def _desk_edge_strip_enabled() -> bool:
    """Bottom peek strip for raising Lopsi when xterm covers the desk. Set LOPSI_DESK_EDGE=0 to disable."""
    return os.environ.get("LOPSI_DESK_EDGE", "1").strip() != "0"


def _safe_int(o: object, default: int) -> int:
    """JSON/state values may be wrong type; avoid crashing refresh loops."""
    if isinstance(o, bool):
        return int(o)
    if isinstance(o, int):
        return o
    if isinstance(o, float):
        return int(o)
    if isinstance(o, str):
        try:
            return int(o.strip(), 10)
        except ValueError:
            return default
    return default


def _terminal_xterm_path() -> str | None:
    """xterm is required for Lopsi’s Tk-hosted terminal (embedding via -into)."""
    return _which("xterm")


def _terminal_pick_emulator() -> tuple[str, str]:
    """Return (executable, 'urxvt' | 'xterm') for legacy floating fallback when xterm is missing."""
    x = _which("xterm")
    if x:
        return x, "xterm"
    u = _which("urxvt")
    if u:
        return u, "urxvt"
    return "", ""


def _terminal_any_installed() -> bool:
    return bool(_terminal_xterm_path() or _which("urxvt"))


def _terminal_window_alpha() -> float:
    raw = os.environ.get("LOPSI_TERM_ALPHA", "0.88").strip()
    try:
        a = float(raw)
    except ValueError:
        return 0.88
    return max(0.25, min(1.0, a))


def _terminal_embed_probe_s() -> float:
    """How long to wait for xterm -into; early exit triggers opaque / urxvt fallbacks."""
    raw = os.environ.get("LOPSI_TERM_EMBED_PROBE_S", "0.65").strip()
    try:
        v = float(raw)
    except ValueError:
        return 0.65
    return max(0.15, min(2.5, v))


def _urxvt_blur_bg_arg() -> str:
    """urxvt ARGB background: compositor blends for frosted / blurred desktop (not Tk -alpha)."""
    raw = os.environ.get("LOPSI_TERM_BLUR_STRENGTH", "78").strip()
    try:
        n = int(raw, 10)
    except ValueError:
        n = 78
    n = max(0, min(99, n))
    hx = CARD.lstrip("#").lower()
    return f"[{n:02d}]#{hx}"


def _terminal_geometry_windowed_cells(sw: int, sh: int) -> str:
    """Centered xterm geometry in character cells (not fullscreen) for a normal client window."""
    cell_w, cell_h = 7, 15
    margin_x, margin_y = 100, 140
    cols = max(60, min(110, (sw - margin_x) // max(8, cell_w)))
    rows = max(20, min(40, (sh - margin_y) // max(10, cell_h)))
    w_px = cols * cell_w
    h_px = rows * cell_h
    cx = max(8, (sw - w_px) // 2)
    cy = max(8, (sh - h_px) // 2)
    return f"{cols}x{rows}+{cx}+{cy}"


def _terminal_geometry_fullscreen_cells(sw: int, sh: int) -> str:
    """xterm/urxvt -geometry uses character cells, not pixels."""
    cell_w, cell_h = 7, 15
    cols = max(40, sw // cell_w)
    rows = max(12, sh // cell_h)
    return f"{cols}x{rows}+0+0"


def _terminal_session_user() -> str:
    """Account name for the desktop/session UID (title bar); shell inherits the same UID."""
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except (KeyError, OSError):
        u = (os.environ.get("LOGNAME") or os.environ.get("USER") or "user").strip()
        return u or "user"


def _oob_sudo_executable() -> str | None:
    for cand in ("/usr/bin/sudo", "/bin/sudo"):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return _which("sudo")


def _oob_apply_debian_env() -> dict[str, str]:
    """PATH like a normal Debian login shell (getty/TTY), not a minimal X session."""
    env: dict[str, str] = {
        "PATH": _path_for_exec(),
        "HOME": os.path.expanduser("~"),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "LC_ALL": "C",
    }
    for k in ("DISPLAY", "XAUTHORITY", "USER", "LOGNAME", "TERM"):
        v = os.environ.get(k)
        if v:
            env[k] = v
    if "TERM" not in env:
        env["TERM"] = "linux"
    return env


def _oob_wrap_apply_in_script(sudo: str, oobe_args: list[str]) -> list[str]:
    """Run sudo under script(1) so sudo sees a controlling TTY (requiretty policies)."""
    for script_bin in ("/usr/bin/script", "/bin/script"):
        if os.path.isfile(script_bin) and os.access(script_bin, os.X_OK):
            inner_pieces = [sudo, "-n", APPLY_BIN, *oobe_args]
            inner = " ".join(shlex.quote(p) for p in inner_pieces)
            # -q quiet, -e pass through child exit status (util-linux / bsdutils)
            return [script_bin, "-q", "-e", "-c", inner, "/dev/null"]
    return [sudo, "-n", APPLY_BIN, *oobe_args]


class LopsiDesktop:
    def __init__(self) -> None:
        self._apply_started = False
        self._topmost_pulsed = False
        self.root = tk.Tk()
        try:
            self.root.tk.call("wm", "class", self.root, "LopsiShell", "LopsiShell")
        except tk.TclError:
            pass
        self.root.title("Lopsi — first-run setup" if not os.path.isfile(MARKER) else "Lopsi")
        self.root.configure(background=BG)
        # Fullscreen before widgets exist can leave a blank root until layout runs.
        try:
            self.root.configure(cursor="arrow")
            self.root.option_add("*Background", BG)
        except tk.TclError:
            pass

        self.root.bind("<Escape>", lambda e: self.root.attributes("-fullscreen", False))
        self.root.bind("<F11>", lambda e: self._toggle_fullscreen())
        self.root.bind("<Motion>", self._desk_root_motion, add="+")
        try:
            self.title_font = tkfont.Font(family="DejaVu Sans", size=22, weight="bold")
            self.head_font = tkfont.Font(family="DejaVu Sans", size=15, weight="bold")
            self.body_font = tkfont.Font(family="DejaVu Sans", size=11)
            self.body_sm = tkfont.Font(family="DejaVu Sans", size=10)
            self.btn_font = tkfont.Font(family="DejaVu Sans", size=11, weight="bold")
        except tk.TclError:
            self.title_font = self.head_font = self.body_font = self.body_sm = self.btn_font = None  # type: ignore[misc]

        self._apply_ttk_theme()

        self._oob_login = tk.StringVar(value="lopsi")
        self._oob_gecos = tk.StringVar(value="Lopsi user")
        self._oob_p1 = tk.StringVar()
        self._oob_p2 = tk.StringVar()
        self._oob_r1 = tk.StringVar()
        self._oob_r2 = tk.StringVar()
        self._oob_step = 0

        self.root.protocol("WM_DELETE_WINDOW", self._quit_session)

        self.btn_back = None  # type: ignore[var-annotated]
        self.btn_next = None  # type: ignore[var-annotated]
        self._desk_bar = None  # type: ignore[var-annotated]
        self._desk_leave_btn = None  # type: ignore[var-annotated]
        self._term_restore_btn = None  # type: ignore[var-annotated]
        self._minimized_term: tk.Toplevel | None = None
        self._active_hosted_term: tk.Toplevel | None = None
        self._desk_shell_obscured = False
        self._desk_peek_job = None  # type: ignore[assignment]
        self._desk_peek_hold_until = 0.0
        self._desk_edge_win: tk.Toplevel | None = None
        self._tb_session_idx = 0
        self._launcher_lift_job: int | None = None
        self._native_ext_term = False
        self._native_term_proc = None  # optional subprocess handle for native xterm
        self._restore_fs_after_native = False
        self._desk_bar_hover = False
        self._desk_bar_hover_job: int | None = None
        self._desk_bar_focus_session = False
        self._desk_bar_saved_focus_wid: int | None = None
        self._desk_hover_overlay: tk.Toplevel | None = None

        if not os.path.isfile(MARKER):
            self._build_oobe()
        else:
            self._build_desktop()

        self._flush_layout()
        self._present_window_stagger()

    def _flush_layout(self) -> None:
        try:
            self.root.update_idletasks()
            self.root.update()
        except tk.TclError:
            pass

    def _present_window_stagger(self) -> None:
        """Repeat present after layout — bare X / XWayland often needs several passes."""
        self._topmost_pulsed = False
        self._present_window()
        self.root.after(80, self._present_window)
        self.root.after(350, self._present_window)

    def _present_window(self) -> None:
        """Raise Tk after layout; required on bare X / XWayland with no WM stacking."""
        try:
            self.root.update_idletasks()
            sw = max(1, self.root.winfo_screenwidth())
            sh = max(1, self.root.winfo_screenheight())
            self.root.geometry(f"{sw}x{sh}+0+0")
            self.root.attributes("-fullscreen", True)
            self.root.deiconify()
            try:
                self.root.wm_state("normal")
            except tk.TclError:
                pass
            self.root.lift()
            self.root.focus_force()
            if not self._topmost_pulsed:
                self._topmost_pulsed = True
                try:
                    self.root.attributes("-topmost", True)
                except tk.TclError:
                    pass
                self.root.after(450, self._drop_topmost_if_any)
        except tk.TclError:
            pass

    def _drop_topmost_if_any(self) -> None:
        try:
            self.root.attributes("-topmost", False)
        except tk.TclError:
            pass

    # ---------- Dialogs: no tkinter.messagebox (broken grab/map without WM) ----------
    def _dialog_modal(self, title: str, body: str, buttons: tuple[tuple[str, str], ...], wrap: int = 440) -> str:
        """buttons: (return_value, label) ... Returns chosen value."""
        out = {"v": "__cancel__"}
        was_fs = bool(self.root.attributes("-fullscreen"))

        def dismiss(val: str) -> None:
            out["v"] = val
            try:
                top.grab_release()
            except tk.TclError:
                pass
            top.destroy()
            try:
                if self.root.winfo_exists():
                    self.root.attributes("-fullscreen", was_fs)
                    self.root.lift()
                    self.root.focus_force()
            except tk.TclError:
                pass

        self.root.attributes("-fullscreen", False)
        self.root.update_idletasks()

        top = tk.Toplevel(self.root)
        top.title(title)
        top.configure(bg=CARD)
        top.transient(self.root)
        top.protocol("WM_DELETE_WINDOW", lambda: dismiss("__cancel__"))
        frm = tk.Frame(top, bg=CARD, padx=28, pady=22)
        frm.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            frm,
            text=title,
            bg=CARD,
            fg=ACCENT,
            font=self.head_font if self.head_font else ("TkDefaultFont", 13, "bold"),
        ).pack(anchor="w", pady=(0, 10))

        tk.Label(
            frm,
            text=body,
            bg=CARD,
            fg=FG,
            font=self.body_font if self.body_font else ("TkDefaultFont", 11),
            wraplength=wrap,
            justify=tk.LEFT,
            anchor="w",
        ).pack(anchor="w", fill=tk.X)

        row = tk.Frame(frm, bg=CARD)
        row.pack(fill=tk.X, pady=(18, 0))
        for val, lab in reversed(buttons):
            tk.Button(
                row,
                text=lab,
                command=lambda v=val: dismiss(v),
                bg=ACCENT if val in ("ok", "yes") else BTN_2,
                fg="#0c1226" if val in ("ok", "yes") else FG,
                padx=14,
                pady=6,
                cursor="hand2",
            ).pack(side=tk.RIGHT, padx=(8, 0))

        top.update_idletasks()
        w = max(360, top.winfo_reqwidth())
        h = top.winfo_reqheight()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        top.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2)}")

        try:
            top.grab_set()
        except tk.TclError:
            pass
        top.focus_force()
        self.root.wait_window(top)
        return out["v"]

    def _say_error(self, title: str, body: str, *, wrap: int = 520) -> None:
        self._dialog_modal(title, body, (("ok", "OK"),), wrap=wrap)

    def _say_info(self, title: str, body: str) -> None:
        self._dialog_modal(title, body, (("ok", "OK"),))

    def _ask_yes(self, title: str, body: str) -> bool:
        v = self._dialog_modal(title, body, (("no", "No"), ("yes", "Yes")))
        return v == "yes"

    @staticmethod
    def _terminal_shell_users() -> list[str]:
        rows: list[tuple[int, str]] = []
        try:
            with open("/etc/passwd", encoding="utf-8", errors="replace") as f:
                for line in f:
                    parts = line.strip().split(":")
                    if len(parts) < 7:
                        continue
                    name, _pw, uid_s, _gid, _gc, _home, shell = parts[:7]
                    if shell in (
                        "/usr/sbin/nologin",
                        "/bin/false",
                        "/usr/bin/false",
                        "/nonexistent",
                    ):
                        continue
                    if name == "root":
                        continue
                    try:
                        uid = int(uid_s)
                    except ValueError:
                        continue
                    if uid >= 1000:
                        rows.append((uid, name))
        except OSError:
            u = os.environ.get("LOGNAME") or os.environ.get("USER") or "lopsi"
            return [u] if u != "root" else ["lopsi"]
        rows.sort(key=lambda t: t[1].lower())
        seen: set[str] = set()
        out: list[str] = []
        for _uid, name in rows:
            if name not in seen:
                seen.add(name)
                out.append(name)
        return out if out else ["lopsi"]

    def _terminal_login_dialog(self) -> tuple[str, str] | None:
        """Return (username, password) or None if cancelled."""
        users = self._terminal_shell_users()
        result: dict[str, tuple[str, str] | None] = {"v": None}
        was_fs = bool(self.root.attributes("-fullscreen"))

        def restore_main() -> None:
            try:
                if self.root.winfo_exists():
                    self.root.attributes("-fullscreen", was_fs)
                    self.root.lift()
                    self.root.focus_force()
            except tk.TclError:
                pass

        def close_cancel() -> None:
            try:
                top.grab_release()
            except tk.TclError:
                pass
            top.destroy()
            restore_main()

        def close_ok() -> None:
            u = user_var.get().strip()
            if not u:
                return
            result["v"] = (u, pass_entry.get())
            try:
                top.grab_release()
            except tk.TclError:
                pass
            top.destroy()
            # Do not call restore_main() here: it lift()s the desktop before the
            # terminal Toplevel exists, so the shell ends up buried under "Lopsi Desktop".
            # Fullscreen is restored when the terminal closes (_lift_main_fullscreen).

        self.root.attributes("-fullscreen", False)
        self.root.update_idletasks()

        top = tk.Toplevel(self.root)
        top.title("Terminal login")
        top.configure(bg=CARD)
        top.transient(self.root)
        top.protocol("WM_DELETE_WINDOW", close_cancel)
        top.bind("<Escape>", lambda _e: close_cancel())

        frm = tk.Frame(top, bg=CARD, padx=28, pady=22)
        frm.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            frm,
            text="Terminal login",
            bg=CARD,
            fg=ACCENT,
            font=self.head_font if self.head_font else ("TkDefaultFont", 13, "bold"),
        ).pack(anchor="w", pady=(0, 8))

        tk.Label(
            frm,
            text="Select user to log in to the terminal, then enter that user's password.",
            bg=CARD,
            fg=FG,
            font=self.body_font if self.body_font else ("TkDefaultFont", 11),
            wraplength=440,
            justify=tk.LEFT,
            anchor="w",
        ).pack(anchor="w", pady=(0, 14))

        user_var = tk.StringVar(value=users[0] if users else "")
        tk.Label(frm, text="User", bg=CARD, fg=USER_MENU_FG, font=self.body_font).pack(anchor="w", pady=(0, 4))
        cb = ttk.Combobox(
            frm,
            textvariable=user_var,
            values=users,
            state="readonly",
            width=38,
            style="Lopsi.TCombobox",
        )
        if users:
            cb.set(users[0])
        cb.pack(anchor="w", pady=(0, 12))

        tk.Label(frm, text="Password", bg=CARD, fg=FG, font=self.body_font).pack(anchor="w", pady=(0, 4))
        pass_entry = ttk.Entry(frm, show="\u2022", width=40, style="Lopsi.TEntry")
        pass_entry.pack(anchor="w", pady=(0, 18))

        row = tk.Frame(frm, bg=CARD)
        row.pack(fill=tk.X)
        tk.Button(
            row,
            text="Cancel",
            command=close_cancel,
            bg=BTN_2,
            fg=FG,
            padx=14,
            pady=6,
            cursor="hand2",
        ).pack(side=tk.RIGHT, padx=(8, 0))
        tk.Button(
            row,
            text="Open terminal",
            command=close_ok,
            bg=ACCENT,
            fg="#0c1226",
            padx=14,
            pady=6,
            cursor="hand2",
        ).pack(side=tk.RIGHT)

        pass_entry.bind("<Return>", lambda _e: close_ok())
        top.update_idletasks()
        w = max(420, top.winfo_reqwidth())
        h = top.winfo_reqheight()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        top.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2)}")
        try:
            top.grab_set()
        except tk.TclError:
            pass
        pass_entry.focus_set()
        self.root.wait_window(top)
        if result["v"] is None:
            restore_main()
        return result["v"]

    def _apply_ttk_theme(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Lopsi.TFrame", background=CARD)
        style.configure("Lopsi.TLabel", background=CARD, foreground=FG)
        style.configure("Lopsi.TEntry", fieldbackground=ENTRY_BG, foreground=FG, insertcolor=FG)
        style.map("Lopsi.TEntry", fieldbackground=[("readonly", ENTRY_BG), ("disabled", ENTRY_BG)])
        style.configure(
            "Lopsi.TCombobox",
            fieldbackground=ENTRY_BG,
            background=ENTRY_BG,
            foreground=USER_MENU_FG,
            insertcolor=USER_MENU_FG,
            arrowcolor=USER_MENU_FG,
        )
        style.map(
            "Lopsi.TCombobox",
            fieldbackground=[("readonly", ENTRY_BG), ("disabled", ENTRY_BG)],
            foreground=[("readonly", USER_MENU_FG), ("disabled", USER_MENU_FG)],
        )
        try:
            self.root.option_add("*TCombobox*Listbox.background", ENTRY_BG)
            self.root.option_add("*TCombobox*Listbox.foreground", USER_MENU_FG)
            self.root.option_add("*TCombobox*Listbox.selectBackground", "#c45c26")
            self.root.option_add("*TCombobox*Listbox.selectForeground", "#0c1226")
        except tk.TclError:
            pass

    def _toggle_fullscreen(self) -> None:
        cur = self.root.attributes("-fullscreen")
        self.root.attributes("-fullscreen", not cur)

    def _quit_session(self, _evt=None) -> None:
        self.root.destroy()

    def _clear_main(self) -> None:
        try:
            self.root.unbind("<Configure>")
        except tk.TclError:
            pass
        for w in self.root.winfo_children():
            w.destroy()
        self.btn_back = None
        self.btn_next = None
        self._apply_started = False

    def _fullscreen_backdrop(self) -> tk.Frame:
        fill = tk.Frame(self.root, bg=BG, highlightthickness=0)
        fill.pack(fill=tk.BOTH, expand=True)
        return fill

    def _center_card(self, parent: tk.Frame) -> tuple[tk.Frame, tk.Frame]:
        # Grid centering works before the window is mapped; place() often sees 1×1 and hides the card.
        hold = tk.Frame(parent, bg=BG)
        hold.pack(fill=tk.BOTH, expand=True)
        hold.grid_rowconfigure(0, weight=1)
        hold.grid_rowconfigure(1, weight=0)
        hold.grid_rowconfigure(2, weight=1)
        hold.grid_columnconfigure(0, weight=1)
        hold.grid_columnconfigure(1, weight=0)
        hold.grid_columnconfigure(2, weight=1)
        card = tk.Frame(
            hold,
            bg=CARD,
            highlightthickness=1,
            highlightbackground=CARD_EDGE,
            padx=44,
            pady=36,
        )
        card.grid(row=1, column=1)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill=tk.BOTH, expand=True)
        return card, inner

    def _sep(self, parent: tk.Widget) -> None:
        f = tk.Frame(parent, bg=CARD_EDGE, height=1)
        f.pack(fill=tk.X, pady=(20, 20))

    # ---------------- OOBE ----------------
    def _build_oobe(self) -> None:
        self._clear_main()
        self._oob_step = 0

        fill = self._fullscreen_backdrop()
        _card, inner = self._center_card(fill)

        tk.Label(
            inner,
            text="Lopsi Legendery OS",
            bg=CARD,
            fg=ACCENT,
            font=self.title_font if self.title_font else ("TkDefaultFont", 20, "bold"),
        ).pack()

        tk.Label(
            inner,
            text="First-run setup",
            bg=CARD,
            fg=FG_MUTED,
            font=self.body_sm if self.body_sm else ("TkDefaultFont", 10),
        ).pack(pady=(4, 6))

        self._step_lbl = tk.Label(
            inner,
            text="",
            bg=CARD,
            fg=ACCENT,
            font=self.body_sm if self.body_sm else ("TkDefaultFont", 10),
        )
        self._step_lbl.pack(pady=(0, 8))

        self._sep(inner)

        self._oob_center = tk.Frame(inner, bg=CARD)
        self._oob_center.pack(fill=tk.BOTH, expand=True)

        self._sep(inner)

        nav = tk.Frame(inner, bg=CARD)
        nav.pack(fill=tk.X)

        self.btn_next = tk.Button(
            nav,
            text="Continue",
            command=self._oobe_next,
            bg=ACCENT,
            fg="#0c1226",
            font=self.btn_font if self.btn_font else ("TkDefaultFont", 11, "bold"),
            padx=18,
            pady=8,
            activebackground="#9ee2ff",
            activeforeground="#0c1226",
            cursor="hand2",
        )
        self.btn_next.pack(side=tk.RIGHT, padx=(8, 0))

        self.btn_back = tk.Button(
            nav,
            text="Back",
            command=self._oobe_back,
            bg=BTN_2,
            fg=FG,
            padx=16,
            pady=8,
            activebackground="#4a6296",
            activeforeground=FG,
            cursor="hand2",
        )
        self.btn_back.pack(side=tk.RIGHT, padx=(8, 0))

        self._oob_render_panel()

    def _oobe_focus_first_control(self) -> None:
        if self._oob_step == 0:
            try:
                if self.btn_next:
                    self.btn_next.focus_set()
            except tk.TclError:
                pass
            return
        try:
            for ch in self._oob_center.winfo_children():
                if isinstance(ch, ttk.Entry):
                    ch.focus_set()
                    break
        except tk.TclError:
            pass

    def _oob_step_title(self) -> str:
        if self._oob_step <= 0:
            return "Welcome"
        if self._oob_step == 1:
            return "Account"
        if self._oob_step == 2:
            return "Your password"
        if self._oob_step == 3:
            return "Root password"
        return ""

    def _oob_refresh_nav_text(self) -> None:
        if self.btn_next is None:
            return
        try:
            if self._oob_step == 0:
                self.btn_next.config(text="Start", state=tk.NORMAL)
                self.btn_back.pack_forget()
            elif self._oob_step == 3:
                self.btn_next.config(text="Finish", state=tk.NORMAL)
                self.btn_back.pack(side=tk.RIGHT, padx=(8, 0), before=self.btn_next)
                self.btn_back.config(state=tk.NORMAL)
            else:
                self.btn_next.config(text="Next", state=tk.NORMAL)
                self.btn_back.pack(side=tk.RIGHT, padx=(8, 0), before=self.btn_next)
                self.btn_back.config(state=tk.NORMAL)
        except tk.TclError:
            return
        if self._oob_step <= 0:
            st = "Step 1 of 4 — Welcome"
        elif self._oob_step <= 3:
            st = f"Step {self._oob_step + 1} of 4 — {self._oob_step_title()}"
        else:
            st = ""
        if hasattr(self, "_step_lbl"):
            self._step_lbl.config(text=st)

    def _oob_render_panel(self) -> None:
        for w in self._oob_center.winfo_children():
            w.destroy()

        kw = dict(bg=CARD, fg=FG, justify=tk.LEFT)

        if self._oob_step == 0:
            tk.Label(
                self._oob_center,
                text="Create your account and set passwords for this machine.\n\n"
                "Escape toggles fullscreen.",
                font=self.body_font if self.body_font else ("TkDefaultFont", 11),
                **kw,  # type: ignore[misc]
                wraplength=460,
            ).pack(anchor="center")
        elif self._oob_step == 1:
            tk.Label(self._oob_center, text="Login username", font=self.body_font, **kw).pack(anchor="w", pady=(0, 4))
            ttk.Entry(self._oob_center, textvariable=self._oob_login, width=44, style="Lopsi.TEntry").pack(
                anchor="w", pady=(0, 16)
            )
            tk.Label(self._oob_center, text="Display name (optional)", font=self.body_font, **kw).pack(
                anchor="w", pady=(0, 4)
            )
            ttk.Entry(self._oob_center, textvariable=self._oob_gecos, width=44, style="Lopsi.TEntry").pack(anchor="w")
        elif self._oob_step == 2:
            tk.Label(self._oob_center, text="Password for this user", font=self.body_font, **kw).pack(
                anchor="w", pady=(0, 4)
            )
            ttk.Entry(self._oob_center, textvariable=self._oob_p1, show="\u2022", width=44, style="Lopsi.TEntry").pack(
                anchor="w", pady=(0, 16)
            )
            tk.Label(self._oob_center, text="Confirm password", font=self.body_font, **kw).pack(anchor="w", pady=(0, 4))
            ttk.Entry(self._oob_center, textvariable=self._oob_p2, show="\u2022", width=44, style="Lopsi.TEntry").pack(
                anchor="w"
            )
        elif self._oob_step == 3:
            tk.Label(self._oob_center, text="Choose root password", font=self.body_font, **kw).pack(
                anchor="w", pady=(0, 4)
            )
            ttk.Entry(self._oob_center, textvariable=self._oob_r1, show="\u2022", width=44, style="Lopsi.TEntry").pack(
                anchor="w", pady=(0, 16)
            )
            tk.Label(self._oob_center, text="Confirm root password", font=self.body_font, **kw).pack(
                anchor="w", pady=(0, 4)
            )
            ttk.Entry(self._oob_center, textvariable=self._oob_r2, show="\u2022", width=44, style="Lopsi.TEntry").pack(
                anchor="w"
            )

        self._oob_refresh_nav_text()
        self.root.after(30, self._oobe_focus_first_control)

    def _oobe_back(self) -> None:
        if self._apply_started:
            return
        if self._oob_step <= 0:
            return
        self._oob_step -= 1
        self._oob_render_panel()

    def _oobe_next(self) -> None:
        if self._apply_started:
            return
        if self._oob_step == 0:
            self._oob_step = 1
            self._oob_render_panel()
            return

        if self._oob_step == 1:
            u = self._oob_login.get().strip().lower()
            if not _oob_username_ok(u):
                self._say_error(
                    "Invalid",
                    "Username: lowercase letters, digits, hyphen; max 32; first character must be a–z or _ (not root).",
                )
                return
            self._oob_login.set(u)
            self._oob_start_apply_step(1)
            return

        if self._oob_step == 2:
            if self._oob_p1.get() != self._oob_p2.get():
                self._say_error("Mismatch", "Login passwords do not match.")
                return
            if not self._oob_p1.get():
                self._say_error("Invalid", "Login password cannot be empty.")
                return
            self._oob_start_apply_step(2)
            return

        if self._oob_step == 3:
            if self._oob_r1.get() != self._oob_r2.get():
                self._say_error("Mismatch", "Root passwords do not match.")
                return
            if not self._oob_r1.get():
                self._say_error("Invalid", "Root password cannot be empty.")
                return
            self._oob_start_apply_step(3)

    def _oob_apply_cleanup_artifacts(self) -> None:
        f = getattr(self, "_apply_out_f", None)
        if f is not None:
            try:
                f.close()
            except OSError:
                pass
            self._apply_out_f = None  # type: ignore[attr-defined]
        for attr in ("_apply_in_path", "_apply_out_path"):
            p = getattr(self, attr, None)
            if p:
                try:
                    os.unlink(str(p))
                except OSError:
                    pass
                setattr(self, attr, None)
        for sp in (OOBE_STEP1_FILE, OOBE_STEP2_FILE, OOBE_STEP3_FILE):
            try:
                os.unlink(sp)
            except OSError:
                pass

    def _oob_apply_thread_main(self, gen: int, oobe_args: list[str]) -> None:
        sudo = _oob_sudo_executable()
        if not sudo:
            msg = "sudo not found (install sudo or ensure PATH includes /usr/sbin). See log."
            _oob_gui_log(f"sudo not found; tried PATH={_path_for_exec()!r}")

            def bad_sudo() -> None:
                if gen != getattr(self, "_apply_poll_gen", 0):
                    return
                self._oob_apply_cleanup_artifacts()
                self._oobe_apply_handle_oserror(msg)

            self.root.after(0, bad_sudo)
            return

        cmd = _oob_wrap_apply_in_script(sudo, oobe_args)
        self._apply_last_cmd = cmd  # type: ignore[attr-defined]
        env = _oob_apply_debian_env()
        _oob_gui_log(f"apply subprocess cmd={cmd!r}")

        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=120, env=env)
        except subprocess.TimeoutExpired as te:
            tail = ""
            try:
                outb = (te.stdout or b"") + (te.stderr or b"")
                tail = outb.decode(errors="replace")[-800:]
            except Exception:
                pass
            _oob_gui_log(f"apply TIMEOUT after 120s partial={tail!r}")

            def on_timeout() -> None:
                if gen != getattr(self, "_apply_poll_gen", 0):
                    return
                self._oob_apply_cleanup_artifacts()
                self._oobe_apply_handle_timeout(extra_detail=tail)

            self.root.after(0, on_timeout)
            return
        except OSError as e:
            err_s = str(e)
            _oob_gui_log(f"subprocess.run OSError: {err_s!r}")

            def on_err() -> None:
                if gen != getattr(self, "_apply_poll_gen", 0):
                    return
                self._oob_apply_cleanup_artifacts()
                self._oobe_apply_handle_oserror(err_s)

            self.root.after(0, on_err)
            return
        except Exception as e:
            err_s = f"{type(e).__name__}: {e}"
            _oob_gui_log(f"subprocess.run exception: {err_s}\n{traceback.format_exc()}")

            def on_exc() -> None:
                if gen != getattr(self, "_apply_poll_gen", 0):
                    return
                self._oob_apply_cleanup_artifacts()
                self._oobe_apply_handle_oserror(err_s)

            self.root.after(0, on_exc)
            return

        r = subprocess.CompletedProcess(
            cmd,
            proc.returncode,
            proc.stdout or b"",
            proc.stderr or b"",
        )

        def on_done() -> None:
            if gen != getattr(self, "_apply_poll_gen", 0):
                return
            self._oob_apply_cleanup_artifacts()
            out = r.stdout.decode(errors="replace") if r.stdout else ""
            err = r.stderr.decode(errors="replace") if r.stderr else ""
            _oob_gui_log(f"apply subprocess rc={r.returncode} stderr_len={len(err)} stdout_len={len(out)}")
            try:
                self._oobe_apply_handle_result(r)
            except Exception as e:
                _oob_gui_log(f"handle_result: {e!r}\n{traceback.format_exc()}")
                self._oobe_apply_handle_oserror(str(e))

        self.root.after(0, on_done)

    def _oob_start_apply_step(self, step: int) -> None:
        if step not in (1, 2, 3):
            return
        busy = {1: "Saving account…", 2: "Saving login password…", 3: "Saving root password…"}[step]
        self._apply_started = True
        try:
            if self.btn_next is not None:
                self.btn_next.config(state=tk.DISABLED)
            if self.btn_back is not None:
                self.btn_back.config(state=tk.DISABLED)
        except tk.TclError:
            pass
        if hasattr(self, "_step_lbl"):
            self._step_lbl.config(text=busy)

        self._oob_apply_cleanup_artifacts()
        self._apply_poll_gen = getattr(self, "_apply_poll_gen", 0) + 1
        gen = self._apply_poll_gen
        self._apply_last_kind = step  # type: ignore[attr-defined]

        if step == 1:
            path = OOBE_STEP1_FILE
            body = (
                "\n".join([_oob_one_line(self._oob_login.get()), _oob_one_line(self._oob_gecos.get())]) + "\n"
            ).encode()
            oobe_args = ["step1", path]
        elif step == 2:
            path = OOBE_STEP2_FILE
            body = (_oob_one_line(self._oob_p1.get()) + "\n").encode()
            oobe_args = ["step2", path]
        else:
            path = OOBE_STEP3_FILE
            body = (
                "\n".join([_oob_one_line(self._oob_r1.get()), _oob_one_line(self._oob_r2.get())]) + "\n"
            ).encode()
            oobe_args = ["step3", path]

        try:
            with open(path, "wb") as wf:
                wf.write(body)
            os.chmod(path, 0o600)
        except OSError as e:
            self._apply_started = False
            self._oob_refresh_nav_text()
            self._oob_render_panel()
            self._oobe_apply_handle_oserror(str(e))
            return

        _oob_gui_log(f"wrote {path!r} step={step} bytes={len(body)}")
        self._apply_in_path = path  # type: ignore[attr-defined]

        threading.Thread(
            target=self._oob_apply_thread_main,
            args=(gen, oobe_args),
            daemon=True,
        ).start()

    def _oobe_apply_handle_timeout(self, *, extra_detail: str = "") -> None:
        self._apply_started = False
        self._oob_refresh_nav_text()
        self._oob_render_panel()
        detail = ""
        if extra_detail.strip():
            detail = f"\n\nLast output:\n{extra_detail.strip()}"
        self._say_error(
            "Timeout",
            f"Setup took too long (120s). Log: {LOG_OOBE_GUI} (and /debug/logs/session/oobe-gui.log). "
            "Ensure sudo allows lopsi to run lopsi-apply-oobe without a TTY (see /etc/sudoers.d/99-lopsi-oobe)."
            f"{detail}",
        )

    def _oobe_apply_handle_oserror(self, err: str) -> None:
        self._apply_started = False
        self._oob_refresh_nav_text()
        self._oob_render_panel()
        detail = (err or "").strip() or "No short message from the failure."
        tail = _oob_read_log_tail(3200)
        body = f"{detail}\n\n--- Recent OOBE log ---\n{tail}"
        if len(body) > 6500:
            body = body[:6500] + "\n…"
        _oob_gui_log(f"dialog Setup error: {detail!r}")
        self._say_error("Setup error", body, wrap=540)

    def _oobe_apply_handle_result(self, r: subprocess.CompletedProcess[bytes]) -> None:
        err = (r.stderr.decode(errors="replace") if r.stderr else "") + (
            r.stdout.decode(errors="replace") if r.stdout else ""
        )
        combined = err.strip()
        kind = getattr(self, "_apply_last_kind", 3)
        if r.returncode != 0:
            self._apply_started = False
            self._oob_refresh_nav_text()
            self._oob_render_panel()
            msg = (
                combined[-1200:]
                if combined
                else f"Command exited with code {r.returncode} and no output (often: sudo blocked — check requiretty, sudoers, or log)."
            )
            _oob_gui_log(f"apply FAIL rc={r.returncode} msg={msg[:500]!r}")
            tail = _oob_read_log_tail(2000)
            self._say_error(
                "Setup failed",
                f"{msg}\n\n--- Recent OOBE log ---\n{tail}"[:6500],
                wrap=540,
            )
            return
        self._apply_started = False
        if kind == 1:
            self._oob_step = 2
            self._oob_render_panel()
            return
        if kind == 2:
            self._oob_step = 3
            self._oob_render_panel()
            return
        done_msg = "Welcome to Lopsi."
        for line in err.splitlines():
            s = line.strip()
            if s.startswith("Note:"):
                done_msg = done_msg + "\n\n" + s
                break
        self._say_info("Done", done_msg)
        self.root.title("Lopsi")
        self._clear_main()
        self._build_desktop()
        self._flush_layout()
        self._present_window_stagger()

    # ---------------- Desktop ----------------
    def _build_desktop(self) -> None:
        self._clear_main()
        self._launcher_win = None  # type: ignore[attr-defined]
        fill = tk.Frame(self.root, bg=BG, highlightthickness=0)
        fill.pack(fill=tk.BOTH, expand=True)
        fill.grid_rowconfigure(0, weight=1)
        fill.grid_columnconfigure(0, weight=1)

        desk = tk.Frame(fill, bg=BG)
        desk.grid(row=0, column=0, sticky="nsew")
        tk.Label(
            desk,
            text="Lopsi Legendery OS 1",
            bg=BG,
            fg=CARD_EDGE,
            font=self.title_font if self.title_font else ("TkDefaultFont", 26, "bold"),
        ).place(relx=0.5, rely=0.42, anchor=tk.CENTER)
        tk.Label(
            desk,
            text="Open the launcher (L) below to run apps.",
            bg=BG,
            fg=FG_MUTED,
            font=self.body_sm if self.body_sm else ("TkDefaultFont", 10),
        ).place(relx=0.5, rely=0.52, anchor=tk.CENTER)

        # Separate bottom control-bar window: only this strip overlays apps (not full desktop shell).
        bar = tk.Toplevel(self.root)
        bar.overrideredirect(True)
        try:
            # Keep off by default; only force to front while pointer is on control bar.
            bar.attributes("-topmost", False)
        except tk.TclError:
            pass
        bar.configure(bg=DESK_BAR_BG)
        inner_bar = tk.Frame(bar, bg=DESK_BAR_BG)
        inner_bar.pack(fill=tk.BOTH, expand=True, padx=10, pady=7)
        bar.bind(
            "<Configure>",
            lambda _e: None,
        )

        tk.Button(
            inner_bar,
            text="L",
            command=self._open_launcher,
            bg=DESK_BAR_HI,
            fg=ACCENT,
            width=3,
            font=self.head_font if self.head_font else ("TkDefaultFont", 14, "bold"),
            activebackground=CARD_EDGE,
            activeforeground=ACCENT,
            cursor="hand2",
            relief=tk.FLAT,
            highlightthickness=0,
            padx=4,
            pady=2,
        ).pack(side=tk.LEFT)

        tk.Label(
            inner_bar,
            text="Apps",
            bg=DESK_BAR_BG,
            fg=FG_MUTED,
            font=self.body_sm if self.body_sm else ("TkDefaultFont", 10),
        ).pack(side=tk.LEFT, padx=(10, 0))

        self._desk_leave_btn = tk.Button(
            inner_bar,
            text="Leave session",
            command=self._quit_session,
            bg=BTN_2,
            fg=FG,
            font=self.body_sm if self.body_sm else ("TkDefaultFont", 10),
            padx=12,
            pady=4,
            cursor="hand2",
        )
        self._desk_leave_btn.pack(side=tk.RIGHT)
        self._term_restore_btn = tk.Button(
            inner_bar,
            text="Terminal",
            command=self._restore_minimized_terminal,
            bg=CARD_EDGE,
            fg=ACCENT,
            font=self.body_sm if self.body_sm else ("TkDefaultFont", 10),
            padx=12,
            pady=4,
            cursor="hand2",
        )
        self._position_desk_bar_window()
        self.root.bind("<Configure>", lambda _e: self._position_desk_bar_window(), add="+")
        self._desk_bar = bar
        self._bind_desk_bar_hover_tree(bar)

    def _position_desk_bar_window(self) -> None:
        b = getattr(self, "_desk_bar", None)
        if b is None:
            return
        try:
            if not b.winfo_exists():
                return
            sw = int(self.root.winfo_screenwidth())
            sh = int(self.root.winfo_screenheight())
            bh = 52
            b.geometry(f"{max(220, sw)}x{bh}+0+{max(0, sh - bh)}")
            self._position_desk_hover_overlay()
        except tk.TclError:
            pass

    def _position_desk_hover_overlay(self) -> None:
        ov = getattr(self, "_desk_hover_overlay", None)
        if ov is None:
            return
        try:
            if not ov.winfo_exists():
                return
            sw = int(self.root.winfo_screenwidth())
            sh = int(self.root.winfo_screenheight())
            bh = 52
            # Cover everything except the control bar strip.
            ov.geometry(f"{max(220, sw)}x{max(40, sh - bh)}+0+0")
        except tk.TclError:
            pass

    def _show_desk_hover_overlay(self) -> None:
        ov = getattr(self, "_desk_hover_overlay", None)
        if ov is not None:
            try:
                if ov.winfo_exists():
                    ov.deiconify()
                    ov.lift()
                    self._position_desk_hover_overlay()
                    return
            except tk.TclError:
                pass
        try:
            ov = tk.Toplevel(self.root)
            ov.overrideredirect(True)
            ov.configure(bg="#666666")
            try:
                ov.attributes("-alpha", 0.38)
            except tk.TclError:
                pass
            try:
                ov.attributes("-topmost", True)
            except tk.TclError:
                pass
            msg = tk.Label(
                ov,
                text="Cursor on controlbar",
                bg="#666666",
                fg="#000000",
                font=self.head_font if self.head_font else ("TkDefaultFont", 14, "bold"),
            )
            msg.place(relx=0.5, rely=0.5, anchor=tk.CENTER)
            self._desk_hover_overlay = ov
            self._position_desk_hover_overlay()
        except tk.TclError:
            self._desk_hover_overlay = None

    def _hide_desk_hover_overlay(self) -> None:
        ov = getattr(self, "_desk_hover_overlay", None)
        if ov is None:
            return
        try:
            if ov.winfo_exists():
                ov.withdraw()
        except tk.TclError:
            pass

    def _bind_desk_bar_hover_tree(self, w: tk.Misc) -> None:
        """Enter/Leave on bar and all descendants; Leave uses delayed verify so moving between buttons does not drop focus."""

        def _enter(_e: tk.Event | None = None) -> None:
            self._desk_bar_hover = True
            self._cancel_desk_bar_hover_job()
            self._desk_peek_hold_until = max(
                self._desk_peek_hold_until,
                time.monotonic() + 2.0,
            )
            if os.environ.get("LOPSI_DESK_BAR_FOCUS_STEAL", "0").strip() not in (
                "0",
                "false",
                "no",
            ):
                if not getattr(self, "_desk_bar_focus_session", False):
                    self._desk_bar_begin_temp_wm_focus()
                else:
                    self._force_desk_bar_visible(stacking=True)
            else:
                self._force_desk_bar_visible(stacking=True)

        def _leave(_e: tk.Event | None = None) -> None:
            self._desk_bar_hover = False
            self._schedule_desk_bar_hover_verify()

        w.bind("<Enter>", _enter, add="+")
        w.bind("<Leave>", _leave, add="+")
        try:
            for c in w.winfo_children():
                self._bind_desk_bar_hover_tree(c)
        except tk.TclError:
            pass

    def _cancel_desk_bar_hover_job(self) -> None:
        jid = getattr(self, "_desk_bar_hover_job", None)
        if jid is not None:
            try:
                self.root.after_cancel(jid)
            except (tk.TclError, ValueError):
                pass
            self._desk_bar_hover_job = None

    def _schedule_desk_bar_hover_verify(self) -> None:
        self._cancel_desk_bar_hover_job()

        def _verify() -> None:
            self._desk_bar_hover_job = None
            b = getattr(self, "_desk_bar", None)
            if b is None:
                return
            try:
                if not b.winfo_exists():
                    return
                px = int(self.root.winfo_pointerx())
                py = int(self.root.winfo_pointery())
                rx = int(b.winfo_rootx())
                ry = int(b.winfo_rooty())
                rw = int(b.winfo_width())
                rh = int(b.winfo_height())
            except tk.TclError:
                return
            if rx <= px < rx + rw and ry <= py < ry + rh:
                self._desk_bar_hover = True
                self._force_desk_bar_visible(stacking=True)
                return
            self._desk_bar_hover = False
            self._desk_bar_end_temp_wm_focus()
            self._dip_topmost_off()

        try:
            # after_idle: instant pointer check after Leave; sibling Enter in same tick still wins.
            self._desk_bar_hover_job = self.root.after_idle(_verify)
        except tk.TclError:
            pass

    def _cancel_desk_peek_job(self) -> None:
        jid = getattr(self, "_desk_peek_job", None)
        if jid is not None:
            try:
                self.root.after_cancel(jid)
            except (tk.TclError, ValueError):
                pass
            self._desk_peek_job = None

    def _dip_topmost_off(self) -> None:
        try:
            if self.root.winfo_exists():
                self.root.attributes("-topmost", False)
        except tk.TclError:
            pass
        b = getattr(self, "_desk_bar", None)
        if b is not None:
            try:
                if b.winfo_exists():
                    b.attributes("-topmost", False)
            except tk.TclError:
                pass
        self._hide_desk_hover_overlay()

    def _maybe_reobscure_desk(self, y_root: int) -> None:
        """Hide the desk shell again after leaving the bottom band (debounced; respects peek hold)."""
        if not getattr(self, "_desk_shell_obscured", False) or not self._active_hosted_term:
            return
        try:
            if not self._active_hosted_term.winfo_exists():
                return
            fs = bool(self._active_hosted_term.attributes("-fullscreen"))
            sh = self.root.winfo_screenheight()
        except tk.TclError:
            return
        if not fs:
            return
        band = _desk_bottom_band_px()
        if y_root >= sh - band:
            return
        if time.monotonic() < getattr(self, "_desk_peek_hold_until", 0.0):
            return
        self._schedule_deferred_reobscure()

    def _schedule_deferred_reobscure(self) -> None:
        """Avoid hiding the instant the pointer leaves the hot strip (path to L / Leave crosses ‘desk’)."""

        def _apply_reobscure() -> None:
            self._desk_peek_job = None
            if time.monotonic() < getattr(self, "_desk_peek_hold_until", 0.0):
                return
            if not getattr(self, "_desk_shell_obscured", False) or not self._active_hosted_term:
                return
            try:
                if not self._active_hosted_term.winfo_exists():
                    return
                if not bool(self._active_hosted_term.attributes("-fullscreen")):
                    return
                sh = self.root.winfo_screenheight()
                py = int(self.root.winfo_pointery())
            except tk.TclError:
                return
            band = _desk_bottom_band_px()
            if py >= sh - band:
                return
            try:
                self.root.attributes("-alpha", 0.0)
            except tk.TclError:
                pass

        self._cancel_desk_peek_job()
        try:
            self._desk_peek_job = self.root.after(420, _apply_reobscure)
        except tk.TclError:
            pass

    def _desk_bar_begin_temp_wm_focus(self) -> None:
        """Take WM/input focus while the pointer is on the control bar; caller saves prior focus once."""
        try:
            our = int(self.root.winfo_id())
        except tk.TclError:
            our = -1
        cur = _x11_focus_window_id()
        self._desk_bar_focus_session = True
        self._desk_bar_saved_focus_wid = None
        if cur is not None and our >= 0 and cur != our:
            self._desk_bar_saved_focus_wid = cur
        self._force_desk_bar_visible(stacking=True)
        try:
            self.root.focus_force()
        except tk.TclError:
            pass

    def _desk_bar_end_temp_wm_focus(self) -> None:
        """Return X11 focus to the window that had it before the desk bar hover session."""
        if not getattr(self, "_desk_bar_focus_session", False):
            return
        self._desk_bar_focus_session = False
        wid = getattr(self, "_desk_bar_saved_focus_wid", None)
        self._desk_bar_saved_focus_wid = None
        if wid is not None:
            _x11_focus_set_window(wid)

    def _force_desk_bar_visible(self, *, stacking: bool = True) -> None:
        """Ensure control bar is visible; optionally force control-bar stack while hovered."""
        self._desk_peek_hold_until = max(
            self._desk_peek_hold_until,
            time.monotonic() + 0.85,
        )
        self._cancel_desk_peek_job()
        try:
            if self.root.winfo_exists():
                self.root.deiconify()
                self.root.attributes("-alpha", 1.0)
                if stacking:
                    b = getattr(self, "_desk_bar", None)
                    if b is not None and b.winfo_exists():
                        b.deiconify()
                        b.lift()
                        b.attributes("-topmost", True)
                    self._show_desk_hover_overlay()
                self.root.update_idletasks()
        except tk.TclError:
            pass

    def _desk_hot_edge_from_event(self, event: tk.Event) -> None:
        try:
            sh = self.root.winfo_screenheight()
            band = _desk_bottom_band_px()
            if event.y_root >= sh - band:
                self._force_desk_bar_visible(stacking=False)
            else:
                self._maybe_reobscure_desk(int(event.y_root))
        except tk.TclError:
            pass

    def _desk_root_motion(self, event: tk.Event) -> None:
        """When the desktop is overlaid, hide it once pointer leaves bottom zone."""
        try:
            self._desk_hot_edge_from_event(event)
        except tk.TclError:
            pass

    def _ensure_desk_edge_strip(self) -> None:
        if not _desk_edge_strip_enabled():
            return
        if getattr(self, "_desk_edge_win", None) is not None:
            try:
                if self._desk_edge_win.winfo_exists():
                    return
            except tk.TclError:
                pass
        try:
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            edge = tk.Toplevel(self.root)
            edge.overrideredirect(True)
            try:
                edge.attributes("-topmost", True)
            except tk.TclError:
                pass
            # Thin topmost strip so pointer reaches Lopsi even when an external xterm covers the desk.
            eh = _desk_edge_strip_px()
            # One-off RGB so transparentcolor can hide the strip visually (still receives events).
            _magic = "#ff01ff"
            edge.configure(bg=_magic)
            try:
                edge.attributes("-transparentcolor", _magic)
            except tk.TclError:
                try:
                    edge.configure(bg=DESK_BAR_BG)
                    edge.attributes("-alpha", 0.03)
                except tk.TclError:
                    edge.configure(bg=DESK_BAR_BG)
            edge.geometry(f"{max(64, sw)}x{eh}+0+{max(0, sh - eh)}")
            edge.bind(
                "<Enter>",
                lambda _e: self._force_desk_bar_visible(stacking=False),
            )
            edge.bind(
                "<Motion>",
                lambda _e: self._force_desk_bar_visible(stacking=False),
            )
            self._desk_edge_win = edge
        except tk.TclError:
            self._desk_edge_win = None

    def _teardown_desk_edge_strip(self) -> None:
        dw = getattr(self, "_desk_edge_win", None)
        self._desk_edge_win = None
        if dw is None:
            return
        try:
            if dw.winfo_exists():
                dw.destroy()
        except tk.TclError:
            pass

    def _restore_minimized_terminal(self) -> None:
        t = self._minimized_term
        if t is None:
            if self._term_restore_btn is not None:
                try:
                    self._term_restore_btn.pack_forget()
                except tk.TclError:
                    pass
            return
        try:
            if t.winfo_exists():
                t.deiconify()
                try:
                    t.wm_state("normal")
                except tk.TclError:
                    pass
                t.lift()
                t.focus_force()
                self._ensure_desk_edge_strip()
        except tk.TclError:
            pass
        self._minimized_term = None
        if self._term_restore_btn is not None:
            try:
                self._term_restore_btn.pack_forget()
            except tk.TclError:
                pass

    def _next_terminal_backend_session_id(self) -> str:
        """Session names: tb, tb1, tb2, … for lopsi-terminal-backend.service."""
        i = self._tb_session_idx
        self._tb_session_idx = i + 1
        return "tb" if i == 0 else f"tb{i}"

    def _on_hosted_terminal_closed(self) -> None:
        self._active_hosted_term = None
        self._minimized_term = None
        self._cancel_desk_peek_job()
        self._teardown_desk_edge_strip()
        if self._term_restore_btn is not None:
            try:
                self._term_restore_btn.pack_forget()
            except tk.TclError:
                pass

    def _launcher_app_rows(
        self,
    ) -> list[tuple[str, str, object]]:
        """(display name, search keywords, callback taking no args)."""
        rows: list[tuple[str, str, object]] = []
        if _terminal_any_installed():
            rows.append(("Terminal", "terminal shell console cli tty xterm sh bash", self._open_terminal))
        rows.append(
            (
                "Managment Viewer",
                "management manager battery performance process viewer monitor",
                self._open_management_viewer,
            )
        )
        return rows

    def _open_management_viewer(self) -> None:
        self._close_launcher()
        top = tk.Toplevel(self.root)
        top.title("Managment Viewer")
        top.configure(bg=CARD)
        refresh_job: dict[str, int | None] = {"id": None}

        def _close_viewer() -> None:
            jid = refresh_job["id"]
            if jid is not None:
                try:
                    self.root.after_cancel(jid)
                except (tk.TclError, ValueError):
                    pass
                refresh_job["id"] = None
            try:
                top.destroy()
            except tk.TclError:
                pass
            try:
                self._force_desk_bar_visible()
                self.root.after(80, self._dip_topmost_off)
            except tk.TclError:
                pass

        try:
            top.wm_attributes("-type", "normal")
        except tk.TclError:
            pass
        top.protocol("WM_DELETE_WINDOW", _close_viewer)
        top.bind("<Escape>", lambda _e: _close_viewer())

        chrome = tk.Frame(
            top,
            bg=CARD,
            height=48,
            highlightthickness=1,
            highlightbackground=ACCENT,
        )
        chrome.pack(fill=tk.X, side=tk.TOP)
        chrome.pack_propagate(False)
        inner_chrome = tk.Frame(chrome, bg=CARD)
        inner_chrome.pack(fill=tk.BOTH, expand=True)
        title_lbl = tk.Label(
            inner_chrome,
            text="Managment Viewer",
            bg=CARD,
            fg=ACCENT,
            font=self.head_font if self.head_font else ("TkDefaultFont", 14, "bold"),
            anchor="w",
        )
        title_lbl.pack(side=tk.LEFT, padx=12, pady=8, fill=tk.X, expand=True)
        tk.Button(
            inner_chrome,
            text="Close",
            command=_close_viewer,
            bg=BTN_2,
            fg=FG,
            activebackground=CARD_EDGE,
            activeforeground=FG,
            cursor="hand2",
            padx=12,
            pady=6,
            font=self.body_sm if self.body_sm else ("TkDefaultFont", 10),
        ).pack(side=tk.RIGHT, padx=(4, 10))

        drag_xy = {"xr": 0, "yr": 0, "wx": 0, "wy": 0}

        def _drag_start(e: tk.Event) -> None:
            try:
                drag_xy["xr"] = int(e.x_root)
                drag_xy["yr"] = int(e.y_root)
                drag_xy["wx"] = int(top.winfo_x())
                drag_xy["wy"] = int(top.winfo_y())
            except tk.TclError:
                pass

        def _drag_move(e: tk.Event) -> None:
            try:
                dx = int(e.x_root) - drag_xy["xr"]
                dy = int(e.y_root) - drag_xy["yr"]
                top.geometry(f"+{drag_xy['wx'] + dx}+{drag_xy['wy'] + dy}")
            except tk.TclError:
                pass

        for wdg in (title_lbl, inner_chrome, chrome):
            wdg.bind("<ButtonPress-1>", _drag_start)
            wdg.bind("<B1-Motion>", _drag_move)
        title_lbl.configure(cursor="fleur")

        sep = tk.Frame(top, height=2, bg=ACCENT, highlightthickness=0)
        sep.pack(fill=tk.X, side=tk.TOP)

        frm = tk.Frame(top, bg=CARD, padx=14, pady=12)
        frm.pack(fill=tk.BOTH, expand=True)

        status = tk.Text(
            frm,
            bg=ENTRY_BG,
            fg=FG,
            insertbackground=FG,
            highlightthickness=1,
            highlightbackground=CARD_EDGE,
            relief=tk.FLAT,
            height=18,
            width=90,
        )
        status.pack(fill=tk.BOTH, expand=True)
        status.insert(tk.END, "Process status:\n\n- Loading...\n")
        status.configure(state=tk.DISABLED)

        def _iter_dummy_state_files() -> list[tuple[str, str]]:
            """(instance_id, path) for each dummy worker state file (main + extra instances)."""
            base = "/var/lib/lopsi"
            out: list[tuple[str, str]] = []
            main_p = os.path.join(base, "dummy-process.state")
            if os.path.isfile(main_p):
                out.append(("main", main_p))
            try:
                for name in os.listdir(base):
                    if not (name.startswith("dummy-process.") and name.endswith(".state")):
                        continue
                    inst = name[len("dummy-process.") : -len(".state")]
                    if not inst or inst == "main":
                        continue
                    p = os.path.join(base, name)
                    if os.path.isfile(p):
                        out.append((inst, p))
            except OSError:
                pass
            return out

        def _read_dummy_state_path(path: str) -> dict[str, object]:
            try:
                with open(path, encoding="utf-8") as f:
                    obj = json.load(f)
                if isinstance(obj, dict):
                    return obj
            except (OSError, json.JSONDecodeError):
                pass
            return {}

        def _rows_from_ps() -> tuple[list[str], str | None]:
            """Build process lines; second value is a short error hint if ps failed entirely."""
            out: list[str] = []
            last_err: str | None = None

            def _append_from_comm_cpu_mem(lines: list[str], start: int) -> bool:
                got = False
                for ln in lines[start : start + 12]:
                    cols = ln.split()
                    if len(cols) < 3:
                        continue
                    nm, cpu_s, mem_s = cols[0], cols[1], cols[2]
                    if nm == "lopsi-dummy-worker":
                        continue
                    try:
                        cpu_f = float(cpu_s.replace(",", "."))
                    except ValueError:
                        cpu_f = 0.0
                    if cpu_f > 1.0:
                        tag = "Not paused because running progress"
                    else:
                        tag = "Not paused because open"
                    out.append(f"{nm} (cpu {cpu_s}% mem {mem_s}%)  ->  {tag}")
                    got = True
                return got

            def _append_from_ps_aux(text: str) -> bool:
                got = False
                for ln in text.splitlines()[1:15]:
                    parts = ln.split(None, 10)
                    if len(parts) < 11:
                        continue
                    cpu_s, mem_s, cmd = parts[2], parts[3], parts[10]
                    base = os.path.basename(cmd.split()[0]) if cmd.strip() else "?"
                    if base == "lopsi-dummy-worker":
                        continue
                    try:
                        cpu_f = float(cpu_s.replace(",", "."))
                    except ValueError:
                        cpu_f = 0.0
                    if cpu_f > 1.0:
                        tag = "Not paused because running progress"
                    else:
                        tag = "Not paused because open"
                    out.append(f"{base} (cpu {cpu_s}% mem {mem_s}%)  ->  {tag}")
                    got = True
                return got

            pb = _ps_bin()
            candidates: list[list[str]] = [
                [pb, "-eo", "comm,%cpu,%mem", "--sort=-%cpu"],
                [pb, "-eo", "comm,pcpu,pmem", "--sort=-pcpu"],
                [pb, "-eo", "pid,comm,%cpu,%mem", "--sort=-%cpu"],
                [pb, "aux"],
                [pb, "ax"],
                [pb, "-A"],
                [pb, "-e"],
            ]
            for argv in candidates:
                try:
                    p = subprocess.run(
                        argv,
                        capture_output=True,
                        text=True,
                        timeout=12,
                        env=_ps_env(),
                    )
                except (OSError, subprocess.TimeoutExpired) as ex:
                    last_err = str(ex)[:120]
                    continue
                err = (p.stderr or "").strip()
                if err and not last_err:
                    last_err = err[:160]
                if p.returncode != 0 or not (p.stdout or "").strip():
                    continue
                lines = (p.stdout or "").strip().splitlines()
                if not lines:
                    continue
                text_out = p.stdout or ""
                # Prefer ps aux layout when the first data row has COMMAND column (11+ fields).
                # BusyBox often prints "PID USER ..." so header.startswith("user") is wrong.
                if len(lines) >= 2 and len(lines[1].split(None, 10)) >= 11:
                    if _append_from_ps_aux(text_out):
                        return out, None
                if _append_from_comm_cpu_mem(lines, 1):
                    return out, None
                if _append_from_ps_aux(text_out):
                    return out, None
                # ps ax (common portable): raw lines
                if len(argv) >= 2 and argv[1] == "ax" and len(lines) >= 2:
                    start = 1 if lines[0].lstrip().upper().startswith("PID") else 0
                    for ln in lines[start : start + 22]:
                        t = ln.strip()
                        if not t or "lopsi-dummy-worker" in t:
                            continue
                        out.append(f"{t}  ->  running")
                    if out:
                        return out, None
                # ps -A / ps -e: show first lines as plain text (skip header when present)
                if argv[-1] in ("-A", "-e") and len(lines) >= 1:
                    start = 0
                    if lines[0].lstrip().upper().startswith("PID"):
                        start = 1
                    for ln in lines[start : start + 18]:
                        t = ln.strip()
                        if not t or "lopsi-dummy-worker" in t:
                            continue
                        out.append(f"{t}  ->  running")
                    if out:
                        return out, None

            if not out:
                out.append(
                    "Could not read process list (ps failed or unsupported)."
                    + (f" ({last_err})" if last_err else "")
                )
            return out, last_err

        def _process_rows() -> list[str]:
            rows: list[str] = []
            rows.append(f"(desktop pid {os.getpid()})")
            for inst, spath in _iter_dummy_state_files():
                st = _read_dummy_state_path(spath)
                paused = bool(st.get("paused", False))
                bat = _safe_int(st.get("battery_save_pct", 35), 35)
                perf = _safe_int(st.get("performance_boost_pct", 25), 25)
                label = "lopsi-dummy-worker" if inst == "main" else f"lopsi-dummy-worker ({inst})"
                if paused:
                    rows.append(
                        f"{label}  ->  Paused to save {bat}% battery and {perf}% performance boost"
                    )
                elif st:
                    rows.append(f"{label}  ->  Not paused because running progress")
            ps_rows, _err = _rows_from_ps()
            rows.extend(ps_rows)
            if not rows:
                rows.append(
                    "No process lines collected (unexpected). Is procps installed and /usr/bin/ps present?"
                )
            return rows

        def _apply_rows(lines: list[str]) -> None:
            try:
                if not top.winfo_exists():
                    return
            except tk.TclError:
                return
            try:
                status.configure(state=tk.NORMAL)
                status.delete("1.0", tk.END)
                status.insert(tk.END, "Process status:\n\n")
                for row in lines:
                    status.insert(tk.END, f"- {row}\n")
                status.configure(state=tk.DISABLED)
            except tk.TclError:
                pass

        def _refresh() -> None:
            """Run ps/state on the main Tk thread (avoids stuck “Loading” from thread/queue races)."""
            try:
                if not top.winfo_exists():
                    return
            except tk.TclError:
                return
            try:
                lines = _process_rows()
            except Exception as ex:
                lines = [f"Refresh error: {ex}"]
            _apply_rows(lines)
            try:
                if top.winfo_exists():
                    refresh_job["id"] = self.root.after(2000, _refresh)
            except tk.TclError:
                pass

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        w = min(920, max(640, sw - 140))
        h = min(560, max(360, sh - 180))
        top.geometry(f"{w}x{h}+{max(8, (sw - w)//2)}+{max(8, (sh - h)//3)}")
        top.update_idletasks()
        _refresh()

    def _open_launcher(self) -> None:
        lw = getattr(self, "_launcher_win", None)
        try:
            if lw is not None and lw.winfo_exists():
                lw.lift(self.root)
                lw.focus_force()
                return
        except tk.TclError:
            self._launcher_win = None

        top = tk.Toplevel(self.root)
        self._launcher_win = top
        top.title("Search apps")
        top.configure(bg=CARD)
        try:
            top.transient(self.root)
        except tk.TclError:
            pass
        top.protocol("WM_DELETE_WINDOW", lambda: self._close_launcher())
        top.bind("<Escape>", lambda _e: self._close_launcher())

        frm = tk.Frame(top, bg=CARD, padx=20, pady=16)
        frm.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            frm,
            text="Search apps",
            bg=CARD,
            fg=ACCENT,
            font=self.head_font if self.head_font else ("TkDefaultFont", 14, "bold"),
        ).pack(anchor="w", pady=(0, 8))

        qv = tk.StringVar(value="")
        ent = ttk.Entry(frm, textvariable=qv, width=40, style="Lopsi.TEntry")
        ent.pack(anchor="w", fill=tk.X, pady=(0, 10))

        list_fr = tk.Frame(frm, bg=ENTRY_BG, highlightthickness=1, highlightbackground=CARD_EDGE)
        list_fr.pack(fill=tk.BOTH, expand=True, pady=(0, 12))

        lb = tk.Listbox(
            list_fr,
            bg=ENTRY_BG,
            fg=FG,
            selectbackground="#c45c26",
            selectforeground="#0c1226",
            highlightthickness=0,
            borderwidth=0,
            font=self.body_font if self.body_font else ("TkDefaultFont", 11),
            activestyle="none",
        )
        sb = tk.Scrollbar(list_fr, orient=tk.VERTICAL, command=lb.yview)
        lb.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        lb.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        filtered: list[object] = []

        def refresh() -> None:
            try:
                q = qv.get().lower().strip()
                lb.delete(0, tk.END)
                filtered.clear()
                for name, keys, cmd in self._launcher_app_rows():
                    if not q or q in name.lower() or any(q in part for part in keys.split()):
                        lb.insert(tk.END, name)
                        filtered.append(cmd)
                if lb.size() > 0:
                    lb.selection_set(0)
            except tk.TclError:
                return

        def run_sel(_evt=None) -> None:
            if not filtered:
                return
            sel = lb.curselection()
            i = int(sel[0]) if sel else 0
            if i < 0 or i >= len(filtered):
                return
            cmd = filtered[i]
            self._close_launcher()
            if callable(cmd):
                cmd()

        refresh()
        qv.trace_add("write", lambda *_a: refresh())

        row_btns = tk.Frame(frm, bg=CARD)
        row_btns.pack(fill=tk.X)
        tk.Button(
            row_btns,
            text="Open",
            command=run_sel,
            bg=ACCENT,
            fg="#0c1226",
            padx=14,
            pady=6,
            cursor="hand2",
        ).pack(side=tk.RIGHT, padx=(8, 0))
        tk.Button(
            row_btns,
            text="Cancel",
            command=self._close_launcher,
            bg=BTN_2,
            fg=FG,
            padx=14,
            pady=6,
            cursor="hand2",
        ).pack(side=tk.RIGHT)

        lb.bind("<Double-Button-1>", run_sel)
        lb.bind("<Return>", run_sel)
        ent.bind("<Return>", lambda _e: run_sel())

        top.update_idletasks()
        ww = max(420, top.winfo_reqwidth())
        wh = max(320, top.winfo_reqheight())
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        top.geometry(f"{ww}x{wh}+{max(8, (sw - ww) // 2)}+{max(8, (sh - wh) // 3)}")

        def _pulse_launcher_stack() -> None:
            try:
                if getattr(self, "_launcher_win", None) is not top:
                    return
                if not top.winfo_exists():
                    return
                top.lift(self.root)
                try:
                    top.attributes("-topmost", True)
                except tk.TclError:
                    pass
            except tk.TclError:
                return
            self._launcher_lift_job = self.root.after(100, _pulse_launcher_stack)

        if self._launcher_lift_job is not None:
            try:
                self.root.after_cancel(self._launcher_lift_job)
            except (tk.TclError, ValueError):
                pass
            self._launcher_lift_job = None
        _pulse_launcher_stack()
        try:
            top.lift(self.root)
        except tk.TclError:
            pass
        ent.focus_set()

    def _close_launcher(self) -> None:
        lj = getattr(self, "_launcher_lift_job", None)
        if lj is not None:
            try:
                self.root.after_cancel(lj)
            except (tk.TclError, ValueError):
                pass
            self._launcher_lift_job = None
        lw = getattr(self, "_launcher_win", None)
        self._launcher_win = None
        try:
            if lw is not None and lw.winfo_exists():
                try:
                    lw.grab_release()
                except tk.TclError:
                    pass
                lw.destroy()
        except tk.TclError:
            pass

    def _open_terminal(self) -> None:
        self._close_launcher()
        try:
            xterm = _terminal_xterm_path()
            if xterm:
                # Default: native xterm (lopsi-xwm draws title/resize). Tk embed: LOPSI_TERM_HOSTED=1 or LOPSI_TERM_NATIVE=0.
                if _term_use_native_xterm():
                    self._open_terminal_native(xterm, "xterm")
                    return
                self._open_terminal_in_tk_shell(
                    xterm,
                    _terminal_session_user(),
                    "/usr/local/bin/lopsi-terminal-login",
                    session_shell=True,
                    password="",
                )
                return

            emu, emu_kind = _terminal_pick_emulator()
            if not emu:
                self._say_error("Terminal", "No terminal emulator found (install xterm).")
                return
            self._open_terminal_native(emu, emu_kind)
        except OSError as e:
            self._say_error("Terminal failed", str(e))

    def _open_terminal_native(self, emu: str, emu_kind: str) -> None:
        """Launch a real terminal emulator window (decorated by lopsi-xwm when running)."""
        env = os.environ.copy()
        argv: list[str]
        if emu_kind == "xterm":
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            geom = _terminal_geometry_windowed_cells(sw, sh)
            argv = [
                emu,
                "+cm",
                "-ls",
                "-fa",
                "DejaVu Sans Mono",
                "-fs",
                "12",
                "-geometry",
                geom,
                "-sb",
                "-rightbar",
                "-sl",
                "12000",
                "-bg",
                BG,
                "-fg",
                FG,
                "-T",
                "Terminal",
            ]
        elif emu_kind == "urxvt":
            argv = [emu, "-ls", "-title", "Terminal"]
        else:
            argv = [emu]
        try:
            proc = subprocess.Popen(
                argv,
                cwd=os.path.expanduser("~"),
                env=env,
            )
        except OSError:
            return
        self._native_ext_term = True
        self._native_term_proc = proc

        # Fullscreen Tk sits above separate X clients — lower the shell so xterm/Openbox can show it.
        try:
            try:
                self._restore_fs_after_native = bool(self.root.attributes("-fullscreen"))
            except tk.TclError:
                self._restore_fs_after_native = True
            self._dip_topmost_off()
            self.root.lower()
        except tk.TclError:
            pass

        def _native_exit_wait() -> None:
            try:
                proc.wait()
            except Exception:
                pass
            self.root.after(0, self._on_native_term_exit)

        threading.Thread(target=_native_exit_wait, daemon=True).start()

        def _strip_and_retry_strip() -> None:
            if not _desk_edge_strip_enabled():
                return
            self._ensure_desk_edge_strip()
            try:
                if getattr(self, "_desk_edge_win", None) is not None and self._desk_edge_win.winfo_exists():
                    self._desk_edge_win.lift()
                    self._desk_edge_win.attributes("-topmost", True)
            except tk.TclError:
                pass

        self.root.after(0, _strip_and_retry_strip)
        self.root.after(400, _strip_and_retry_strip)

    def _on_native_term_exit(self) -> None:
        self._native_ext_term = False
        self._native_term_proc = None
        if not self._active_hosted_term:
            self._teardown_desk_edge_strip()
        try:
            self.root.lift()
            if getattr(self, "_restore_fs_after_native", False):
                try:
                    self.root.attributes("-fullscreen", True)
                except tk.TclError:
                    pass
            self._restore_fs_after_native = False
        except tk.TclError:
            pass

    def _open_terminal_in_tk_shell(
        self,
        xterm: str,
        user: str,
        helper: str,
        *,
        session_shell: bool,
        password: str,
    ) -> None:
        """Hosted chrome + embedded xterm only (no embed_fs / floating fallbacks). LOPSI_TERM_EXTERNAL_FIRST=1 prepends plain xterm."""
        self._shell_hide_desktop()
        phases: list[tuple] = []
        if os.environ.get("LOPSI_TERM_EXTERNAL_FIRST", "0").strip() == "1":
            phases.append(("ext_xterm",))
        phases.append(("hosted", None))
        want = _terminal_window_alpha()
        if want < 0.999:
            phases.append(("hosted", want))

        def run(idx: int) -> None:
            if idx >= len(phases):
                self._say_error(
                    "Terminal",
                    "Could not start the Lopsi hosted terminal. Check that xterm is installed and DISPLAY is set.",
                )
                self._lift_main_fullscreen()
                return
            tag = phases[idx][0]
            if tag == "hosted":
                self._terminal_try_tk_hosted_xterm(
                    xterm,
                    user,
                    helper,
                    session_shell=session_shell,
                    password=password,
                    tk_alpha=phases[idx][1],
                    on_abandon=lambda: run(idx + 1),
                )
                return
            if tag == "ext_xterm":
                self._terminal_try_external_xterm(
                    xterm,
                    user,
                    helper,
                    session_shell=session_shell,
                    password=password,
                    on_abandon=lambda: run(idx + 1),
                )
                return

        run(0)

    def _terminal_try_external_xterm(
        self,
        xterm: str,
        user: str,
        helper: str,
        *,
        session_shell: bool,
        password: str,
        on_abandon,
    ) -> None:
        """Launch xterm as its own top-level X window (no embedding). Fixes blank undecorated Tk shells on many drivers."""
        self._term_embed_session = getattr(self, "_term_embed_session", 0) + 1
        sid: int = self._term_embed_session
        title = f"Lopsi shell — {user}"
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        geom = _terminal_geometry_windowed_cells(sw, sh)

        pwpath: str | None = None
        if not session_shell:
            if os.path.isfile(helper) and os.access(helper, os.X_OK):
                try:
                    with tempfile.NamedTemporaryFile(
                        mode="w",
                        encoding="utf-8",
                        prefix="lopsi-term-pw-",
                        suffix=".tmp",
                        dir="/tmp",
                        delete=False,
                    ) as tf:
                        tf.write(password)
                        pwpath = tf.name
                    os.chmod(pwpath, 0o600)
                except OSError as e:
                    self._say_error("Terminal", str(e))
                    on_abandon()
                    return

        argv: list[str] = [
            xterm,
            "+cm",
            "-fa",
            "DejaVu Sans Mono",
            "-fs",
            "12",
            "-geometry",
            geom,
            "-sb",
            "-rightbar",
            "-sl",
            "40000",
            "-xrm",
            "XTerm*scrollTtyOutput: true",
            "-bg",
            BG,
            "-fg",
            FG,
            "-T",
            title,
        ]
        if session_shell:
            argv.append("-ls")
        elif pwpath:
            argv.extend(["-e", helper, user, pwpath])
        else:
            argv.extend(["-e", "/bin/su", "-", user])

        probe = _terminal_embed_probe_s()

        def _unlink_pw() -> None:
            if pwpath:
                try:
                    os.unlink(pwpath)
                except OSError:
                    pass

        try:
            p = subprocess.Popen(
                argv,
                cwd=os.path.expanduser("~"),
                env=os.environ.copy(),
            )
        except OSError:
            _unlink_pw()
            on_abandon()
            return

        def _wait() -> None:
            try:
                p.wait(timeout=probe)
            except subprocess.TimeoutExpired:

                def _long() -> None:
                    try:
                        p.wait()
                    finally:
                        if getattr(self, "_term_embed_session", 0) != sid:
                            return
                        _unlink_pw()
                        self.root.after(0, self._lift_main_fullscreen)

                threading.Thread(target=_long, daemon=True).start()
                return
            else:
                _unlink_pw()
                if getattr(self, "_term_embed_session", 0) != sid:
                    return
                rc = p.returncode
                if rc is not None and rc != 0:
                    self.root.after(0, on_abandon)
                    return
                self.root.after(0, self._lift_main_fullscreen)

        threading.Thread(target=_wait, daemon=True).start()

    def _terminal_try_tk_hosted_xterm(
        self,
        xterm: str,
        user: str,
        helper: str,
        *,
        session_shell: bool,
        password: str,
        tk_alpha: float | None,
        on_abandon,
    ) -> None:
        """Embed xterm under fixed Lopsi chrome (title bar + controls). Session shell uses -ls."""
        self._term_embed_session = getattr(self, "_term_embed_session", 0) + 1
        sid: int = self._term_embed_session

        title = f"Lopsi shell — {user}"
        top = tk.Toplevel(self.root)
        top.title(title)
        top.configure(bg=BG)
        top.minsize(420, 280)
        # overrideredirect(True) often maps as an empty/blank shell on Cage+XWayland; use only with LOPSI_TERM_OR=1.
        if os.environ.get("LOPSI_TERM_OR", "0").strip() == "1":
            try:
                top.overrideredirect(True)
            except tk.TclError:
                pass
        else:
            try:
                top.wm_attributes("-type", "normal")
            except tk.TclError:
                pass

        if tk_alpha is not None:
            try:
                top.attributes("-alpha", tk_alpha)
            except tk.TclError:
                pass

        chrome = tk.Frame(
            top,
            bg=CARD,
            height=52,
            highlightthickness=1,
            highlightbackground=ACCENT,
        )
        chrome.pack(fill=tk.X, side=tk.TOP)
        chrome.pack_propagate(False)
        inner_chrome = tk.Frame(chrome, bg=CARD)
        inner_chrome.pack(fill=tk.BOTH, expand=True)
        title_lbl = tk.Label(
            inner_chrome,
            text=title,
            bg=CARD,
            fg=FG,
            font=self.body_font if self.body_font else ("TkDefaultFont", 11),
            anchor="w",
        )

        sep = tk.Frame(top, height=2, bg=ACCENT, highlightthickness=0)
        sep.pack(fill=tk.X, side=tk.TOP)

        tb_sid = self._next_terminal_backend_session_id()
        tb_reg = "/run/lopsi/terminal-sessions"
        tb_stream = "/run/lopsi/terminal-stream"
        try:
            os.makedirs(tb_reg, mode=0o777, exist_ok=True)
            os.makedirs(tb_stream, mode=0o777, exist_ok=True)
            with open(os.path.join(tb_reg, tb_sid), "w", encoding="utf-8") as tf:
                tf.write(f"pid={os.getpid()}\n")
        except OSError:
            pass

        body = tk.Frame(top, bg=ENTRY_BG)
        embed = tk.Frame(body, bg=ENTRY_BG, highlightthickness=0)

        # Status strip packed first at bottom so the embed above keeps maximum height.
        stream_bar = tk.Frame(top, bg=CARD, highlightthickness=0)
        stream_bar.pack(side=tk.BOTTOM, fill=tk.X)
        stream_txt = tk.Text(
            stream_bar,
            height=2,
            bg=ENTRY_BG,
            fg=FG_MUTED,
            font=self.body_sm if self.body_sm else ("TkDefaultFont", 9),
            highlightthickness=0,
            borderwidth=0,
            wrap=tk.WORD,
        )
        stream_txt.pack(fill=tk.X, padx=2, pady=1)
        try:
            stream_txt.configure(state=tk.NORMAL)
            stream_txt.delete("1.0", tk.END)
            stream_txt.configure(state=tk.DISABLED)
        except tk.TclError:
            pass
        tb_poll: dict[str, int | None] = {"id": None}
        winch_job: dict[str, int | None] = {"id": None}

        body.pack(fill=tk.BOTH, expand=True)
        embed.pack(fill=tk.BOTH, expand=True)

        def _unregister_tb_session() -> None:
            jid = tb_poll["id"]
            if jid is not None:
                try:
                    top.after_cancel(jid)
                except (tk.TclError, ValueError):
                    pass
                tb_poll["id"] = None
            wj = winch_job["id"]
            if wj is not None:
                try:
                    top.after_cancel(wj)
                except (tk.TclError, ValueError):
                    pass
                winch_job["id"] = None
            try:
                os.unlink(os.path.join(tb_reg, tb_sid))
            except OSError:
                pass

        def _poll_tb_stream() -> None:
            tb_poll["id"] = None
            if not top.winfo_exists():
                return
            path = os.path.join(tb_stream, f"{tb_sid}.txt")
            blob = ""
            try:
                if os.path.isfile(path):
                    with open(path, encoding="utf-8", errors="replace") as sf:
                        blob = sf.read()[-2000:]
            except OSError:
                blob = ""
            try:
                eh = max(120, int(embed.winfo_height()))
                fs = max(8, min(11, max(8, eh // 64)))
                if self.body_sm:
                    stream_txt.configure(font=(self.body_sm.cget("family"), fs))
            except (tk.TclError, AttributeError):
                pass
            try:
                stream_txt.configure(state=tk.NORMAL)
                stream_txt.delete("1.0", tk.END)
                if blob.strip():
                    stream_txt.insert(tk.END, blob.rstrip() + "\n")
                stream_txt.configure(state=tk.DISABLED)
            except tk.TclError:
                return
            try:
                tb_poll["id"] = top.after(600, _poll_tb_stream)
            except tk.TclError:
                pass

        try:
            tb_poll["id"] = top.after(300, _poll_tb_stream)
        except tk.TclError:
            pass

        proc_box: dict[str, subprocess.Popen] = {}
        cleanup_lock = threading.Lock()
        cleanup_done = {"v": False}
        probe = _terminal_embed_probe_s()
        pwpath: str | None = None

        def _unlink_pw() -> None:
            if pwpath:
                try:
                    os.unlink(pwpath)
                except OSError:
                    pass

        def _cleanup_after_proc() -> None:
            if getattr(self, "_term_embed_session", 0) != sid:
                return
            with cleanup_lock:
                if cleanup_done["v"]:
                    return
                cleanup_done["v"] = True
            _unregister_tb_session()
            self._on_hosted_terminal_closed()
            _unlink_pw()
            try:
                if top.winfo_exists():
                    top.destroy()
            except tk.TclError:
                pass
            self._lift_main_fullscreen()

        def _fast_abandon() -> None:
            if getattr(self, "_term_embed_session", 0) != sid:
                return
            with cleanup_lock:
                if cleanup_done["v"]:
                    return
                cleanup_done["v"] = True
            _unregister_tb_session()
            self._on_hosted_terminal_closed()
            _unlink_pw()
            try:
                if top.winfo_exists():
                    top.destroy()
            except tk.TclError:
                pass
            on_abandon()

        def _user_close() -> None:
            pr = proc_box.get("p")
            if pr is not None and pr.poll() is None:
                try:
                    pr.terminate()
                except OSError:
                    pass
                else:
                    try:
                        pr.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        try:
                            pr.kill()
                        except OSError:
                            pass
            _cleanup_after_proc()

        def _minimize() -> None:
            self._minimized_term = top
            if self._term_restore_btn is not None and self._desk_leave_btn is not None:
                try:
                    self._term_restore_btn.pack(side=tk.RIGHT, padx=8, before=self._desk_leave_btn)
                except tk.TclError:
                    pass
            try:
                top.withdraw()
            except tk.TclError:
                pass

        win_state: dict[str, object] = {
            "maximized": False,
            "saved_geo": None,
        }

        def _refresh_embed_layout() -> None:
            """Force geometry recalculation so embedded xterm fills available area."""
            try:
                top.update_idletasks()
                body.update_idletasks()
                embed.update_idletasks()
                top.update()
            except tk.TclError:
                pass

        def _on_embed_configure(_evt: object | None = None) -> None:
            _refresh_embed_layout()
            pr = proc_box.get("p")
            if pr is None or pr.poll() is not None:
                return
            old = winch_job["id"]
            if old is not None:
                try:
                    top.after_cancel(old)
                except (tk.TclError, ValueError):
                    pass
                winch_job["id"] = None

            def _fire_winch() -> None:
                winch_job["id"] = None
                pr2 = proc_box.get("p")
                if pr2 is None or pr2.poll() is not None:
                    return
                try:
                    os.kill(pr2.pid, signal.SIGWINCH)
                except OSError:
                    pass

            try:
                winch_job["id"] = top.after(120, _fire_winch)
            except tk.TclError:
                pass

        def _set_rect(x: int, y: int, w: int, h: int) -> None:
            try:
                top.geometry(f"{max(420, w)}x{max(280, h)}+{max(0, x)}+{max(0, y)}")
            except tk.TclError:
                return
            _refresh_embed_layout()

        def _toggle_maximize() -> None:
            try:
                if bool(top.attributes("-fullscreen")):
                    return
            except tk.TclError:
                return
            sw2 = self.root.winfo_screenwidth()
            sh2 = self.root.winfo_screenheight()
            if bool(win_state["maximized"]):
                geo = win_state.get("saved_geo")
                if isinstance(geo, str):
                    try:
                        top.geometry(geo)
                    except tk.TclError:
                        pass
                win_state["maximized"] = False
                _refresh_embed_layout()
                return
            try:
                win_state["saved_geo"] = top.geometry()
            except tk.TclError:
                win_state["saved_geo"] = None
            _set_rect(0, 0, sw2, sh2 - 2)
            win_state["maximized"] = True

        def _toggle_fullscreen() -> None:
            try:
                cur = bool(top.attributes("-fullscreen"))
            except tk.TclError:
                cur = False
            if not cur:
                try:
                    win_state["saved_geo"] = top.geometry()
                except tk.TclError:
                    win_state["saved_geo"] = None
                win_state["maximized"] = False
            try:
                top.attributes("-fullscreen", not cur)
            except tk.TclError:
                pass
            if not cur:
                self._ensure_desk_edge_strip()
            else:
                geo = win_state.get("saved_geo")
                if isinstance(geo, str):
                    try:
                        top.geometry(geo)
                    except tk.TclError:
                        pass
            _refresh_embed_layout()

        btn_kw = {
            "bg": BTN_2,
            "fg": FG,
            "activebackground": CARD_EDGE,
            "activeforeground": FG,
            "cursor": "hand2",
            "padx": 10,
            "pady": 6,
            "font": self.body_sm if self.body_sm else ("TkDefaultFont", 10),
        }
        tk.Button(inner_chrome, text="Close", command=_user_close, **btn_kw).pack(
            side=tk.RIGHT, padx=(4, 10)
        )
        tk.Button(inner_chrome, text="Fullscreen", command=_toggle_fullscreen, **btn_kw).pack(
            side=tk.RIGHT, padx=2
        )
        tk.Button(inner_chrome, text="Maximize", command=_toggle_maximize, **btn_kw).pack(
            side=tk.RIGHT, padx=2
        )
        tk.Button(inner_chrome, text="Minimize", command=_minimize, **btn_kw).pack(
            side=tk.RIGHT, padx=2
        )
        title_lbl.pack(side=tk.LEFT, padx=12, pady=10, fill=tk.X, expand=True)

        drag_xy = {"xr": 0, "yr": 0, "wx": 0, "wy": 0}

        def _drag_start(e: tk.Event) -> None:
            drag_xy["xr"] = int(e.x_root)
            drag_xy["yr"] = int(e.y_root)
            drag_xy["wx"] = int(top.winfo_x())
            drag_xy["wy"] = int(top.winfo_y())

        def _drag_move(e: tk.Event) -> None:
            try:
                if bool(top.attributes("-fullscreen")):
                    return
            except tk.TclError:
                return
            try:
                dx = int(e.x_root) - drag_xy["xr"]
                dy = int(e.y_root) - drag_xy["yr"]
                top.geometry(f"+{drag_xy['wx'] + dx}+{drag_xy['wy'] + dy}")
            except tk.TclError:
                pass

        title_lbl.bind("<ButtonPress-1>", _drag_start)
        title_lbl.bind("<B1-Motion>", _drag_move)
        title_lbl.configure(cursor="fleur")

        top.protocol("WM_DELETE_WINDOW", _user_close)

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        tw = min(920, max(520, sw - 100))
        th = min(620, max(380, sh - 160))
        tx = max(0, (sw - tw) // 2)
        ty = max(0, (sh - th) // 2)
        top.geometry(f"{tw}x{th}+{tx}+{ty}")

        if not session_shell:
            if os.path.isfile(helper) and os.access(helper, os.X_OK):
                try:
                    with tempfile.NamedTemporaryFile(
                        mode="w",
                        encoding="utf-8",
                        prefix="lopsi-term-pw-",
                        suffix=".tmp",
                        dir="/tmp",
                        delete=False,
                    ) as tf:
                        tf.write(password)
                        pwpath = tf.name
                    os.chmod(pwpath, 0o600)
                except OSError as e:
                    self._say_error("Terminal", str(e))
                    try:
                        top.destroy()
                    except tk.TclError:
                        pass
                    on_abandon()
                    return

        self.root.update_idletasks()
        top.update_idletasks()
        try:
            top.update()
        except tk.TclError:
            pass
        try:
            embed.wait_visibility()
        except tk.TclError:
            pass
        try:
            top.lift(self.root)
        except tk.TclError:
            pass
        wid = embed.winfo_id()
        if not wid:
            if pwpath:
                try:
                    os.unlink(pwpath)
                except OSError:
                    pass
            try:
                top.destroy()
            except tk.TclError:
                pass
            on_abandon()
            return

        self._active_hosted_term = top

        def _embed_geometry_arg() -> str:
            """Compute xterm rows/cols from current embed frame size."""
            try:
                ew = max(320, int(embed.winfo_width()))
                eh = max(180, int(embed.winfo_height()))
            except tk.TclError:
                ew, eh = 720, 420
            cols = max(60, min(260, ew // 8))
            rows = max(16, min(120, eh // 16))
            return f"{cols}x{rows}+0+0"

        argv: list[str] = [
            xterm,
            "-into",
            str(wid),
            "+cm",
            "-geometry",
            _embed_geometry_arg(),
            "-sb",
            "-rightbar",
            "-sl",
            "40000",
            "-xrm",
            "XTerm*scrollTtyOutput: true",
            "-bg",
            BG,
            "-fg",
            FG,
            "-T",
            title,
        ]
        ff = os.environ.get("LOPSI_TERM_XTERM_FONT", "").strip()
        if ff:
            argv.extend(["-fa", ff, "-fs", os.environ.get("LOPSI_TERM_XTERM_FONTSIZE", "12").strip() or "12"])
        elif os.environ.get("LOPSI_TERM_FORCE_FONT", "0").strip() == "1":
            argv.extend(["-fa", "DejaVu Sans Mono", "-fs", "12"])
        if session_shell:
            argv.append("-ls")
        elif pwpath:
            argv.extend(["-e", helper, user, pwpath])
        else:
            argv.extend(["-e", "/bin/su", "-", user])

        try:
            delay_ms = int(os.environ.get("LOPSI_TERM_EMBED_DELAY_MS", "200").strip() or "200")
        except ValueError:
            delay_ms = 200
        delay_ms = max(0, min(3000, delay_ms))

        def _spawn_and_watch() -> None:
            try:
                if not top.winfo_exists():
                    return
            except tk.TclError:
                return
            _env = os.environ.copy()
            _env["LOPSI_TERMINAL_SESSION"] = tb_sid
            try:
                proc_box["p"] = subprocess.Popen(
                    argv,
                    cwd=os.path.expanduser("~"),
                    env=_env,
                )
            except OSError:
                _unregister_tb_session()
                _unlink_pw()
                self._on_hosted_terminal_closed()
                try:
                    top.destroy()
                except tk.TclError:
                    pass
                on_abandon()
                return

            try:
                top.lift(self.root)
            except tk.TclError:
                pass

            try:
                top.attributes("-topmost", True)
                top.update_idletasks()

                def _unpeek(t: tk.Toplevel = top) -> None:
                    try:
                        if t.winfo_exists():
                            t.attributes("-topmost", False)
                    except tk.TclError:
                        pass

                top.after(120, _unpeek)
            except tk.TclError:
                pass

            self._ensure_desk_edge_strip()
            for w in (top, chrome, inner_chrome, sep, body, embed, stream_bar):
                w.bind("<Motion>", self._desk_hot_edge_from_event)

            p = proc_box["p"]

            def _wait() -> None:
                try:
                    p.wait(timeout=probe)
                except subprocess.TimeoutExpired:

                    def _long() -> None:
                        try:
                            p.wait()
                        finally:
                            self.root.after(0, _cleanup_after_proc)

                    threading.Thread(target=_long, daemon=True).start()
                else:
                    rc = p.returncode
                    if rc is not None and rc != 0:
                        self.root.after(0, _fast_abandon)
                    else:
                        self.root.after(0, _cleanup_after_proc)

            threading.Thread(target=_wait, daemon=True).start()

        if delay_ms <= 0:
            _spawn_and_watch()
        else:
            top.after(delay_ms, _spawn_and_watch)

        for w in (top, body, embed, stream_bar):
            w.bind("<Configure>", lambda _e: _on_embed_configure())

    def _terminal_try_tk_embed(
        self,
        xterm: str,
        user: str,
        helper: str,
        *,
        session_shell: bool,
        password: str,
        tk_alpha: float | None,
        fullscreen: bool,
        on_abandon,
    ) -> None:
        """One embedded xterm attempt; on_abandon() if setup fails or xterm exits before probe timeout."""
        self._term_embed_session = getattr(self, "_term_embed_session", 0) + 1
        sid: int = self._term_embed_session

        title = f"Lopsi shell — {user}"
        top = tk.Toplevel(self.root)
        top.title(title)
        top.configure(bg=BG)
        # Do not use transient(self.root) — on Cage/XWayland it often yields undecorated, immovable shells.

        if fullscreen:
            try:
                top.attributes("-fullscreen", True)
            except tk.TclError:
                pass
        if tk_alpha is not None:
            try:
                top.attributes("-alpha", tk_alpha)
            except tk.TclError:
                pass

        header = tk.Frame(top, bg=CARD, height=40)
        header.pack(fill=tk.X)
        header.pack_propagate(False)

        tk.Label(
            header,
            text=title,
            bg=CARD,
            fg=FG,
            font=self.body_font if self.body_font else ("TkDefaultFont", 11),
            anchor="w",
        ).pack(side=tk.LEFT, padx=12, pady=6)

        embed = tk.Frame(top, bg=ENTRY_BG, highlightthickness=0)
        embed.pack(fill=tk.BOTH, expand=True)

        pwpath: str | None = None
        if not session_shell:
            if os.path.isfile(helper) and os.access(helper, os.X_OK):
                try:
                    with tempfile.NamedTemporaryFile(
                        mode="w",
                        encoding="utf-8",
                        prefix="lopsi-term-pw-",
                        suffix=".tmp",
                        dir="/tmp",
                        delete=False,
                    ) as tf:
                        tf.write(password)
                        pwpath = tf.name
                    os.chmod(pwpath, 0o600)
                except OSError as e:
                    self._say_error("Terminal", str(e))
                    try:
                        top.destroy()
                    except tk.TclError:
                        pass
                    on_abandon()
                    return

        if not fullscreen:
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            tw = min(920, max(520, sw - 100))
            th = min(620, max(380, sh - 160))
            tx = max(0, (sw - tw) // 2)
            ty = max(0, (sh - th) // 2)
            top.geometry(f"{tw}x{th}+{tx}+{ty}")

        self.root.update_idletasks()
        top.update_idletasks()
        try:
            top.update()
        except tk.TclError:
            pass
        try:
            embed.wait_visibility()
        except tk.TclError:
            pass
        try:
            top.lift(self.root)
        except tk.TclError:
            pass
        wid = embed.winfo_id()
        if not wid:
            if pwpath:
                try:
                    os.unlink(pwpath)
                except OSError:
                    pass
            try:
                top.destroy()
            except tk.TclError:
                pass
            on_abandon()
            return

        argv: list[str] = [
            xterm,
            "-into",
            str(wid),
            "+cm",
            "-fa",
            "DejaVu Sans Mono",
            "-fs",
            "12",
            "-sb",
            "-rightbar",
            "-sl",
            "40000",
            "-xrm",
            "XTerm*scrollTtyOutput: true",
            "-bg",
            BG,
            "-fg",
            FG,
            "-T",
            title,
        ]
        if session_shell:
            argv.append("-ls")
        elif pwpath:
            argv.extend(["-e", helper, user, pwpath])
        else:
            argv.extend(["-e", "/bin/su", "-", user])

        proc_box: dict[str, subprocess.Popen] = {}
        cleanup_lock = threading.Lock()
        cleanup_done = {"v": False}
        probe = _terminal_embed_probe_s()

        def _unlink_pw() -> None:
            if pwpath:
                try:
                    os.unlink(pwpath)
                except OSError:
                    pass

        def _cleanup_after_proc() -> None:
            if getattr(self, "_term_embed_session", 0) != sid:
                return
            with cleanup_lock:
                if cleanup_done["v"]:
                    return
                cleanup_done["v"] = True
            _unlink_pw()
            try:
                if top.winfo_exists():
                    top.destroy()
            except tk.TclError:
                pass
            self._lift_main_fullscreen()

        def _fast_abandon() -> None:
            if getattr(self, "_term_embed_session", 0) != sid:
                return
            with cleanup_lock:
                if cleanup_done["v"]:
                    return
                cleanup_done["v"] = True
            _unlink_pw()
            try:
                if top.winfo_exists():
                    top.destroy()
            except tk.TclError:
                pass
            on_abandon()

        def _user_close() -> None:
            pr = proc_box.get("p")
            if pr is not None and pr.poll() is None:
                try:
                    pr.terminate()
                except OSError:
                    pass
                else:
                    try:
                        pr.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        try:
                            pr.kill()
                        except OSError:
                            pass
            _cleanup_after_proc()

        tk.Button(
            header,
            text="Close",
            command=_user_close,
            bg=BTN_2,
            fg=FG,
            padx=12,
            pady=4,
            cursor="hand2",
            font=self.body_sm if self.body_sm else ("TkDefaultFont", 10),
        ).pack(side=tk.RIGHT, padx=12, pady=4)
        top.protocol("WM_DELETE_WINDOW", _user_close)

        try:
            top.lift(self.root)
        except tk.TclError:
            pass

        try:
            proc_box["p"] = subprocess.Popen(
                argv,
                cwd=os.path.expanduser("~"),
                env=os.environ.copy(),
            )
        except OSError:
            _unlink_pw()
            try:
                top.destroy()
            except tk.TclError:
                pass
            on_abandon()
            return

        try:
            top.lift(self.root)
        except tk.TclError:
            pass

        p = proc_box["p"]

        def _wait() -> None:
            try:
                p.wait(timeout=probe)
            except subprocess.TimeoutExpired:

                def _long() -> None:
                    try:
                        p.wait()
                    finally:
                        self.root.after(0, _cleanup_after_proc)

                threading.Thread(target=_long, daemon=True).start()
            else:
                rc = p.returncode
                if rc is not None and rc != 0:
                    self.root.after(0, _fast_abandon)
                else:
                    self.root.after(0, _cleanup_after_proc)

        threading.Thread(target=_wait, daemon=True).start()

    def _open_terminal_floating(
        self,
        emu: str,
        emu_kind: str,
        user: str,
        helper: str,
        *,
        session_shell: bool,
        password: str = "",
        blur_native: bool = False,
        minimal: bool = False,
        on_abandon=None,  # type: ignore[no-untyped-def]
    ) -> None:
        """Detached terminal when xterm is unavailable (no Tk embed)."""
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        geom = _terminal_geometry_fullscreen_cells(sw, sh)
        title = f"Lopsi shell — {user}"

        self._shell_hide_desktop()

        if emu_kind == "urxvt":
            if blur_native:
                argv = [
                    emu,
                    "-depth",
                    "32",
                    "-bg",
                    _urxvt_blur_bg_arg(),
                    "-fg",
                    FG,
                    "-font",
                    "xft:DejaVu Sans Mono:size=12",
                    "-geometry",
                    geom,
                    "-sb",
                    "-sr",
                    "-sl",
                    "40000",
                    "-b",
                    "0",
                    "-xrm",
                    "URxvt.scrollWithOutput: true",
                    "-title",
                    title,
                ]
            else:
                argv = [
                    emu,
                    "-fg",
                    FG,
                    "-font",
                    "xft:DejaVu Sans Mono:size=12",
                    "-geometry",
                    geom,
                    "-sb",
                    "-sr",
                    "-sl",
                    "40000",
                    "-b",
                    "0",
                    "-xrm",
                    "URxvt.scrollWithOutput: true",
                    "-title",
                    title,
                ]
        else:
            if minimal:
                argv = [
                    emu,
                    "-bg",
                    BG,
                    "-fg",
                    FG,
                    "-sb",
                    "-sl",
                    "8192",
                    "-geometry",
                    geom,
                    "-T",
                    title,
                ]
            else:
                argv = [
                    emu,
                    "+cm",
                    "-fa",
                    "DejaVu Sans Mono",
                    "-fs",
                    "12",
                    "-geometry",
                    geom,
                    "-sb",
                    "-rightbar",
                    "-sl",
                    "40000",
                    "-fullscreen",
                    "-xrm",
                    "XTerm*scrollTtyOutput: true",
                    "-bg",
                    BG,
                    "-fg",
                    FG,
                    "-T",
                    title,
                ]

        pwpath: str | None = None
        if session_shell:
            argv.append("-ls")
        else:
            if os.path.isfile(helper) and os.access(helper, os.X_OK):
                try:
                    with tempfile.NamedTemporaryFile(
                        mode="w",
                        encoding="utf-8",
                        prefix="lopsi-term-pw-",
                        suffix=".tmp",
                        dir="/tmp",
                        delete=False,
                    ) as tf:
                        tf.write(password)
                        pwpath = tf.name
                    os.chmod(pwpath, 0o600)
                except OSError as e:
                    self._restore_after_terminal(None)
                    self._say_error("Terminal", str(e))
                    return
                argv.extend(["-e", helper, user, pwpath])
            else:
                argv.extend(["-e", "/bin/su", "-", user])

        try:
            p = subprocess.Popen(
                argv,
                cwd=os.path.expanduser("~"),
                env=os.environ.copy(),
            )
        except OSError as e:
            if pwpath:
                try:
                    os.unlink(pwpath)
                except OSError:
                    pass
            if on_abandon is not None:
                on_abandon()
            else:
                self._restore_after_terminal(None)
                self._say_error("Terminal failed", str(e))
            return

        def _wait() -> None:
            if on_abandon is not None:
                probe = _terminal_embed_probe_s()
                try:
                    p.wait(timeout=probe)
                except subprocess.TimeoutExpired:

                    def _long() -> None:
                        try:
                            p.wait()
                        finally:
                            self.root.after(0, lambda: self._restore_after_terminal(p))

                    threading.Thread(target=_long, daemon=True).start()
                    return
                else:
                    rc = p.returncode
                    if rc is not None and rc != 0:
                        if pwpath:
                            try:
                                os.unlink(pwpath)
                            except OSError:
                                pass
                        self.root.after(0, on_abandon)
                        return
                    self.root.after(0, lambda: self._restore_after_terminal(p))
                    return
            try:
                p.wait()
            finally:
                self.root.after(0, lambda: self._restore_after_terminal(p))

        threading.Thread(target=_wait, daemon=True).start()

    def _shell_hide_desktop(self) -> None:
        """Hide the fullscreen desk so terminals are usable. LOPSI_DESK_HIDE=none skips (fixes blank UI on some stacks). alpha|withdraw|none. LOPSI_TERM_OR=1 enables borderless+drag."""
        raw = os.environ.get("LOPSI_DESK_HIDE", "alpha").strip().lower()
        if raw == "none":
            self._desk_shell_obscured = False
            self._desk_hide_mode = "none"
            return
        self._desk_shell_obscured = True
        if raw == "withdraw":
            try:
                self.root.withdraw()
                self._desk_hide_mode = "withdraw"
            except tk.TclError:
                self._desk_hide_mode = "none"
            return
        try:
            self.root.attributes("-alpha", 0.0)
            self._desk_hide_mode = "alpha"
            return
        except tk.TclError:
            pass
        try:
            self.root.withdraw()
            self._desk_hide_mode = "withdraw"
        except tk.TclError:
            self._desk_hide_mode = "none"

    def _desk_show_fullscreen(self) -> None:
        self._desk_shell_obscured = False
        self._cancel_desk_peek_job()
        self._teardown_desk_edge_strip()
        try:
            if self.root.winfo_exists():
                if getattr(self, "_desk_hide_mode", None) == "alpha":
                    try:
                        self.root.attributes("-alpha", 1.0)
                    except tk.TclError:
                        pass
                self.root.deiconify()
                self.root.lift()
                self.root.focus_force()
                self.root.attributes("-fullscreen", True)
        except tk.TclError:
            pass

    def _lift_main_fullscreen(self) -> None:
        self._desk_show_fullscreen()

    def _restore_after_terminal(self, _p: object) -> None:
        self._desk_show_fullscreen()


def main() -> None:
    os.environ.setdefault("DISPLAY", ":0")
    os.environ.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    try:
        app = LopsiDesktop()
        app.root.mainloop()
    except Exception:
        try:
            os.makedirs(os.path.dirname(LOG_CRASH) or ".", mode=0o777, exist_ok=True)
            with open(LOG_CRASH, "a", encoding="utf-8") as f:
                f.write(traceback.format_exc())
        except OSError:
            pass
        raise


if __name__ == "__main__":
    main()
