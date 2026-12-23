import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import daily_task as task


class Daily(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.day = date(2026, 12, 31)

    def run_day(self, offset=0, **kw):
        return task.update(self.root, self.day + timedelta(days=offset), **kw)

    def file(self, offset=0):
        return self.root / (self.day + timedelta(days=offset)).strftime("%Y/%m/%Y-%m-%d.md")

    def test_roll(self):
        self.run_day()
        self.assertFalse(self.file().exists())
        self.run_day(add="写周报")
        self.run_day(add="写周报")
        self.run_day(add="买票")
        self.run_day(1)
        first = self.file(1).read_text()
        self.assertEqual(first.count("- [ ]"), 2)
        self.run_day(1)
        self.assertEqual(first, self.file(1).read_text())
        self.file(1).write_text(first.replace("[ ] 写周报", "[X] 写周报").replace("买票", "买车票"))
        self.run_day(4)
        self.assertNotIn("周报", self.file(4).read_text())
        self.assertIn("买车票", self.file(4).read_text())
        self.assertFalse(self.file(3).exists())
        self.run_day(4, complete=[2])
        self.assertIn("[x]", self.file(4).read_text())
        self.run_day(5)
        self.assertFalse(self.file(5).exists())

    def test_late_tick(self):
        self.run_day(add="A")
        self.run_day(1)
        self.file().write_text(self.file().read_text().replace("[ ]", "[x]"))
        self.run_day(1)
        self.assertIn("[x]", self.file(1).read_text())
        self.run_day(2)
        self.assertFalse(self.file(2).exists())

    def test_other_notes(self):
        self.file().parent.mkdir(parents=True)
        before = b"---\r\nkey: 2\r\n---\r\n- [ ] manual"
        self.file().write_bytes(before)
        self.run_day(add="A")
        with self.file().open("ab") as f:
            f.write(b"\r\n## unrelated\r\nnotes")
        self.run_day(add="B")
        data = self.file().read_bytes()
        self.assertTrue(data.startswith(before))
        self.assertTrue(data.endswith(b"\r\n## unrelated\r\nnotes"))
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))
        self.run_day(1)
        self.assertNotIn("manual", self.file(1).read_text())

    def test_invalid(self):
        self.run_day(add="A")
        for kw in [dict(add=" "), dict(add="\nB\nC"), dict(complete=[1, 3])]:
            with self.assertRaises(ValueError):
                self.run_day(**kw)
        self.assertFalse(self.run_day()[1].done)

    def test_followup(self):
        self.run_day(add="A")
        self.run_day(action="block", number=1, value="审批", check="明天")
        self.assertNotIn("daily-task:1", self.file().read_text())
        self.run_day(1)
        text = self.file(1).read_text()
        self.assertIn("跟进：A", text)
        self.file(1).write_text(text.replace("[ ]", "[x]"))
        self.assertEqual(self.run_day(2)[1].state, "blocked")
        self.assertFalse(self.file(2).exists())
        self.run_day(2, action="wake", number=1)
        self.assertIn("[ ] A", self.file(2).read_text())

    def test_dependency(self):
        for name in "ABC":
            self.run_day(add=name)
        self.run_day(action="wait", number=3, deps=[1, 2])
        with self.assertRaises(ValueError):
            self.run_day(action="wait", number=1, deps=[3])
        self.run_day(1, complete=[2])
        self.assertNotIn("[ ] C", self.file(1).read_text())
        self.file(1).write_text(self.file(1).read_text().replace("[ ] A", "[x] A"))
        self.assertEqual(self.run_day(1)[3].state, "ready")
        self.assertIn("[ ] C", self.file(1).read_text())

    def test_sleep_and_edit(self):
        self.run_day(add="A")
        self.run_day(1, action="sleep", number=1, value="3d")
        self.run_day(1, action="edit", number=1, value="B")
        self.run_day(3)
        self.assertFalse(self.file(3).exists())
        self.assertEqual(self.run_day(4)[1].state, "ready")
        self.assertIn("[ ] B", self.file(4).read_text())
        self.run_day(4, action="start", number=1)
        self.assertEqual(self.run_day(5)[1].state, "running")

    def test_ui(self):
        import task_ui

        with (
            patch.object(task, "ROOT", self.root),
            patch.object(task, "STATE", self.root / "state"),
            patch.object(task_ui.c, "wrapper", side_effect=lambda f: f(None)),
            patch.object(task_ui.Browser, "__init__", return_value=None),
            patch.object(task_ui.Browser, "sync", staticmethod(task.sync), create=True),
            patch.object(task_ui.Browser, "labels", task.LABEL, create=True),
            patch.object(
                task_ui.Browser,
                "menu",
                side_effect=["a", True, 1, "start", task_ui.Back],
            ),
            patch.object(task_ui.Browser, "ask", return_value="test"),
        ):
            task.ui()
            self.assertEqual(task.sync()[1].state, "running")

    def test_progress(self):
        self.run_day(add="目标")
        self.run_day(action="long", number=1)
        self.file().write_text(self.file().read_text().replace("[ ]", "[x]"))
        t = self.run_day(1)[1]
        self.assertFalse(t.done)
        self.assertEqual(t.progress, ["2026-12-31"])
        self.assertIn("[ ] 目标", self.file(1).read_text())
        self.run_day(1, action="progress", number=1, value="记录")
        self.assertIn("[x] 目标", self.file(1).read_text())
        self.run_day(1, complete=[1])
        self.run_day(2)
        self.assertFalse(self.file(2).exists())

    def test_parent(self):
        self.run_day(add="目标", long_term=True)
        self.run_day(add="第一步", parent=1)
        self.run_day(add="待办事项")
        text = self.file().read_text()
        self.assertNotIn("[ ] 目标", text)
        self.assertIn("### 目标", text)
        self.run_day()
        self.assertEqual(text, self.file().read_text())
        with self.assertRaises(ValueError):
            self.run_day(complete=[1])
        self.run_day(complete=[2])
        self.assertEqual(self.file().read_text().count("目标"), 1)
        self.assertEqual(self.run_day()[1].progress, ["2026-12-31"])
        self.run_day(1)
        self.assertIn("[ ] 目标", self.file(1).read_text())

    def test_rename_after_checkin(self):
        self.run_day(add="旧标题", long_term=True)
        self.run_day(action="progress", number=1)
        for title in ["新标题 A", "更长的新标题 B"]:
            self.run_day(action="edit", number=1, value=title)
            self.assertIn("[x] " + title, self.file().read_text())
            self.assertEqual(self.run_day()[1].title, title)
        self.assertEqual(self.run_day(1)[1].title, title)
        self.assertIn("[ ] " + title, self.file(1).read_text())

    def test_keyboard(self):
        import task_ui

        browser = task_ui.Browser.__new__(task_ui.Browser)
        browser.sync = self.run_day
        browser.labels = task.LABEL
        items = self.run_day(add="目标", long_term=True)
        browser.operate(1, items, "tick")
        with patch.object(browser, "ask", return_value="改名"):
            browser.operate(1, items, "edit")
        self.assertEqual(self.run_day()[1].title, "改名")
        self.assertFalse(self.run_day()[1].done)

    def test_dates(self):
        self.assertEqual(task.deadline("下周一", self.day), "2027-01-04")
        self.assertEqual(task.deadline("3d", self.day), "2027-01-03")

    def test_habit_mixed(self):
        self.run_day(add="英语", long_term=True)
        self.run_day(add="背词", parent=1, repeat="每天")
        self.run_day(add="购书", parent=1)
        self.file().write_text(self.file().read_text().replace("[ ]", "[x]"))
        items = self.run_day(1)
        self.assertEqual(items[1].progress, ["2026-12-31"])
        self.assertTrue(items[3].done)
        self.assertFalse(items[2].done)
        self.assertEqual(items[2].progress, ["2026-12-31"])
        self.assertIn("[ ] 背词", self.file(1).read_text())
        self.assertNotIn("购书", self.file(1).read_text())
        self.assertNotIn("[ ] 英语", self.file(1).read_text())
        self.run_day(1, complete=[2, 2])
        items = self.run_day(1, action="edit", number=2, value="记单词")
        self.assertIn("[x] 记单词", self.file(1).read_text())
        self.assertEqual(len(items[2].progress), 2)
        self.assertEqual(len(items[1].progress), 2)
        self.assertEqual(self.run_day(1)[2].title, "记单词")
        self.assertIn("连续 2 次", items[2].stats("2027-01-01"))

    def test_workdays_and_streak(self):
        self.run_day(add="复盘", repeat="工作日")
        self.run_day(complete=[1])
        self.run_day(1, complete=[1])
        self.run_day(2)
        self.assertFalse(self.file(2).exists())
        with self.assertRaises(ValueError):
            self.run_day(3, complete=[1])
        t = self.run_day(4)[1]
        self.assertIn("连续 2 次", t.stats("2027-01-04"))
        t = self.run_day(5, complete=[1])[1]
        self.assertEqual(t.stats("2027-01-05"), "连续 1 次 · 完成 3/4 · 75%")
        self.assertEqual(self.file(5).read_text().count("复盘"), 1)

    def test_pause_and_end(self):
        self.run_day(add="项目", long_term=True)
        self.run_day(add="练习", parent=1, repeat="每天")
        self.run_day(complete=[2])
        self.run_day(1, action="sleep", number=1, value="3d")
        self.run_day(2)
        self.assertFalse(self.file(2).exists())
        t = self.run_day(5)[2]
        self.assertEqual(t.planned, ["2026-12-31", "2027-01-04", "2027-01-05"])
        self.run_day(5, action="block", number=1, value="休假")
        self.assertNotIn("练习", self.file(5).read_text())
        with self.assertRaises(ValueError):
            self.run_day(6, complete=[2])
        self.run_day(8, action="wake", number=1)
        self.assertIn("练习", self.file(8).read_text())
        items = self.run_day(8, complete=[1])
        self.assertTrue(items[2].done)
        self.assertEqual(items[2].planned, ["2026-12-31", "2027-01-04"])
        self.run_day(9)
        self.assertFalse(self.file(9).exists())

    def test_custom_days_and_stop(self):
        self.run_day(add="跑步", repeat="周一、三、五")
        self.assertFalse(self.file().exists())
        t = self.run_day(6)[1]
        self.assertEqual(t.planned, ["2027-01-01", "2027-01-04", "2027-01-06"])
        self.assertEqual(self.file(6).read_text().count("跑步"), 1)
        self.run_day(6, complete=[1])
        self.run_day(6, action="stop", number=1)
        self.run_day(8)
        self.assertFalse(self.file(8).exists())
        self.assertIn("[x] 跑步", self.file(6).read_text())
        for rule in ["每小时", "8", "周", "-1"]:
            with self.assertRaises(ValueError):
                self.run_day(8, add="无效", repeat=rule)

    def test_convert_and_reschedule(self):
        self.run_day(add="阅读")
        self.run_day(2, action="repeat", number=1, value="每天")
        t = self.run_day(2, complete=[1])[1]
        self.assertEqual(t.planned, ["2027-01-02"])
        t = self.run_day(2, action="repeat", number=1, value="周一")[1]
        self.assertEqual(t.progress, ["2027-01-02"])
        self.run_day(3)
        self.assertFalse(self.file(3).exists())
        self.assertEqual(self.run_day(4)[1].planned, ["2027-01-02", "2027-01-04"])

    def test_race(self):
        self.run_day(add="A")
        old = self.file().read_bytes()
        self.file().write_text("external change")
        with self.assertRaises(ValueError):
            task.save(self.file(), old, "overwrite")
        self.assertEqual(self.file().read_text(), "external change")
