"""Keyboard-driven task browser. No database lock while awaiting input."""

import curses as c
import sqlite3
import unicodedata
from contextlib import closing
from datetime import date


def width(ch):
    return 0 if unicodedata.combining(ch) else 2 if unicodedata.east_asian_width(ch) in "WF" else 1


def fit(s, size):
    for i, ch in enumerate(s):
        size -= width(ch)
        if size < 0:
            return s[:i]
    return s


KEYS = {
    " ": "tick",
    "d": "done",
    "s": "start",
    "e": "edit",
    "l": "progress",
    "c": "child",
    "b": "block",
    "z": "sleep",
    "w": "wake",
    "t": "wait",
    "m": "alarm",
    "h": "history",
}
HELP = [
    "a  新建任务     /  搜索     r  刷新",
    "空格  完成短期 / 长期打卡",
    "l  记录进展     c  添加子任务",
    "s  开始     e  改名     h  历史",
    "b  阻塞     z  休眠     w  唤醒",
    "m  设置、修改或关闭闹铃",
    "t  设置依赖     d  完成或结束",
    "j / k  移动     Enter  菜单     Esc  返回",
]


class Back(Exception):
    pass


class Browser:
    def __init__(self, win, sync, state, labels):
        self.w, self.sync, self.state, self.labels = win, sync, state, labels
        self.color = 0
        if c.has_colors():
            c.start_color()
            c.use_default_colors()
            c.init_pair(1, c.COLOR_CYAN, -1)
            self.color = c.color_pair(1)
        c.set_escdelay(40)
        c.curs_set(0)

    def draw(self, y, text, attr=0):
        h, w = self.w.getmaxyx()
        if 0 <= y < h and w > 4:
            self.w.addstr(y, 1, fit(text.replace("\n", " "), w - 3), attr)

    def menu(self, title, choices, *, focus=None, multi=False, hint="", main=False):
        if not choices:
            raise ValueError("没有可选的任务。")
        idx = next((i for i, row in enumerate(choices) if row[0] == focus), 0)
        picked = set()
        while True:
            h, w = self.w.getmaxyx()
            self.w.erase()
            self.draw(0, " TASK  /  " + title, self.color | c.A_BOLD)
            count = max(1, h - 6)
            start = max(0, min(idx - count // 2, len(choices) - count))
            for i in range(start, min(start + count, len(choices))):
                key, text = choices[i]
                prefix = ("[✓] " if key in picked else "[ ] ") if multi else ""
                self.draw(
                    i - start + 2,
                    (" › " if i == idx else "   ") + prefix + text,
                    c.A_REVERSE | c.A_BOLD if i == idx else 0,
                )
            self.draw(h - 3, hint or f" {idx + 1} / {len(choices)}", self.color)
            self.draw(
                h - 2,
                " ↑↓ 选择   Enter 确定   "
                + ("空格 多选   " if multi else "")
                + ("a 新建   / 搜索   ? 帮助   q 退出" if main else "Esc 返回"),
            )
            k = self.w.get_wch()
            if k in ("q", "\x1b"):
                raise Back
            if k in ("j", c.KEY_DOWN, "\t"):
                idx = (idx + 1) % len(choices)
            elif k in ("k", c.KEY_UP):
                idx = (idx - 1) % len(choices)
            elif k in (c.KEY_NPAGE, c.KEY_END):
                idx = min(
                    len(choices) - 1,
                    idx + count if k == c.KEY_NPAGE else len(choices) - 1,
                )
            elif k in (c.KEY_PPAGE, c.KEY_HOME):
                idx = max(0, idx - count if k == c.KEY_PPAGE else 0)
            elif main and k in ("a", "/", "?", "r"):
                return k
            elif main and k in KEYS and isinstance(choices[idx][0], int):
                return choices[idx][0], KEYS[k]
            elif multi and k == " ":
                picked.symmetric_difference_update([choices[idx][0]])
            elif k in ("\r", "\n", c.KEY_ENTER):
                key = choices[idx][0]
                return sorted(picked or {key}) if multi else key

    def ask(self, label, text="", optional=False):
        pos = len(text)
        c.curs_set(1)
        try:
            while True:
                self.w.erase()
                self.draw(0, " TASK  /  " + label, self.color | c.A_BOLD)
                self.draw(4, " Enter 保存   Esc 取消   ←→ 移动   Ctrl+U 清空")
                h, w = self.w.getmaxyx()
                left = fit(text[:pos][::-1], w - 7)[::-1]
                self.draw(2, " › " + left + text[pos:], c.A_BOLD)
                if h > 2 and w >= 8:
                    self.w.move(2, 4 + sum(map(width, left)))
                k = self.w.get_wch()
                if k == "\x1b":
                    raise Back
                if k in ("\r", "\n", c.KEY_ENTER):
                    if text.strip() or optional:
                        return text.strip()
                elif k in ("\x7f", "\b", c.KEY_BACKSPACE) and pos:
                    text, pos = text[: pos - 1] + text[pos:], pos - 1
                elif k == c.KEY_DC:
                    text = text[:pos] + text[pos + 1 :]
                elif k == c.KEY_LEFT:
                    pos = max(0, pos - 1)
                elif k == c.KEY_RIGHT:
                    pos = min(len(text), pos + 1)
                elif k == "\x15":
                    text, pos = "", 0
                elif isinstance(k, str) and k.isprintable():
                    text, pos = text[:pos] + k + text[pos:], pos + 1
        finally:
            c.curs_set(0)

    def when(self, optional=False):
        dates = ["明天", "后天", "3天", "下周一", "7天"]
        options = [("", "暂不提醒")] if optional else []
        value = self.menu(
            "何时跟进" if optional else "何时唤醒",
            options + [(s, s) for s in dates] + [("custom", "自定义日期…")],
        )
        return self.ask("输入日期，如 2027-01-10") if value == "custom" else value

    def repetition(self, child=False):
        choices = [
            ("每天", "每天"),
            ("工作日", "工作日 · 周一到周五"),
            ("周一三五", "每周一、三、五"),
            ("custom", "自选星期…"),
        ]
        if child:
            choices.insert(0, ("", "普通子任务 · 只做一次"))
        rule = self.menu("重复方式", choices)
        if rule == "custom":
            days = self.menu(
                "选择星期 · 空格多选",
                [(i + 1, "星期" + s) for i, s in enumerate("一二三四五六日")],
                multi=True,
            )
            return "".join(map(str, days))
        return rule

    def history(self, n, t):
        with closing(sqlite3.connect(self.state / "tasks.db")) as db:
            events = db.execute(
                "SELECT time,note FROM events WHERE id=? ORDER BY rowid DESC", (n,)
            ).fetchall()
        notes = [(i, f"{stamp}  {msg}") for i, (stamp, msg) in enumerate(events)]
        if t.repeat:
            notes.insert(0, (-1, "最近七天  " + "  ".join(t.week())))
        self.menu(
            t.title,
            notes or [(0, "暂无记录")],
            hint=t.stats()
            if t.repeat
            else f" 创建于 {t.since} · 推进 {len(t.progress)} 天 · Esc 返回",
        )

    def operate(self, n, items, shortcut=None):
        t = items[n]
        if t.done:
            return self.history(n, t)
        choices = []
        if t.repeat:
            choices += [
                ("done", "今日打卡"),
                ("progress", "打卡并写备注"),
                ("repeat", "更改重复方式"),
            ]
        elif t.long_term:
            choices += [("progress", "记录今日推进（不结束）"), ("child", "添加子任务")]
        else:
            choices.append(("done", "完成任务"))
        if t.state == "ready":
            choices.append(("start", "开始执行"))
        else:
            choices.append(("wake", "回到待办 · 解除等待"))
        choices += [
            ("block", "阻塞 · 等外部条件"),
            ("sleep", "休眠 · 选择日期"),
            ("wait", "等待其他任务"),
            ("alarm", "闹铃 · " + (t.alarm or "未设置") + "  [m]"),
            ("edit", "修改标题"),
            ("history", "查看历史"),
        ]
        if t.repeat:
            choices.append(("stop", "永久结束打卡…"))
        elif not t.long_term:
            choices.append(("repeat", "转为周期打卡"))
            if not t.parent:
                choices.append(("long", "转为长期任务"))
        if t.long_term:
            if not any(x.parent == n for x in items.values()):
                choices.append(("short", "转为短期任务"))
            choices.append(("done", "结束整个长期任务…"))
        if shortcut == "tick":
            if t.long_term:
                return self.sync(action="progress", number=n)
            shortcut = "done"
        op = shortcut or self.menu(
            t.title, choices, hint=" " + self.labels[t.state] + "  " + t.detail()
        )
        if op not in dict(choices):
            raise ValueError("当前任务不支持这个操作，按回车查看可用操作。")
        if op == "alarm":
            choices = [("custom", "输入时间…")] + [
                (s, s) for s in ("08:00", "09:00", "12:00", "18:00", "21:00")
            ]
            if t.alarm:
                choices.append(("off", "关闭闹铃"))
            value = self.menu(
                "闹铃 · " + t.title, choices, hint="只在可执行日响铃 · 已完成或已打卡自动跳过"
            )
            if value == "custom":
                value = self.ask("本地时间，例如 08:30 或 1830", t.alarm)
            return self.sync(action="alarm", number=n, value=value)
        if op == "history":
            return self.history(n, t)
        if op == "done":
            if t.long_term and not self.menu(
                "确认结束？以后不再结转",
                [(False, "返回"), (True, "确认结束 " + t.title)],
            ):
                raise Back
            return self.sync(complete=[n])
        if op == "stop":
            if not self.menu("永久结束打卡？历史保留", [(False, "返回"), (True, "确认结束")]):
                raise Back
            return self.sync(action="stop", number=n)
        if op == "repeat":
            return self.sync(action="repeat", number=n, value=self.repetition())
        if op == "child":
            rule = self.repetition(child=True)
            return self.sync(add=self.ask("添加子任务 · " + t.title), parent=n, repeat=rule)
        opts = {}
        if op == "block":
            opts.update(value=self.ask("阻塞原因"), check=self.when(True))
        elif op == "sleep":
            opts["value"] = self.when()
        elif op == "progress":
            opts["value"] = self.ask("今天做了什么？可留空直接打卡", optional=True)
        elif op == "edit":
            opts["value"] = self.ask("修改标题", t.title)
        elif op == "wait":
            options = [
                (i, x.title)
                for i, x in items.items()
                if not x.done and not x.repeat and i not in (n, t.parent) and x.parent != n
            ]
            opts["deps"] = self.menu("等待哪些任务完成？", options, multi=True)
        return self.sync(action=op, number=n, **opts)

    def browse(self):
        focus, msg = None, ""
        while True:
            items = self.sync()
            choices = [("a", "＋ 新建任务")]
            active = {n: t for n, t in items.items() if not t.done}
            for n, t in active.items():
                if t.parent:
                    continue
                children = [(i, x) for i, x in items.items() if x.parent == n]
                flag = "打卡" if t.repeat else "长期" if t.long_term else "短期"
                extra = (
                    "  · 今日已推进"
                    if t.long_term and date.today().isoformat() in t.progress
                    else ""
                )
                if children:
                    from daily_task import child_summary

                    summary = child_summary([x for i, x in children])
                    if summary:
                        extra += "  · " + summary
                choices.append(
                    (
                        n,
                        f"{flag}   {self.labels[t.state]}   {t.title}{extra}  {t.detail()}",
                    )
                )
                for i, x in children:
                    if not x.done:
                        choices.append(
                            (
                                i,
                                f"    └  {self.labels[x.state]}   {x.title}  {x.detail()}",
                            )
                        )
            choices.append(("past", f"已完成  ·  {len(items) - len(active)}"))
            try:
                key = self.menu(
                    f"{date.today()}    未完成 {len(active)}",
                    choices,
                    focus=focus,
                    main=True,
                    hint=msg,
                )
            except Back:
                return
            msg = ""
            try:
                shortcut = None
                if isinstance(key, tuple):
                    key, shortcut = key
                if key == "?":
                    self.menu("快捷键", list(enumerate(HELP)))
                    continue
                if key == "r":
                    continue
                if key == "a":
                    long_term = self.menu(
                        "选择类型",
                        [
                            (False, "短期任务 · 打勾即完成"),
                            (True, "长期任务 · 打勾只记今日推进"),
                            ("habit", "独立打卡 · 按周期重复"),
                        ],
                    )
                    rule = self.repetition() if long_term == "habit" else ""
                    title = self.ask(
                        "新建打卡" if rule else "新建长期任务" if long_term else "新建短期任务"
                    )
                    if any(t.title == title and not t.parent for t in active.values()):
                        raise ValueError("已有同名任务，可选中它修改类型。")
                    focus = max(self.sync(add=title, long_term=long_term is True, repeat=rule))
                else:
                    if key in ("past", "/"):
                        term = self.ask("搜索任务").casefold() if key == "/" else ""
                        found = [
                            (i, self.labels[t.state] + "  " + t.title)
                            for i, t in items.items()
                            if (key != "past" or t.done) and term in t.title.casefold()
                        ]
                        key = self.menu("历史任务" if not term else "搜索 · " + term, found)
                    focus = key
                    if self.operate(key, items, shortcut) is None:
                        continue
                msg = " ✓ 已保存并同步 Daily"
            except Back:
                continue
            except (ValueError, OverflowError) as e:
                msg = " " + str(e)


def run(sync, state, labels):
    c.wrapper(lambda win: Browser(win, sync, state, labels).browse())
