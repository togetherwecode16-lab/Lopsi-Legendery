#!/usr/bin/env python3
"""Streams status lines per terminal session for Lopsi hosted terminals (see lopsi-terminal-backend.service)."""
from __future__ import annotations

import os
import time

RUN = "/run/lopsi"
REG = os.path.join(RUN, "terminal-sessions")
OUT = os.path.join(RUN, "terminal-stream")


def main() -> None:
    os.makedirs(REG, mode=0o777, exist_ok=True)
    os.makedirs(OUT, mode=0o777, exist_ok=True)
    while True:
        try:
            names = [
                n
                for n in os.listdir(REG)
                if not n.startswith(".") and os.path.isfile(os.path.join(REG, n))
            ]
        except OSError:
            time.sleep(1.5)
            continue
        now = time.time()
        for sid in names:
            path = os.path.join(OUT, f"{sid}.txt")
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(f"{sid} @ {time.strftime('%H:%M:%S')} tick={now:.0f}\n")
            except OSError:
                pass
        time.sleep(1.5)


if __name__ == "__main__":
    main()
