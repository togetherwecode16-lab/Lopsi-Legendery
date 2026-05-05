#!/bin/sh
# Monitors logs, saves periodic snapshots under /ram_restore/snapshots/<ts>/ (not full RAM — requires kdump).
# Flags probable culprits from journal OOM / segfault / kernel BUG lines into /ram_restore/alerts/
set -eu
RR=/ram_restore
SNAP="$RR/snapshots"
ALERT="$RR/alerts"
LOG=/debug/logs/lopsi-crash-manager.log
mkdir -p "$SNAP" "$ALERT" /debug/logs 2>/dev/null || true

log() { printf '%s %s\n' "$(date -Iseconds)" "$*" >>"$LOG" 2>/dev/null || true; }

snapshot_once() {
	ts="$(date +%Y%m%d-%H%M%S)"
	d="$SNAP/$ts"
	mkdir -p "$d" 2>/dev/null || return 0
	{
		uptime 2>/dev/null || true
		date -Iseconds
	} >"$d/uptime.txt" 2>/dev/null || true
	cp /proc/meminfo "$d/meminfo.txt" 2>/dev/null || true
	ps auxww >"$d/ps_aux.txt" 2>/dev/null || true
	journalctl -b -p err --no-pager -n 120 >"$d/journal_err.txt" 2>/dev/null || true
	journalctl -k --no-pager -n 80 >"$d/journal_kernel.txt" 2>/dev/null || true
	dmesg -T 2>/dev/null | tail -n 120 >"$d/dmesg_tail.txt" || true
	systemctl --failed --no-pager >"$d/systemctl_failed.txt" 2>/dev/null || true
	log "snapshot $d"
}

scan_alerts() {
	out="$ALERT/latest.txt"
	{
		echo "--- $(date -Iseconds) ---"
		journalctl -b --no-pager -n 400 2>/dev/null | grep -iE 'oom|out of memory|segfault|kernel bug|oops|panic|watchdog' || true
	} >"$out.tmp" 2>/dev/null && mv "$out.tmp" "$out" 2>/dev/null || true
}

log "lopsi-crash-manager active (snapshots every 90s)"
snapshot_once
scan_alerts

while sleep 90; do
	snapshot_once
	scan_alerts
done
