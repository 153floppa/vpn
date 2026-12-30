import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import unquote

from bot import diagnostics as diag
from bot import manager, telegram

SITE = {
    "UNIT_NAME": "dummy",
    "SERVER_NAME": "files.example.org",
    "ENTRY_IP": "192.0.2.1",
    "ENTRY_V6": "2001:db8::1",
    "BACKUP_IP": "192.0.2.2",
    "EXIT_IP": "192.0.2.3",
    "BACKUP_HOST": "b.example.org",
    "BACKUP_ID": "00000000-0000-4000-8000-000000000001",
}
URI = "vless://demo@entry.example.org:8443?type=tcp&flow=xtls-rprx-vision&sni=example.org&fp=chrome&pbk=test&sid=0012#Main"


class TestDiagnostics(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for mod, key, val in [
            (diag, "ROOT", root / "diag"),
            (manager, "PROFILES", root),
            (manager, "TOTALS", root / "totals"),
            (manager, "run", Mock()),
            (manager, "link", Mock(return_value=URI)),
        ]:
            ctx = patch.object(mod, key, val)
            ctx.start()
            self.addCleanup(ctx.stop)
        manager.TOTALS.write_text('{"months":{}}')
        (root / "server.json").write_text(
            '{"inbounds":[{"tag":"entry","settings":{"clients":[]}}]}'
        )
        self.store = manager.Store(SITE, root)
        self.store.sync = Mock()
        self.normal = self.store.request({"op": "create", "name": "Home"})["key"]
        self.key = self.store.request({"op": "create_test", "name": "Phone"})["key"]
        self.client = self.store.clients[1]

    def test_pair_lifecycle(self):
        s = self.store
        self.assertEqual(len(s.clients), 3)
        relay = s.clients[2]
        snapshot = s.request({"op": "snapshot"})["keys"]
        self.assertEqual(len(snapshot), 2)
        self.assertNotIn("test", snapshot[0])
        self.assertEqual(snapshot[1]["second"], relay["email"])
        self.assertNotEqual(relay["id"], self.client["id"])
        with self.assertRaises(manager.Invalid):
            s.request({"op": "subscription", "key": manager.ref(relay)})
        with self.assertRaises(manager.Invalid):
            s.request({"op": "mark", "network": "wifi", "key": self.normal})
        s.request({"op": "rename", "key": self.key, "name": "Work"})
        self.assertTrue(s.name(self.client).startswith("Тестовый"))
        result = s.request({"op": "subscription", "key": self.key})
        self.assertTrue(result["uri"].endswith("-test"))
        path = manager.profile_path(self.client)
        (profile,) = json.loads(path.with_suffix(".json").read_bytes())
        self.assertEqual(profile["remarks"], "Тестовый")
        self.assertEqual(
            next(o for o in profile["outbounds"] if o["tag"] == "backup")["settings"][
                "vnext"
            ][0]["users"][0]["id"],
            relay["id"],
        )
        self.assertIn("Тестовый", unquote(base64.b64decode(path.read_bytes()).decode()))
        self.assertIn("MATCH,Тестовый", path.with_suffix(".yaml").read_text())
        mark = s.request({"op": "mark", "network": "mobile", "key": self.key})
        self.assertIn("Мобильная", telegram.diagnostic_report(mark))
        s.request({"op": "revoke", "key": self.key})
        self.assertFalse(diag.folder(self.client).exists())
        self.assertFalse(path.with_suffix(".json").exists())
        self.assertEqual(len(s.clients), 1)
        self.assertEqual(manager.ref(s.clients[0]), self.normal)

    def test_sampling(self):
        names = diag.counters(self.client)

        def run(*args):
            if args[0] == "systemctl":
                return b"A"
            return json.dumps(
                {
                    "stat": [
                        {"name": f"user>>>{name}>>>traffic>>>uplink", "value": i}
                        for i, name in enumerate([*names, "Home"], 1)
                    ]
                }
            )

        with patch("time.time", return_value=1000):
            diag.sample(self.store, run)
        (event,) = diag.read(self.client, 1000)
        self.assertEqual(event["bytes"], [1, 0, 2, 0])
        self.assertNotIn("Home", json.dumps(event))
        self.assertEqual(len(list(diag.ROOT.iterdir())), 1)
        diag.purge(self.client, diag.RETENTION + 3601)
        self.assertFalse(list(diag.folder(self.client).iterdir()))

    def test_gaps_reset(self):
        events = [
            {"t": t, "bytes": [u, 0, 0, d], "load": 0.3, "instance": i}
            for t, u, d, i in [
                (1, 0, 0, "a"),
                (16, 1, 0, "a"),
                (31, 1, 300, "a"),
                (101, 9, 400, "a"),
                (116, 0, 0, "b"),
            ]
        ]
        data = diag.summary(events)
        self.assertEqual((data["gaps"], data["resets"], data["one_way"]), (1, 1, 1))
        self.assertEqual(data["routes"][1]["down"], 300)
        self.assertEqual(data["routes"][0]["up"], 1)

    @patch("bot.telegram.manager")
    def test_owner_ui(self, call):
        b = telegram.Bot(42, "mock")
        b.api = Mock()
        msg = {
            "chat": {"type": "private", "id": 42},
            "from": {"id": 42},
            "message_id": 1,
        }
        b.handle({"message": dict(msg, text="/test")})
        call.side_effect = [{"key": self.key}, self.store.request({"op": "snapshot"})]
        b.handle({"message": dict(msg, text="Phone")})
        self.assertEqual(call.call_args_list[0].args, ("create_test",))
        self.assertIn("Диагностика", str(b.api.call_args))
        self.assertIn("Сейчас сбой", str(b.api.call_args))
        call.reset_mock()
        b.handle({"message": dict(msg, text="/test", **{"from": {"id": 4}})})
        self.assertIsNone(b.pending)
