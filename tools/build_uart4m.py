#!/usr/bin/env python3
"""Build a separate experimental 4 Mbaud bitstream without replacing impl/."""

from pathlib import Path
import os
import shutil
import subprocess

root = Path(__file__).resolve().parents[1]
os.chdir(root)
trial = root / "build/uart4m/trial"
trial.mkdir(parents=True, exist_ok=True)
for name in ("rtl", "constraints"):
    shutil.copytree(root / name, trial / name, dirs_exist_ok=True)
assets = trial / "assets"
if not assets.exists():
    assets.symlink_to(root / "assets", target_is_directory=True)
top = trial / "rtl/top.sv"
source = top.read_text()
if source.count("UART_BAUD=3000000") != 1:
    raise SystemExit("unexpected top-level UART default; refusing to build")
top.write_text(source.replace("UART_BAUD=3000000", "UART_BAUD=4000000"))
script = trial / "build.tcl"
script.write_text(
    'set root [pwd]\ncd build/uart4m/trial\nsource "$root/scripts/build.tcl"\n'
)
subprocess.run(["bash", "tools/gowin.sh", str(script)], check=True)
subprocess.run(
    ["python3", "tools/check_timing.py", str(trial / "impl/pnr/vibe3d.tr")],
    check=True,
)
print("Experimental bitstream:", trial / "impl/pnr/vibe3d.fs")
