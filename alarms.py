"""One launchd invocation per minute. No persistent polling process."""

import json
import os
import sqlite3
import subprocess
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

from daily_task import ROOT, STATE, Item, update


def still_active(db, claimed, key):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        items = {
            n: Item(**json.loads(data)) for n, data in conn.execute("SELECT id,data FROM tasks")
        }
    return any(
        n in items and items[n].alarm == t.alarm and items[n].audible(key, items.get(t.parent))
        for n, t in claimed.items()
    )


def notify(message, seconds):
    for path in ("/opt/homebrew/bin/alerter", "/usr/local/bin/alerter"):
        if not os.access(path, os.X_OK):
            continue
        try:
            return subprocess.Popen(
                [
                    path,
                    "--title",
                    "Daily Task",
                    "--subtitle",
                    message,
                    "--message",
                    "点击或关闭通知停止本次响铃，不会自动完成任务。",
                    "--actions",
                    "停止响铃",
                    "--close-label",
                    "停止响铃",
                    "--json",
                    "--timeout",
                    str(seconds + 2),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            continue
    script = 'on run argv\n display notification (item 1 of argv) with title "Daily Task"\nend run'
    try:
        subprocess.run(["/usr/bin/osascript", "-e", script, "--", message], timeout=3, check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def stop(proc):
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def ring(claimed, key, db, seconds=10):
    # Coalesce simultaneous tasks into a single alert and one audio stream.
    message = " · ".join(f"#{n} {t.title}" for n, t in claimed.items())[:220]
    notice = notify(message, seconds)
    player = None
    end = time.monotonic() + seconds
    try:
        while time.monotonic() < end and still_active(db, claimed, key):
            if notice and notice.poll() is not None:
                raw = notice.communicate()[0]
                try:
                    if json.loads(raw).get("activationType") in (
                        "closed",
                        "contentsClicked",
                        "actionClicked",
                    ):
                        break
                except (ValueError, AttributeError):
                    pass
                notice = None
            if not player or player.poll() is not None:
                if player and player.returncode:
                    raise RuntimeError("afplay failed")
                player = subprocess.Popen(["/usr/bin/afplay", "/System/Library/Sounds/Glass.aiff"])
            time.sleep(0.4)
    finally:
        stop(player)
        stop(notice)


def run(now, root=ROOT, state=STATE, deliver=ring):
    db = Path(state) / "tasks.db"
    if not db.is_file():
        return
    claimed = update(root, now.date(), state=state, tick=now)
    if claimed:
        deliver(claimed, now.date().isoformat(), db)


if __name__ == "__main__":
    run(datetime.now())
