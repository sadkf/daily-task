#!/usr/bin/env python3
"""Daily tasks: SQLite state, tagged Markdown checkboxes, optional fzf UI."""

import argparse
import fcntl
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

STATE = Path(
    os.environ.get("DAILY_TASK_STATE", Path.home() / ".local/share/daily-task")
).expanduser()
ROOT = Path(
    os.environ.get("DAILY_TASK_ROOT")
    or (
        (STATE / "root").read_text().strip()
        if (STATE / "root").is_file()
        else Path.home() / "Daily"
    )
).expanduser()
HEADER = "## 待办 <!-- daily-task -->"
BOX = re.compile(
    r"^[ \t]*[-*+] +\[([ xX])\][ \t]+(.*?)[ \t]*<!-- daily-(task|check|progress|habit):(\d+) -->[ \t]*\r?$",
    re.M,
)
LABEL = {
    "running": "▶ 进行中",
    "ready": "○ 待办",
    "blocked": "⊘ 阻塞",
    "sleep": "z 休眠",
    "done": "✓ 完成",
}


WEEK = "一二三四五六日"


def repeat_days(rule):
    rule = rule.strip()
    if rule in ("每天", "daily"):
        return "1234567"
    if rule in ("工作日", "weekdays"):
        return "12345"
    days = re.sub(r"每周|星期|周|[,，、 ]", "", rule).replace("天", "日")
    days = "".join(str(WEEK.index(c) + 1) if c in WEEK else c for c in days)
    if not re.fullmatch("[1-7]+", days):
        raise ValueError("重复规则：每天、工作日、周一三五或 1,3,5（周日为 7）")
    return "".join(sorted(set(days)))


def child_summary(children):
    todos = [t for t in children if not t.repeat]
    habits = [t for t in children if t.repeat and not t.done and t.scheduled()]
    result = []
    if todos:
        result.append(f"子任务 {sum(t.done for t in todos)}/{len(todos)}")
    if habits:
        result.append(f"今日打卡 {sum(t.checked() for t in habits)}/{len(habits)}")
    return " · ".join(result)


@dataclass
class Item:
    title: str
    since: str
    state: str = "ready"
    reason: str = ""
    due: str = ""
    last_day: str = ""
    deps: list = field(default_factory=list)
    long_term: bool = False
    parent: int = 0
    progress: list = field(default_factory=list)
    repeat: str = ""
    planned: list = field(default_factory=list)
    through: str = ""
    alarm: str = ""
    alarm_since: str = ""
    alarm_seen: str = ""

    def set_alarm(self, value, now):
        value = value.strip().lower()
        if value in ("off", "关闭"):
            self.alarm = self.alarm_since = ""
            return
        match = re.fullmatch(r"([01]?\d|2[0-3])[:：]?([0-5]\d)", value)
        if not match:
            raise ValueError("请输入闹铃时间，如 08:30、1830，或 off 关闭。")
        self.alarm = f"{int(match[1]):02d}:{match[2]}"
        self.alarm_since = now.strftime("%Y-%m-%d %H:%M")

    def alarm_due(self, now):
        if self.done or not self.alarm:
            return False
        target = datetime.combine(now.date(), datetime.strptime(self.alarm, "%H:%M").time())
        stamp = target.strftime("%Y-%m-%d %H:%M")
        return (
            self.alarm_seen != stamp
            and stamp >= self.alarm_since
            and timedelta(0) <= now - target < timedelta(minutes=5)
        )

    def audible(self, key, parent):
        return (
            self.state in ("running", "ready")
            and not self.checked(key)
            and (not self.repeat or self.scheduled(key))
            and (not parent or parent.state in ("running", "ready"))
        )

    def scheduled(self, key=None):
        return (key or date.today().isoformat()) in self.planned

    def checked(self, key=None):
        return (key or date.today().isoformat()) in self.progress

    def frequency(self):
        return {"1234567": "每天", "12345": "工作日"}.get(
            self.repeat, "周" + "、".join(WEEK[int(i) - 1] for i in self.repeat)
        )

    def week(self, today=None):
        today = today or date.today()
        days = (today - timedelta(days=i) for i in range(6, -1, -1))
        return [
            WEEK[d.weekday()]
            + (
                "✓"
                if self.checked(d.isoformat())
                else "○"
                if self.scheduled(d.isoformat())
                else "·"
            )
            for d in days
        ]

    def stats(self, key=None):
        key = key or date.today().isoformat()
        hits = set(self.progress)
        streak = 0
        for day in reversed(self.planned):
            if day in hits:
                streak += 1
            elif day != key:
                break
        total = len(self.planned)
        count = len(hits.intersection(self.planned))
        rate = f"{count / total:.0%}" if total else "—"
        return f"连续 {streak} 次 · 完成 {count}/{total} · {rate}"

    def plan(self, today, parent):
        # Materialize eligible dates, not Markdown files. Historical dates keep
        # their original schedule when the user changes a rule or pauses.
        key = today.isoformat()
        if not self.repeat or self.through > key:
            return
        start = date.fromisoformat(self.through or self.since)
        if self.through:
            start += timedelta(days=1)
        if self.planned and self.planned[-1] == key and not self.checked(key):
            self.planned.pop()
        if self.done:
            self.through = key
            return
        while start < today:
            day = start.isoformat()
            if (
                str(start.isoweekday()) in self.repeat
                and self.active_on(day)
                and (not parent or parent.active_on(day))
            ):
                self.planned.append(day)
            start += timedelta(days=1)
        if (
            str(today.isoweekday()) in self.repeat
            and self.active_on(key)
            and (not parent or parent.active_on(key))
            and not self.scheduled(key)
        ):
            self.planned.append(key)
        self.through = key

    def active_on(self, day):
        return self.state in ("running", "ready") or (self.state == "sleep" and self.due <= day)

    @property
    def done(self):
        return self.state == "done"

    def detail(self):
        alarm = f"⏰ {self.alarm}" if self.alarm and not self.done else ""
        return " · ".join(filter(None, [self.status_detail(), alarm]))

    def status_detail(self):
        if self.repeat:
            status = (
                "已结束"
                if self.done
                else "今日已打卡"
                if self.checked()
                else "今日待打卡"
                if self.scheduled()
                else "今日无需打卡"
            )
            return " · ".join(filter(None, [self.frequency(), status, self.reason, self.due]))
        if self.deps:
            return "等待 " + ", ".join(f"#{n}" for n in self.deps)
        suffix = ("唤醒" if self.state == "sleep" else "跟进") if self.due else ""
        return " ".join(filter(None, [self.reason, self.due, suffix]))


def read_day(path):
    if path.is_symlink():
        raise ValueError(f"日记是符号链接，已跳过：{path}")
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def save(path, previous, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_bytes(text.encode())
        if previous is not None:
            tmp.chmod(stat.S_IMODE(path.stat().st_mode))
        if read_day(path) != previous:
            raise ValueError("日记刚被其他程序修改，请保存后重试。")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def deadline(value, today):
    value = value.strip()
    m = re.fullmatch(r"(\d+)(?:d|天)", value)
    week = re.fullmatch(r"(下下|下|本|这)?(?:周|星期|礼拜)([一二三四五六日天1-7])", value)
    if m:
        day = today + timedelta(days=int(m[1]))
    elif value in ("明天", "后天"):
        day = today + timedelta(days=1 if value == "明天" else 2)
    elif week:
        weekday = (
            int(week[2]) - 1
            if week[2].isdigit()
            else "一二三四五六日".index(week[2].replace("天", "日"))
        )
        day = today + timedelta(
            days=weekday - today.weekday() + 7 * {"下": 1, "下下": 2}.get(week[1], 0)
        )
    else:
        day = date.fromisoformat(value)
    if day <= today:
        raise ValueError("请选择未来日期：明天、3d、下周一或 YYYY-MM-DD")
    return day.isoformat()


def clean(value):
    value = value.strip()
    if not value or not value.isprintable() or "<!-- daily-" in value:
        raise ValueError("请输入一行非空内容。")
    return value


def render(text, items, key, finished):
    nl = "\r\n" if "\r\n" in text else "\n"
    pending = {}
    parents = {t.parent for t in items.values() if t.parent and not t.done}
    for n, t in items.items():
        if t.repeat and t.scheduled(key) and (not t.done or t.checked(key)):
            pending["habit", n] = t.title
            continue
        if t.repeat and t.state != "blocked":
            continue
        if t.parent and items[t.parent].state not in ("ready", "running") and n not in finished:
            continue
        if t.state in ("ready", "running") or n in finished:
            if not t.long_term:
                pending["task", n] = t.title
            elif n not in parents:
                pending["progress", n] = t.title
        elif t.state == "blocked" and t.due and t.due <= key:
            pending["check", n] = f"跟进：{t.title}（{t.reason}）"
    lines = []
    for line in text.splitlines(keepends=True):
        m = BOX.fullmatch(line.removesuffix("\n"))
        if not m or int(m[4]) not in items:
            lines.append(line)
            continue
        kind, n = m[3], int(m[4])
        if kind == "task" and items[n].repeat:
            continue
        if kind == "progress" and not items[n].long_term:
            continue
        title = pending.pop((kind, n), None)
        # A checked progress row is still today's editable copy. Keep the
        # checkbox but publish the new title before the next import.
        if kind != "check":
            line = line[: m.start(2)] + items[n].title + line[m.end(2) :]
        if m[1] != " ":
            lines.append(line)
        elif kind == "habit" and items[n].checked(key):
            lines.append(line.replace("[ ]", "[x]", 1))
        elif (kind == "task" and items[n].done) or (
            kind == "progress" and (items[n].done or key in items[n].progress)
        ):
            lines.append(line.replace("[ ]", "[x]", 1))
        elif title is not None:
            lines.append(line[: m.start(2)] + title + line[m.end(2) :] if kind == "check" else line)
    new = [
        f"- [{'x' if n in finished or (kind in ('progress', 'habit') and key in items[n].progress) else ' '}] {title} <!-- daily-{kind}:{n} -->{nl}"
        for (kind, n), title in pending.items()
    ]
    pos = next((i for i, line in enumerate(lines) if line.rstrip("\r\n") == HEADER), None)
    if new:
        if pos is None:
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += nl
            if lines and lines[-1].strip():
                lines.append(nl)
            pos = len(lines)
            lines.append(HEADER + nl)
        while pos + 1 < len(lines) and BOX.match(lines[pos + 1]):
            pos += 1
        if not lines[pos].endswith("\n"):
            lines[pos] += nl
        lines[pos + 1 : pos + 1] = new
    elif pos is not None and not any(BOX.match(line) for line in lines):
        lines.pop(pos)
    # Move only our tagged project rows; leave freeform notes and ordinary tasks alone.
    long_header = "## 长期推进 <!-- daily-long -->"
    groups = {}
    ordinary = []
    for line in lines:
        if line.rstrip("\r\n") == long_header or re.fullmatch(
            r"### .* <!-- daily-group:\d+ -->", line.rstrip("\r\n")
        ):
            continue
        m = BOX.match(line)
        if m and int(m[4]) in items and (m[3] == "progress" or items[int(m[4])].parent):
            groups.setdefault(items[int(m[4])].parent, []).append(line.rstrip("\r\n") + nl)
        else:
            ordinary.append(line)
    if not any(BOX.match(line) for line in ordinary):
        ordinary = [line for line in ordinary if line.rstrip("\r\n") != HEADER]
    if groups:
        if ordinary and not ordinary[-1].endswith("\n"):
            ordinary.append(nl)
        ordinary.append(long_header + nl)
        for line in groups.pop(0, []):
            n = int(BOX.match(line)[4])
            if n not in groups and items[n].long_term:
                ordinary.append(line)
        for parent, children in groups.items():
            ordinary.append(f"### {items[parent].title} <!-- daily-group:{parent} -->{nl}")
            ordinary.extend(children)
    return "".join(ordinary)


def update(
    root,
    today,
    *,
    add=None,
    complete=(),
    action=None,
    number=None,
    value="",
    check="",
    deps=(),
    state=None,
    long_term=False,
    parent=0,
    repeat="",
    alarm="",
    tick=None,
):
    state = state or root / ".task-state"
    state.mkdir(parents=True, mode=0o700, exist_ok=True)
    key = today.isoformat()
    path = root / today.strftime("%Y/%m") / (key + ".md")
    with (
        (state / "lock").open("a") as lock,
        closing(sqlite3.connect(state / "tasks.db")) as db,
        db,
    ):
        fcntl.flock(lock, fcntl.LOCK_EX)
        db.execute("CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY, data TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS events(id INTEGER, time TEXT, note TEXT)")
        old = dict(db.execute("SELECT id,data FROM tasks ORDER BY id"))
        items = {n: Item(**json.loads(data)) for n, data in old.items()}
        if tick is not None and not any(t.alarm_due(tick) for t in items.values()):
            return {}
        previous = read_day(path)
        text = (previous or b"").decode()
        stamp = key + datetime.now().strftime(" %H:%M")

        def log(n, msg):
            db.execute("INSERT INTO events VALUES(?,?,?)", (n, stamp, msg))

        def get(n):
            if n not in items:
                raise ValueError(f"没有任务 #{n}，用 task 查看编号。")
            return items[n]

        def advance(n, when, note=""):
            t = get(n)
            if when not in t.progress or note:
                if when not in t.progress:
                    t.progress.append(when)
                note = ("打卡" if t.repeat else "推进") + (" " + note if note else "")
                db.execute(
                    "INSERT INTO events VALUES(?,?,?)",
                    (n, stamp if when == key else when, note),
                )

        def change(n, status, reason="", due="", waiting=()):
            t = get(n)
            t.state, t.reason, t.due, t.deps = status, reason, due, list(waiting)
            log(n, (LABEL[status] + " " + t.detail()).strip())

        def checkin(n, when, note=""):
            t = get(n)
            if not t.scheduled(when):
                raise ValueError("今天不在打卡计划内，或任务已暂停。")
            advance(n, when, note)
            if t.parent:
                advance(t.parent, when)

        for t in items.values():
            if t.repeat:
                t.plan(today, items.get(t.parent))

        # Import v1 tasks and edits from the latest published copy, including
        # changes saved just before midnight. Older copies can only mark done.
        days = sorted(p for p in root.glob("????/??/????-??-??.md") if p < path)
        for day in [*days, path]:
            raw = previous if day == path else read_day(day)
            if not raw or b"<!-- daily-" not in raw:
                continue
            for m in BOX.finditer(raw.decode()):
                mark, title, kind, num = m.groups()
                n = int(num)
                if kind == "habit":
                    t = items.get(n)
                    if not t or not t.repeat or not t.scheduled(day.stem):
                        continue
                    if day.stem >= t.last_day and title.strip():
                        t.title = title.strip()
                        t.last_day = day.stem
                    if mark != " " and not t.checked(day.stem):
                        checkin(n, day.stem)
                    continue
                if kind == "check":
                    t = items.get(n)
                    if mark != " " and t and t.state == "blocked" and t.due and t.due <= day.stem:
                        t.due = ""
                        log(n, "已跟进，仍阻塞")
                    continue
                if n not in items:
                    items[n] = Item(title.strip(), day.stem, long_term=kind == "progress")
                    log(n, "从日记导入")
                t = items[n]
                if t.repeat or (kind == "progress" and not t.long_term):
                    continue
                if day.stem >= t.last_day and title.strip():
                    t.title = title.strip()
                    t.last_day = day.stem
                if mark != " " and not t.done:
                    if kind == "progress" or t.long_term:
                        advance(n, day.stem)
                    else:
                        change(n, "done")
                        if t.parent:
                            advance(t.parent, day.stem)

        if add is not None:
            title = clean(add)
            if repeat and long_term:
                raise ValueError("打卡任务不能同时是长期项目。")
            if repeat:
                repeat = repeat_days(repeat)
            if parent and (not get(parent).long_term or get(parent).done or long_term):
                raise ValueError("请选择未结束的长期任务。")
            existing = next(
                (
                    i
                    for i, t in items.items()
                    if not t.done and t.title == title and t.parent == parent
                ),
                None,
            )
            if existing and items[existing].repeat != repeat:
                raise ValueError("已有同名任务，请使用其他标题或修改原任务。")
            if existing and long_term and not items[existing].long_term:
                raise ValueError(f"已有同名短期任务，可用 task long {existing} 转换。")
            if existing is None:
                n = max(items, default=0) + 1
                items[n] = Item(title, key, long_term=long_term, parent=parent, repeat=repeat)
                log(n, "创建 " + title)
            if alarm:
                target = existing if existing is not None else n
                get(target).set_alarm(alarm, datetime.now())
                log(target, "闹铃 " + (get(target).alarm or "已关"))
        finished = set()
        for n in complete:
            if not get(n).done:
                if items[n].repeat:
                    checkin(n, key)
                    continue
                if any(
                    child.parent == n and not child.done and not child.repeat and i not in complete
                    for i, child in items.items()
                ):
                    raise ValueError("请先完成未结束的子任务。")
                for i, child in items.items():
                    if child.parent == n and child.repeat and not child.done:
                        change(i, "done")
                change(n, "done")
                if items[n].parent:
                    advance(items[n].parent, key)
                finished.add(n)

        if action:
            t = get(number)
            if t.done:
                raise ValueError("任务已完成。")
            if action == "alarm":
                t.set_alarm(value, datetime.now())
                log(number, "闹铃 " + (t.alarm or "已关"))
            elif action == "stop":
                if not t.repeat:
                    raise ValueError("stop 只用于永久结束打卡。")
                change(number, "done")
            elif action == "repeat":
                if t.long_term or any(number in x.deps for x in items.values()):
                    raise ValueError("长期项目或其他任务的前置条件不能转为打卡。")
                if not t.repeat:
                    t.through = key
                t.repeat = repeat_days(value)
                log(number, "打卡规则 " + t.frequency())
            elif action == "long":
                if t.repeat:
                    raise ValueError("打卡不能转为长期项目。")
                if t.parent:
                    raise ValueError("子任务不能再分层。")
                t.long_term = True
                log(number, "转为长期任务")
            elif action == "short":
                if any(child.parent == number for child in items.values()):
                    raise ValueError("已有子任务，不能转为短期。")
                t.long_term = False
                log(number, "转为短期任务")
            elif action == "progress" and t.repeat:
                checkin(number, key, clean(value) if value else "")
            elif action == "progress":
                if not t.long_term:
                    raise ValueError("只有长期任务可以记录推进。")
                advance(number, key, clean(value) if value else "")
            elif action == "wait":
                waiting = [n for n in dict.fromkeys(deps) if not get(n).done]
                if any(get(i).repeat for i in waiting):
                    raise ValueError("打卡任务不能作为一次性前置条件。")
                stack, seen = waiting.copy(), set()
                while stack:
                    n = stack.pop()
                    if n == number or get(n).parent == number or t.parent == n:
                        raise ValueError("不能等待自己或形成循环依赖。")
                    if n not in seen:
                        seen.add(n)
                        stack.extend(get(n).deps)
                change(number, "blocked" if waiting else "ready", waiting=waiting)
            elif action == "sleep":
                change(number, "sleep", due=deadline(value, today))
            elif action == "block":
                change(
                    number,
                    "blocked",
                    clean(value),
                    deadline(check, today) if check else "",
                )
            elif action == "edit":
                t.title = clean(value)
                log(number, "改名 " + t.title)
            elif action == "wake":
                change(number, "ready")
            elif action == "start":
                if t.state not in ("ready", "running"):
                    raise ValueError("任务仍在等待，先用 task wake 手动解除。")
                change(number, "running")
            else:
                raise ValueError("未知操作")
        for n, t in items.items():
            if t.state == "sleep" and t.due <= key:
                change(n, "ready")
            if t.deps:
                t.deps = [dep for dep in t.deps if not get(dep).done]
                if not t.deps:
                    change(n, "ready")
            if (
                t.state in ("ready", "running")
                or n in finished
                or (action == "edit" and n == number)
            ):
                t.last_day = key
        claimed = {}
        for n, t in items.items():
            if t.repeat:
                t.plan(today, items.get(t.parent))
            if tick is not None and t.alarm_due(tick):
                # Claim in the same transaction as Markdown import. Skipped
                # occurrences cannot fire later when the task resumes.
                t.alarm_seen = key + " " + t.alarm
                if t.audible(key, items.get(t.parent)):
                    claimed[n] = t
            data = json.dumps(vars(t), ensure_ascii=False)
            if data != old.get(n):
                db.execute("INSERT OR REPLACE INTO tasks VALUES(?,?)", (n, data))
        result = render(text, items, key, finished)
        if result != text:
            save(path, previous, result)
        return claimed if tick is not None else items


def sync(**kwargs):
    return update(ROOT, date.today(), state=STATE, **kwargs)


def row(n, t, items=None):
    kind = f"└ #{t.parent}" if t.parent else "长期" if t.long_term else "短期"
    if t.repeat:
        kind = f"└ #{t.parent} 打卡" if t.parent else "打卡"
    details = [t.detail()]
    if t.long_term:
        if date.today().isoformat() in t.progress:
            details.append("今日已推进")
        if items:
            children = [x for x in items.values() if x.parent == n]
            if children:
                details.append(child_summary(children))
    return f"{n:>3}  {kind}  {LABEL[t.state]}  {t.title}" + "".join(
        "  · " + d for d in details if d
    )


def rows(items, show_all=False):
    for status in LABEL:
        for n, t in items.items():
            if not t.parent and t.state == status and (show_all or not t.done):
                yield row(n, t, items)
                for i, child in items.items():
                    if child.parent == n and (show_all or not child.done):
                        yield row(i, child)


def pick(choices, prompt, multi=False):
    cmd = [
        "fzf",
        "--height=60%",
        "--reverse",
        "--prompt=" + prompt + " › ",
        "--no-multi",
    ]
    if multi:
        cmd += ["--multi", "--header=Tab 多选 · Enter 完成 · Esc 取消"]
    result = subprocess.run(cmd, input="\n".join(choices), text=True, stdout=subprocess.PIPE)
    if result.returncode in (1, 130):
        return []
    result.check_returncode()
    return result.stdout.splitlines()


def show(n, items):
    if n not in items:
        raise ValueError(f"没有任务 #{n}")
    t = items[n]
    print(row(n, t, items), " · 创建于", t.since)
    if t.repeat:
        print(t.stats())
        print("最近七天  " + "  ".join(t.week()))
    if t.long_term:
        print(f"累计推进 {len(t.progress)} 天")
        for i, child in items.items():
            if child.parent == n:
                print(row(i, child))
    with closing(sqlite3.connect(STATE / "tasks.db")) as db:
        for stamp, msg in db.execute(
            "SELECT time,note FROM events WHERE id=? ORDER BY rowid", (n,)
        ):
            print("  ", stamp, msg)


def ui():
    from task_ui import run

    run(sync, STATE, LABEL)


def main():
    parser = argparse.ArgumentParser(
        prog="task",
        description="直接运行打开 TUI。Daily 勾选短期即完成，长期只记今日推进。",
        epilog="示例：task add -l 学英语  |  task add -p 1 复习词汇  |  task log 1 完成第一课",
    )
    sub = parser.add_subparsers(dest="cmd", metavar="命令")
    add = sub.add_parser("add", aliases=["a"], help="新增短期任务；-l 长期，-p 编号 添加子任务")
    kind = add.add_mutually_exclusive_group()
    kind.add_argument("-l", "--long", dest="long_term", action="store_true", help="新建长期任务")
    kind.add_argument("-p", "--parent", type=int, metavar="编号", help="指定长期父任务")
    add.add_argument("-r", "--repeat", default="", help="打卡：每天、工作日或周一三五，可搭配 -p")
    add.add_argument("--alarm", default="", metavar="HH:MM", help="在任务可执行的日子提醒")
    add.add_argument("title", nargs="*", metavar="标题")
    p = sub.add_parser("alarm", help="设置闹铃：task alarm 1 08:30；off 关闭")
    p.add_argument("number", type=int)
    p.add_argument("value", metavar="HH:MM|off")
    p = sub.add_parser("repeat", help="把普通任务改为打卡或修改重复规则")
    p.add_argument("number", type=int)
    p.add_argument("value", metavar="规则")
    for cmd, desc in [
        ("stop", "永久结束打卡任务"),
        ("long", "转为长期任务"),
        ("short", "转为短期任务"),
        ("log", "记录今日推进，内容可省略"),
    ]:
        p = sub.add_parser(cmd, help=desc)
        p.add_argument("number", type=int)
        if cmd == "log":
            p.add_argument("value", nargs="*", metavar="进展")
    sub.add_parser("list", aliases=["ls"], help="查看任务，-a 包含已完成").add_argument(
        "-a", "--all", action="store_true"
    )
    sub.add_parser(
        "done", aliases=["d"], help="打卡记当天，普通任务完成，长期项目正式结束"
    ).add_argument("ids", type=int, nargs="*")
    sub.add_parser("ui", help="交互管理任务")
    sub.add_parser("gui", help="打开 macOS 桌面应用")
    sub.add_parser("sync", help="同步 Daily")
    for cmd, desc in [
        ("start", "开始"),
        ("wake", "唤醒并清除等待"),
        ("show", "详情与历史"),
        ("edit", "改名"),
        ("block", "阻塞，可用 --check 3d 提醒跟进"),
        ("sleep", "休眠到指定日期"),
        ("wait", "等待一个或多个任务完成"),
    ]:
        p = sub.add_parser(cmd, help=desc)
        p.add_argument("number", type=int)
        if cmd in ("block", "edit"):
            p.add_argument("value", nargs="+", metavar="内容")
        if cmd == "block":
            p.add_argument("--check", metavar="日期", default="")
        if cmd == "sleep":
            p.add_argument("value", metavar="日期")
        if cmd == "wait":
            p.add_argument("deps", type=int, nargs="+", metavar="前置编号")
    args = vars(parser.parse_args())
    cmd = args.pop("cmd")
    try:
        if cmd == "gui":
            return subprocess.call(["open", str(Path.home() / "Applications/Daily Task.app")])
        if cmd == "ui" or (cmd is None and sys.stdin.isatty() and sys.stdout.isatty()):
            ui()
        elif cmd in ("add", "a"):
            title = clean(" ".join(args["title"]) if args["title"] else input("新待办 › "))
            parent = args["parent"]
            if parent is not None and parent <= 0:
                raise ValueError("父任务编号必须是正整数。")
            items = sync(
                add=title,
                parent=parent or 0,
                long_term=args["long_term"],
                repeat=args["repeat"],
                alarm=args["alarm"],
            )
            print(
                next(
                    row(n, t, items)
                    for n, t in items.items()
                    if not t.done and t.title == title and t.parent == (parent or 0)
                )
            )
        elif cmd in ("done", "d"):
            ids = args["ids"]
            if not ids:
                choices = list(rows(sync()))
                if not choices:
                    print("没有未完成的任务。")
                    return 0
                ids = [int(s.split()[0]) for s in pick(choices, "完成", True)]
            if ids:
                items = sync(complete=ids)
                for n in dict.fromkeys(ids):
                    print(row(n, items[n]))
        elif cmd == "show":
            show(args["number"], sync())
        elif cmd in (None, "ls", "list", "sync"):
            items = sync()
            if cmd != "sync":
                print("\n".join(rows(items, args.get("all"))) or "暂无待办 · task add 任务内容")
        else:
            if isinstance(args.get("value"), list):
                args["value"] = " ".join(args["value"])
            items = sync(action="progress" if cmd == "log" else cmd, **args)
            n = args["number"]
            print(row(n, items[n], items))
        return 0
    except (
        OSError,
        ValueError,
        OverflowError,
        sqlite3.Error,
        subprocess.CalledProcessError,
    ) as error:
        print(f"task: {error}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        return 130


if __name__ == "__main__":
    sys.exit(main())
