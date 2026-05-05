# Unix Submission Checklist (Lopsi)

Use this as the baseline definition of submission-safe.

## Required invariants
- `make image` succeeds from project root.
- `lopsi-debian/mkrootfs.sh` builds rootfs for configured suite/arch.
- `lopsi-debian/mkimage.sh` emits bootable raw image (`out/lopsi-debian.img`).
- Rootfs contains expected session/desktop startup path.
- Terminal app is usable (launches shell, accepts input, exits cleanly).
- Core networking and filesystem tools remain present.

## Change classification
- Patch/minor (no resubmission): bug fixes, UI polish, fallback tuning, non-breaking package additions.
- Major (may require resubmission): boot flow changes, login/session architecture changes, rootfs layout shifts, package removals that affect hardware/bootability, default policy changes.

## Rule for contributors and agents
- Assume no resubmission-impacting changes by default.
- If a major change is requested, call it out explicitly before implementation.
- Keep backward compatibility for existing build commands and output paths.

## Verification before handoff
- Run syntax check for edited Python files.
- Re-run `make image` when build scripts/packages changed.
- Report any required environment toggles and why they are needed.
