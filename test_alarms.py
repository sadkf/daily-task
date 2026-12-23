import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import alarms
from daily_task import update


class AlarmTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "journal"
        self.state = Path(tmp.name) / "state"
        self.now = datetime(2030, 1, 7, 9, 0)  # Monday
        self.deliver = Mock()
        clock = patch("daily_task.datetime", wraps=datetime)
        self.addCleanup(clock.stop)
        clock.start().now.return_value = self.now - timedelta(hours=1)

    def edit(self, **kw):
        return update(self.root, self.now.date(), state=self.state, **kw)

    def run_at(self, **kw):
        self.deliver.reset_mock()
        alarms.run(self.now + timedelta(**kw), self.root, self.state, self.deliver)
        return list(self.deliver.call_args.args[0]) if self.deliver.called else []

    def test_claim_and_disable(self):
        self.edit(add="练习", alarm="900")
        self.edit(add="复盘", alarm="09:00")
        self.assertEqual(self.run_at(seconds=-1), [])
        self.assertEqual(self.run_at(seconds=40), [1, 2])
        args = self.deliver.call_args.args
        self.assertTrue(alarms.still_active(args[2], args[0], args[1]))
        self.assertEqual(self.run_at(minutes=2), [])
        self.edit(action="alarm", number=1, value="off")
        self.edit(complete=[2])
        self.assertFalse(alarms.still_active(args[2], args[0], args[1]))
        self.assertEqual(self.run_at(days=1), [])

    def test_daily_and_parent(self):
        self.edit(add="英语", long_term=True, alarm="09:00")
        self.edit(add="背词", repeat="周一三五", alarm="09:00", parent=1)
        self.edit(add="其他", alarm="09:00")
        path = next(self.root.rglob("*.md"))
        path.write_text(path.read_text().replace("[ ]", "[x]"))
        self.assertEqual(self.run_at(), [])
        self.assertEqual(self.run_at(days=1), [1])
        self.assertEqual(self.run_at(days=2), [1, 2])

    def test_sleep_block_and_timeout(self):
        self.edit(add="项目", long_term=True)
        self.edit(add="孩子", parent=1, alarm="09:00", repeat="每天")
        self.edit(action="sleep", number=1, value="明天")
        self.edit(add="其他", alarm="09:00")
        self.edit(action="block", number=3, value="等回复")
        self.assertEqual(self.run_at(), [])
        self.assertEqual(self.run_at(days=1, minutes=4), [2])
        self.assertEqual(self.run_at(days=2, minutes=5), [])

    def test_time_validation_and_reschedule(self):
        self.edit(add="晨读", alarm="07:59")
        self.assertEqual(self.run_at(minutes=-60), [])
        for bad in ["24:00", "9:60", "-1", "abc"]:
            with self.assertRaises(ValueError):
                self.edit(action="alarm", number=1, value=bad)
        self.edit(action="alarm", number=1, value="9：00")
        self.assertEqual(self.run_at(), [1])
        self.edit(action="alarm", number=1, value="0900")
        self.assertEqual(self.run_at(), [])
        self.edit(action="alarm", number=1, value="0910")
        self.assertEqual(self.run_at(minutes=10), [1])

    def test_notification_closes_audio(self):
        self.edit(add="提醒", alarm="0900")
        self.run_at()
        notice = Mock()
        notice.poll.side_effect = [None, 0, 0]
        notice.communicate.return_value = (b'{"activationType":"closed"}', None)
        with (
            patch("alarms.notify", return_value=notice),
            patch("alarms.subprocess.Popen") as sound,
            patch("alarms.time.sleep"),
        ):
            sound.return_value.poll.return_value = None
            alarms.ring(*self.deliver.call_args.args)
            sound.return_value.terminate.assert_called_once()
