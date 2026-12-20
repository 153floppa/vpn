import unittest
from unittest.mock import Mock, patch

from bot.manager import Invalid, label, ref
from bot.telegram import Bot, Notice, allowed, report


class BotTests(unittest.TestCase):
    def setUp(self):
        self.bot = Bot(99, "test")
        self.bot.api = Mock()
        self.msg = {
            "chat": {"id": 99, "type": "private"},
            "from": {"id": 99},
            "message_id": 7,
        }
        self.entry = {"key": "a", "name": "A", "counter": "a"}

    def callback(self, data, uid=99):
        return {
            "callback_query": {
                "id": "1",
                "message": self.msg,
                "from": {"id": uid},
                "data": data,
            }
        }

    def test_owner(self):
        self.assertTrue(allowed({"message": self.msg}, 99))
        self.assertFalse(allowed(self.callback("list:0", 1), 99))
        with patch("bot.telegram.manager") as store:
            self.bot.handle(self.callback("v6:a", 1))
            self.msg["chat"]["type"] = "group"
            self.bot.handle(self.callback("list:0"))
            self.bot.api.assert_not_called()
            store.assert_not_called()

    @patch("bot.telegram.manager")
    def test_confirm_once(self, store):
        store.return_value = {"keys": [self.entry]}
        self.bot.handle(self.callback("ask:a"))
        token = self.bot.confirm[0]
        self.bot.handle(self.callback("yes:" + token))
        store.assert_called_with("revoke", key="a")
        with self.assertRaises(Notice):
            self.bot.handle(self.callback("yes:" + token))
        self.assertEqual(store.call_count, 2)

    @patch("bot.telegram.manager")
    def test_create(self, store):
        store.side_effect = [{"key": "a"}, {"keys": [self.entry], "months": {}}]
        self.bot.handle(self.callback("new"))
        self.bot.handle({"message": dict(self.msg, text="A")})
        self.assertEqual(store.call_args_list[0].args, ("create",))
        self.assertIsNone(self.bot.pending)

    def test_usage(self):
        data = {"2026-01": {"a": {"uplink": 3, "downlink": 7}, "old": {"uplink": 15}}}
        self.assertIn("25 Б", report(data))
        self.assertIn("10 Б", report(data, "a"))
        self.assertNotIn("old", report(data))

    def test_names(self):
        self.assertEqual(label("  Дом   2 "), "Дом 2")
        for s in ["", "x" * 41, "a\u202e"]:
            with self.assertRaises(Invalid):
                label(s)
        self.assertNotEqual(ref({"id": "1"}), ref({"id": "2"}))
