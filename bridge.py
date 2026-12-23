"""One JSON request on stdin; no network service or command interpolation."""

import json
import sqlite3
import sys
from contextlib import closing
from datetime import date

from daily_task import LABEL, STATE, child_summary, sync


def snapshot(request):
    items = sync(**request)
    with closing(sqlite3.connect(STATE / "tasks.db")) as db:
        history = {}
        for n, time, note in db.execute("SELECT id,time,note FROM events ORDER BY rowid DESC"):
            history.setdefault(n, []).append(f"{time}   {note}")
    return [
        dict(
            id=n,
            title=t.title,
            status=t.state,
            label=LABEL[t.state].split(" ", 1)[1],
            detail=t.detail(),
            parent=t.parent,
            project=t.long_term,
            alarm=t.alarm,
            rule=t.repeat,
            scheduled=t.scheduled(),
            stats=t.stats() if t.repeat else "",
            summary=child_summary([x for x in items.values() if x.parent == n])
            if t.long_term
            else "",
            week=t.week() if t.repeat else [],
            since=t.since,
            today=date.today().isoformat() in t.progress,
            days=len(t.progress),
            history=history.get(n, []),
        )
        for n, t in items.items()
    ]


if __name__ == "__main__":
    try:
        print(json.dumps({"items": snapshot(json.load(sys.stdin))}, ensure_ascii=False))
    except (ValueError, OSError, OverflowError, sqlite3.Error) as e:
        print(json.dumps({"error": str(e)}))
