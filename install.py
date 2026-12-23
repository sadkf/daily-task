"""Install from this checkout. No package manager or privileged operations."""

import argparse
import os
import platform
import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parent
HOME = Path.home()
STATE = HOME / ".local/share/daily-task"
BIN = HOME / ".local/bin/task"
APP = HOME / "Applications/Daily Task.app"
LABEL = "io.local.daily-task"


def build_app():
    APP.parent.mkdir(exist_ok=True)
    if APP.exists():
        with (APP / "Contents/Info.plist").open("rb") as f:
            if plistlib.load(f).get("CFBundleIdentifier") != "io.github.sadkf.daily-task":
                raise SystemExit("Refusing to overwrite a different application")
    with tempfile.TemporaryDirectory(dir=APP.parent) as tmp:
        stage = Path(tmp) / APP.name
        contents = stage / "Contents"
        res = contents / "Resources"
        res.mkdir(parents=True)
        binary = contents / "MacOS/DailyTask"
        binary.parent.mkdir()
        for name in ("bridge.py", "daily_task.py"):
            shutil.copyfile(SRC / name, res / name)
        (res / "python-path").write_text(sys.executable)
        icons = Path(tmp) / "App.iconset"
        icons.mkdir()
        subprocess.run(["swift", SRC / "Icon.swift", icons], check=True)
        subprocess.run(["iconutil", "-c", "icns", icons, "-o", res / "App.icns"], check=True)
        subprocess.run(
            [
                "swiftc",
                "-parse-as-library",
                "-target",
                platform.machine() + "-apple-macosx14.0",
                SRC / "DailyTask.swift",
                "-o",
                binary,
            ],
            check=True,
        )
        info = dict(
            CFBundleIdentifier="io.github.sadkf.daily-task",
            CFBundleExecutable="DailyTask",
            CFBundleName="Daily Task",
            CFBundleIconFile="App",
            CFBundlePackageType="APPL",
            CFBundleVersion="3",
            CFBundleShortVersionString="1.2.0",
            LSMinimumSystemVersion="14.0",
            NSHighResolutionCapable=True,
        )
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))
        subprocess.run(["codesign", "-s", "-", "--timestamp=none", stage], check=True)
        subprocess.run(["codesign", "--verify", "--strict", stage], check=True)
        old = Path(tmp) / "previous.app"
        if APP.exists():
            APP.rename(old)
        try:
            stage.rename(APP)
        except OSError:
            if old.exists():
                old.rename(APP)
            raise


def schedule(alarms=False):
    agents = HOME / "Library/LaunchAgents"
    agents.mkdir(parents=True, exist_ok=True)
    label = LABEL + ".alarms" if alarms else LABEL
    path = agents / (label + ".plist")
    config = dict(
        Label=label,
        ProgramArguments=[sys.executable, "-B", str(SRC / "alarms.py")]
        if alarms
        else [str(BIN), "sync"],
        RunAtLoad=True,
        StartCalendarInterval=[{"Minute": i} for i in range(60)]
        if alarms
        else dict(Hour=0, Minute=1),
        StandardErrorPath=str(STATE / ("alarm-error.log" if alarms else "error.log")),
    )
    domain = f"gui/{os.getuid()}"
    if path.exists():
        subprocess.run(["launchctl", "bootout", domain, str(path)], capture_output=True)
    path.write_bytes(plistlib.dumps(config))
    subprocess.run(["launchctl", "bootstrap", domain, path], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gui", action="store_true", help="build macOS app")
    parser.add_argument("--schedule", action="store_true", help="install daily launch agent")
    parser.add_argument("--root", type=Path, help="directory containing YYYY/MM/YYYY-MM-DD.md")
    args = parser.parse_args()
    if sys.version_info < (3, 10):
        parser.error("Python 3.10+ required")
    if (args.gui or args.schedule) and sys.platform != "darwin":
        parser.error("GUI and launchd require macOS")
    if BIN.is_symlink() or (
        BIN.exists() and not BIN.read_bytes().startswith(b"#!/bin/sh\n# daily-task launcher\n")
    ):
        parser.error(f"Existing command: {BIN}. Back it up first.")
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    BIN.parent.mkdir(parents=True, exist_ok=True)
    if args.gui:
        build_app()
    if args.root:
        (STATE / "root").write_text(str(args.root.expanduser().resolve()) + "\n")
    command = shlex.join([sys.executable, "-B", str(SRC / "daily_task.py")])
    with tempfile.NamedTemporaryFile(dir=BIN.parent, delete=False, mode="w") as f:
        f.write("#!/bin/sh\n# daily-task launcher\nexec " + command + ' "$@"\n')
        os.fchmod(f.fileno(), 0o755)
    os.replace(f.name, BIN)
    if args.schedule:
        schedule()
        schedule(alarms=True)
    print("Installed:", BIN)


if __name__ == "__main__":
    main()
