#!/usr/bin/env bash
# mmdebstrap --customize-hook: first argument is the target root
set -Eeuo pipefail
TR="${1:-}"
if [[ -z "$TR" || ! -d "$TR" ]]; then
	echo "customize-chroot: bad target" >&2
	exit 1
fi
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
OVER="${REPO_ROOT}/lopsi-ui/overlay"

if [[ -d "$OVER" ]]; then
	# Custom UI, session, Tk desktop, branding
	cp -a "$OVER/." "$TR/"
fi

# cp -a keeps the *build host* UID/GID. On the image, UID 1000 is often "lopsi".
# sudo refuses to load rules if /etc/sudoers.d is not root-owned → NOPASSWD ignored, OOBE breaks.
if [[ -d "$TR/etc/sudoers.d" ]]; then
	chown -R root:root "$TR/etc/sudoers.d"
	chmod 0755 "$TR/etc/sudoers.d"
fi

# usermod -L / --lock: block password locks; keep real binary for everything else.
mkdir -p "$TR/usr/lib/lopsi"
if [[ -f "$TR/usr/lib/lopsi/usermod.bin" ]]; then
	:
elif [[ -f "$TR/usr/sbin/usermod" ]]; then
	mv "$TR/usr/sbin/usermod" "$TR/usr/lib/lopsi/usermod.bin"
fi
if [[ -f "$TR/usr/lib/lopsi/usermod-guard" ]]; then
	chmod 755 "$TR/usr/lib/lopsi/usermod-guard"
	install -m 755 "$TR/usr/lib/lopsi/usermod-guard" "$TR/usr/sbin/usermod"
fi

HOSTNAME="lopsi"
echo "$HOSTNAME" > "$TR/etc/hostname"
chown root:root "$TR/etc/hostname" 2>/dev/null || true

# Prefer /etc/hosts over systemd-resolved stubs for the local hostname (fixes sudo name lookup).
if [[ -f "$TR/etc/nsswitch.conf" ]] && grep -q '^hosts:' "$TR/etc/nsswitch.conf"; then
	sed -i 's/^hosts:.*/hosts:          files dns/' "$TR/etc/nsswitch.conf" 2>/dev/null || true
fi
if [[ -f "$TR/etc/hosts" ]] && ! grep -qE '^127\.0\.1\.1[[:space:]]' "$TR/etc/hosts" 2>/dev/null; then
	printf '%s\t%s\n' "127.0.1.1" "$HOSTNAME" >>"$TR/etc/hosts"
fi

# Writable by any user at X start (avoids Xsession abort if /debug tree is not group-lopsi yet)
for _d in "$TR/debug/logs/session" "$TR/debug/logs/bootlogs" "$TR/debug/logs/xdg" "$TR/debug/logs/managment-logs"; do
	mkdir -p "$_d" 2>/dev/null || true
	chmod 01777 "$_d" 2>/dev/null || true
done

# Minimal locale (no heavy locales pack beyond what base pulled)
if [[ ! -d "$TR/etc/motd.d" ]]; then
	mkdir -p "$TR/etc/motd.d"
fi
cat > "$TR/etc/motd" <<'EOF'
  __
 |  |  Lopsi Legendery (Debian)
 |__|  QEMU: LightDM greeter (default) or startx on tty1; optional Wayland+cage (LOPSI_SESSION=wayland). Logs: /debug/logs/
EOF

ROOT_PASS="${LOPSI_ROOT_PASSWORD:-lopsi}"
if [[ -n "$ROOT_PASS" ]]; then
	LC_ALL=C chroot "$TR" chpasswd <<EOF
root:$ROOT_PASS
EOF
fi

# Unprivileged user for graphical login (getty autologin)
if ! chroot "$TR" getent passwd lopsi >/dev/null 2>&1; then
	chroot "$TR" adduser --disabled-password --gecos "Lopsi" lopsi 2>/dev/null || true
fi
if chroot "$TR" getent passwd lopsi >/dev/null 2>&1; then
	LC_ALL=C chroot "$TR" chpasswd <<EOF
lopsi:$ROOT_PASS
EOF
	chroot "$TR" usermod -aG sudo,audio,video,render,netdev,seat,input lopsi 2>/dev/null || \
	chroot "$TR" usermod -aG sudo,netdev,seat lopsi 2>/dev/null || true
	# wlroots/cage + seatd: seat + input groups help libseat DRM on console autologin.
	if [[ -f "$TR/etc/skel/.xsession" && -d "$TR/home/lopsi" ]]; then
		cp -a "$TR/etc/skel/.xsession" "$TR/home/lopsi/.xsession"
		chroot "$TR" chown lopsi:lopsi /home/lopsi/.xsession
		chmod 755 "$TR/home/lopsi/.xsession"
	fi
fi

# Openbox: seed ~/.config/openbox/rc.xml — undecorate WM_CLASS LopsiShell (fullscreen Tk desktop).
if [[ -f "$TR/etc/xdg/openbox/rc.xml" ]]; then
	mkdir -p "$TR/etc/skel/.config/openbox"
	cp -a "$TR/etc/xdg/openbox/rc.xml" "$TR/etc/skel/.config/openbox/rc.xml"
	python3 - "$TR/etc/skel/.config/openbox/rc.xml" <<'PY'
import pathlib
import re
import sys

path = pathlib.Path(sys.argv[1])
text = path.read_text(encoding="utf-8")
if "LopsiShell" in text:
    sys.exit(0)
snip = (
    '    <application class="LopsiShell">\n'
    '      <decor>no</decor>\n'
    '    </application>\n'
)
if "<applications />" in text:
    text = text.replace("<applications />", f"<applications>\n{snip}  </applications>", 1)
elif re.search(r"<applications>\s*</applications>", text):
    text = re.sub(
        r"<applications>\s*</applications>",
        "<applications>\n" + snip + "  </applications>",
        text,
        count=1,
    )
elif "</applications>" in text:
    text = text.replace("</applications>", snip + "</applications>", 1)
else:
    text = text.replace(
        "</openbox_config>",
        "  <applications>\n" + snip + "  </applications>\n</openbox_config>",
        1,
    )
path.write_text(text, encoding="utf-8")
PY
	python3 - "$TR/etc/skel/.config/openbox/rc.xml" <<'PY'
import pathlib
import re
import sys

path = pathlib.Path(sys.argv[1])
text = path.read_text(encoding="utf-8")
if "<raiseOnFocus>" in text:
    sys.exit(0)
if re.search(r"</\s*focus\s*>", text):
    text = re.sub(
        r"(\s*)</\s*focus\s*>",
        r"\1    <raiseOnFocus>yes</raiseOnFocus>\n\1    <focusNew>yes</focusNew>\n\1</focus>",
        text,
        count=1,
    )
else:
    text = text.replace(
        "</openbox_config>",
        "  <focus>\n    <raiseOnFocus>yes</raiseOnFocus>\n    <focusNew>yes</focusNew>\n  </focus>\n</openbox_config>",
        1,
    )
path.write_text(text, encoding="utf-8")
PY
	chmod 644 "$TR/etc/skel/.config/openbox/rc.xml" 2>/dev/null || true
	if chroot "$TR" getent passwd lopsi >/dev/null 2>&1 && [[ -d "$TR/home/lopsi" ]]; then
		mkdir -p "$TR/home/lopsi/.config/openbox"
		cp -a "$TR/etc/skel/.config/openbox/rc.xml" "$TR/home/lopsi/.config/openbox/rc.xml"
		chroot "$TR" chown -R lopsi:lopsi /home/lopsi/.config 2>/dev/null || true
	fi
fi

# Boot target + tty1: LightDM greeter (graphical username/password) by default, or console+startx.
# LOPSI_GRAPHICAL_LOGIN=0  → multi-user + optional tty1 autologin (factory-style).
# LOPSI_TTY1_NO_AUTOLOGIN=1  → no autologin on tty1 when not using LightDM.
LOPSI_GRAPHICAL_LOGIN="${LOPSI_GRAPHICAL_LOGIN:-1}"
LIGHTDM_SVC=""
if [[ -f "$TR/lib/systemd/system/lightdm.service" ]]; then
	LIGHTDM_SVC="/lib/systemd/system/lightdm.service"
elif [[ -f "$TR/usr/lib/systemd/system/lightdm.service" ]]; then
	LIGHTDM_SVC="/usr/lib/systemd/system/lightdm.service"
fi
USE_LIGHTDM=0
if [[ "$LOPSI_GRAPHICAL_LOGIN" == "1" && -n "$LIGHTDM_SVC" ]]; then
	USE_LIGHTDM=1
fi

if [[ "$USE_LIGHTDM" -eq 1 ]]; then
	rm -f "$TR/etc/systemd/system/getty@tty1.service.d/autologin.conf" 2>/dev/null || true
	if [[ -d "$TR/etc/systemd/system/getty@tty1.service.d" ]]; then
		rmdir "$TR/etc/systemd/system/getty@tty1.service.d" 2>/dev/null || true
	fi
else
	# tty1: autologin as lopsi by default (no LightDM) so OOBE can run on the text console.
	if [[ "${LOPSI_TTY1_NO_AUTOLOGIN:-0}" != "1" ]]; then
		mkdir -p "$TR/etc/systemd/system/getty@tty1.service.d"
		cat > "$TR/etc/systemd/system/getty@tty1.service.d/autologin.conf" <<'EOF'
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin lopsi --noclear %I $TERM
EOF
		chown -R root:root "$TR/etc/systemd/system/getty@tty1.service.d" 2>/dev/null || true
	fi
fi

# DHCP on eth0 (use net.ifnames=0 on the kernel command line for predictable "eth0")
if [[ -d "$TR/etc/systemd/system" ]]; then
	cat > "$TR/etc/systemd/system/lopsi-network-eth0.service" <<'EOF'
[Unit]
Description=Lopsi DHCP on eth0
After=local-fs.target

[Service]
Type=oneshot
ExecStart=/sbin/dhclient -4 -v -pf /run/dhclient-eth0.pid -lf /var/lib/dhcp/dhclient-eth0.leases eth0
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF
	mkdir -p "$TR/etc/systemd/system/multi-user.target.wants"
	ln -sf /etc/systemd/system/lopsi-network-eth0.service \
		"$TR/etc/systemd/system/multi-user.target.wants/lopsi-network-eth0.service"
fi

# haveged: symlink into multi-user (systemctl in a bare chroot is unreliable)
if [[ -f "$TR/lib/systemd/system/haveged.service" ]]; then
	mkdir -p "$TR/etc/systemd/system/multi-user.target.wants"
	ln -sf /lib/systemd/system/haveged.service \
		"$TR/etc/systemd/system/multi-user.target.wants/haveged.service"
fi

# seatd: wlroots/cage need a DRM seat when logind denies session activation (agetty autologin on tty)
if [[ -f "$TR/lib/systemd/system/seatd.socket" ]]; then
	mkdir -p "$TR/etc/systemd/system/sockets.target.wants"
	ln -sf /lib/systemd/system/seatd.socket \
		"$TR/etc/systemd/system/sockets.target.wants/seatd.socket"
fi
if [[ -f "$TR/lib/systemd/system/seatd.service" ]]; then
	mkdir -p "$TR/etc/systemd/system/multi-user.target.wants"
	ln -sf /lib/systemd/system/seatd.service \
		"$TR/etc/systemd/system/multi-user.target.wants/seatd.service"
elif [[ -f "$TR/usr/lib/systemd/system/seatd.service" ]]; then
	mkdir -p "$TR/etc/systemd/system/multi-user.target.wants"
	ln -sf /usr/lib/systemd/system/seatd.service \
		"$TR/etc/systemd/system/multi-user.target.wants/seatd.service"
fi

# Default target: graphical (LightDM) or multi-user (startx / serial-only)
if [[ "$USE_LIGHTDM" -eq 1 ]]; then
	if [[ -f "$TR/lib/systemd/system/graphical.target" ]]; then
		ln -sfn /lib/systemd/system/graphical.target "$TR/etc/systemd/system/default.target"
	fi
	mkdir -p "$TR/etc/systemd/system/graphical.target.wants"
	# lightdm.service path inside the image (for symlink target)
	if [[ -f "$TR/lib/systemd/system/lightdm.service" ]]; then
		ln -sfn /lib/systemd/system/lightdm.service \
			"$TR/etc/systemd/system/graphical.target.wants/lightdm.service"
	elif [[ -f "$TR/usr/lib/systemd/system/lightdm.service" ]]; then
		ln -sfn /usr/lib/systemd/system/lightdm.service \
			"$TR/etc/systemd/system/graphical.target.wants/lightdm.service"
	fi
else
	if [[ -f "$TR/lib/systemd/system/multi-user.target" ]]; then
		ln -sfn /lib/systemd/system/multi-user.target "$TR/etc/systemd/system/default.target"
	fi
fi

# Boot log helpers + staged oneshot units
if [[ -f "$TR/usr/local/bin/lopsi-boot-logger" ]]; then
	chmod 755 "$TR/usr/local/bin/lopsi-boot-logger" "$TR/usr/local/bin/lopsi-sd-service-log" 2>/dev/null || true
fi
if [[ -f "$TR/usr/local/bin/lopsi-first-setup" ]]; then
	chmod 755 "$TR/usr/local/bin/lopsi-first-setup"
fi
if [[ -f "$TR/usr/local/bin/lopsi-first-setup-gui" ]]; then
	chmod 755 "$TR/usr/local/bin/lopsi-first-setup-gui"
fi
if [[ -f "$TR/usr/local/bin/lopsi-first-setup-x" ]]; then
	chmod 755 "$TR/usr/local/bin/lopsi-first-setup-x"
fi
if [[ -f "$TR/usr/share/lopsi-desktop/lopsi_desktop.py" ]]; then
	chmod 644 "$TR/usr/share/lopsi-desktop/lopsi_desktop.py"
fi
if [[ -f "$TR/usr/local/bin/lopsi-session" ]]; then
	chmod 755 "$TR/usr/local/bin/lopsi-session"
fi
if [[ -f "$TR/usr/local/bin/lopsi-xwm" ]]; then
	chmod 755 "$TR/usr/local/bin/lopsi-xwm"
fi
if [[ -f "$TR/usr/local/bin/lopsi" ]]; then
	chmod 755 "$TR/usr/local/bin/lopsi"
fi
if [[ -f "$TR/usr/local/bin/lopsi-dummy-process" ]]; then
	chmod 755 "$TR/usr/local/bin/lopsi-dummy-process"
fi
if [[ -f "$TR/usr/local/bin/lopsi-dummy-worker" ]]; then
	chmod 755 "$TR/usr/local/bin/lopsi-dummy-worker"
fi
if [[ -f "$TR/usr/local/bin/lopsi-process-manager" ]]; then
	chmod 755 "$TR/usr/local/bin/lopsi-process-manager"
fi
if [[ -f "$TR/usr/lib/lopsi/lopsi-terminal-backend.py" ]]; then
	chmod 755 "$TR/usr/lib/lopsi/lopsi-terminal-backend.py"
fi
for _stub in lopsi-icons-menus-stub.sh lopsi-crash-manager.sh; do
	if [[ -f "$TR/usr/lib/lopsi/${_stub}" ]]; then
		chmod 755 "$TR/usr/lib/lopsi/${_stub}"
	fi
done
if [[ -f "$TR/usr/lib/lopsi/lopsi-crash-install-motd.sh" ]]; then
	chmod 755 "$TR/usr/lib/lopsi/lopsi-crash-install-motd.sh"
fi
if [[ -f "$TR/usr/local/bin/lopsi-crash-restore" ]]; then
	chmod 755 "$TR/usr/local/bin/lopsi-crash-restore"
fi
if [[ -f "$TR/usr/local/bin/lopsi-crash-fake" ]]; then
	chmod 755 "$TR/usr/local/bin/lopsi-crash-fake"
fi
if [[ -f "$TR/usr/local/bin/lopsi-log-prune" ]]; then
	chmod 755 "$TR/usr/local/bin/lopsi-log-prune"
fi
if [[ -f "$TR/usr/local/bin/lopsi-terminal-login" ]]; then
	chmod 755 "$TR/usr/local/bin/lopsi-terminal-login"
fi
if [[ -f "$TR/usr/local/bin/lopsi-wayland-session" ]]; then
	chmod 755 "$TR/usr/local/bin/lopsi-wayland-session"
fi
if [[ -f "$TR/etc/skel/.xsession" ]]; then
	chmod 755 "$TR/etc/skel/.xsession"
fi
if [[ -f "$TR/etc/lightdm/lightdm.conf.d/99-lopsi.conf" ]]; then
	chown root:root "$TR/etc/lightdm/lightdm.conf.d/99-lopsi.conf" 2>/dev/null || true
	chmod 0644 "$TR/etc/lightdm/lightdm.conf.d/99-lopsi.conf"
fi
if [[ -f "$TR/usr/share/xsessions/lopsi.desktop" ]]; then
	chown root:root "$TR/usr/share/xsessions/lopsi.desktop" 2>/dev/null || true
	chmod 0644 "$TR/usr/share/xsessions/lopsi.desktop"
fi
if [[ -f "$TR/usr/local/sbin/lopsi-apply-oobe" ]]; then
	chmod 755 "$TR/usr/local/sbin/lopsi-apply-oobe"
fi
if [[ -f "$TR/etc/sudoers.d/98-lopsi-defaults" ]]; then
	chmod 440 "$TR/etc/sudoers.d/98-lopsi-defaults"
	_ok=false
	if [[ -x "$TR/usr/sbin/visudo" ]] && command -v chroot >/dev/null 2>&1; then
		chroot "$TR" visudo -cf /etc/sudoers.d/98-lopsi-defaults 2>/dev/null && _ok=true || true
	fi
	if ! $_ok && command -v visudo >/dev/null 2>&1; then
		visudo -cf "$TR/etc/sudoers.d/98-lopsi-defaults" 2>/dev/null && _ok=true || true
	fi
	if ! $_ok; then
		echo "customize-chroot: visudo check skipped or failed for sudoers.d/98-lopsi-defaults (verify in image)" >&2
	fi
fi
if [[ -f "$TR/etc/sudoers.d/99-lopsi-oobe" ]]; then
	chmod 440 "$TR/etc/sudoers.d/99-lopsi-oobe"
	if command -v visudo >/dev/null 2>&1; then
		visudo -cf "$TR/etc/sudoers.d/99-lopsi-oobe" 2>/dev/null || echo "customize-chroot: visudo check failed for sudoers.d/99-lopsi-oobe (fix before image)" >&2
	fi
fi
find "$TR/etc/sudoers.d" -maxdepth 1 -type f ! -name '*~' -exec chmod 0440 {} \; 2>/dev/null || true

if [[ -f "$TR/etc/X11/Xsession.d/60lopsi-oobe" ]]; then
	chmod 755 "$TR/etc/X11/Xsession.d/60lopsi-oobe"
fi

mkdir -p "$TR/var/lib/lopsi"
if chroot "$TR" getent group lopsi >/dev/null 2>&1; then
	chmod 0775 "$TR/var/lib/lopsi"
	chroot "$TR" chown root:lopsi /var/lib/lopsi 2>/dev/null || true
else
	chmod 0777 "$TR/var/lib/lopsi" 2>/dev/null || true
fi
if [[ -d "$TR/etc/systemd/system" ]]; then
	mkdir -p "$TR/etc/systemd/system/local-fs.target.wants" \
		"$TR/etc/systemd/system/multi-user.target.wants" \
		"$TR/etc/systemd/system/timers.target.wants"
	if [[ -f "$TR/etc/systemd/system/lopsi-bootlog-stage-1-kernel.service" ]]; then
		ln -sf /etc/systemd/system/lopsi-bootlog-stage-1-kernel.service \
			"$TR/etc/systemd/system/local-fs.target.wants/lopsi-bootlog-stage-1-kernel.service"
	fi
	for u in lopsi-bootlog-stage-2-lopsi lopsi-bootlog-stage-3-systemd lopsi-bootlog-stage-4-terminal; do
		if [[ -f "$TR/etc/systemd/system/${u}.service" ]]; then
			ln -sf "/etc/systemd/system/${u}.service" \
				"$TR/etc/systemd/system/multi-user.target.wants/${u}.service"
		fi
	done
	if [[ -f "$TR/etc/systemd/system/lopsi-process-manager.service" ]]; then
		ln -sf /etc/systemd/system/lopsi-process-manager.service \
			"$TR/etc/systemd/system/multi-user.target.wants/lopsi-process-manager.service"
	fi
	if [[ -f "$TR/etc/systemd/system/lopsi-terminal-backend.service" ]]; then
		ln -sf /etc/systemd/system/lopsi-terminal-backend.service \
			"$TR/etc/systemd/system/multi-user.target.wants/lopsi-terminal-backend.service"
	fi
	if [[ -f "$TR/etc/systemd/system/lopsi-icons-and-menus.service" ]]; then
		ln -sf /etc/systemd/system/lopsi-icons-and-menus.service \
			"$TR/etc/systemd/system/multi-user.target.wants/lopsi-icons-and-menus.service"
	fi
	if [[ -f "$TR/etc/systemd/system/lopsi-crash-manager.service" ]]; then
		ln -sf /etc/systemd/system/lopsi-crash-manager.service \
			"$TR/etc/systemd/system/multi-user.target.wants/lopsi-crash-manager.service"
	fi
	if [[ -f "$TR/etc/systemd/system/lopsi-crash-install-motd.service" ]]; then
		ln -sf /etc/systemd/system/lopsi-crash-install-motd.service \
			"$TR/etc/systemd/system/multi-user.target.wants/lopsi-crash-install-motd.service"
	fi
	if [[ -f "$TR/etc/systemd/system/lopsi-log-prune.timer" ]]; then
		ln -sf /etc/systemd/system/lopsi-log-prune.timer \
			"$TR/etc/systemd/system/timers.target.wants/lopsi-log-prune.timer"
	fi
fi

echo "customize-chroot: done" >&2
