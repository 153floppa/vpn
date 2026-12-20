import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bot import manager
from scripts.siteconfig import CONFIG


class SubscriptionTests(unittest.TestCase):
    def test_subscription(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(manager, "PROFILES", Path(folder)),
            patch.object(manager, "link", return_value="vless://test#Main"),
        ):
            site = {"SERVER_NAME": "example.org"}
            client = {"id": "example"}
            url = manager.publish(site, {}, client)
            path = manager.profile_path(client)
            self.assertEqual(url, f"https://example.org/s/{path.name}")
            self.assertRegex(path.name, r"^[0-9a-f]{64}$")
            self.assertEqual(base64.b64decode(path.read_bytes()), b"vless://test#Main")
            self.assertEqual(path.stat().st_mode & 0o777, 0o640)
            self.assertEqual(manager.publish(site, {}, client), url)
            self.assertNotEqual(path, manager.profile_path({"id": "another"}))

    def test_metadata(self):
        text = (CONFIG / "Caddyfile").read_text()
        self.assertIn("Profile-Title Dmitr_kalita", text)
        self.assertIn("Profile-Web-Page-Url https://github.com/153floppa/vpn", text)
        self.assertIn("private, no-store", text)
