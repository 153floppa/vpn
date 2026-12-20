import json
import unittest
from unittest.mock import patch

from scripts.release import config_reader, happ_header
from scripts.siteconfig import CONFIG, render


class LayoutTests(unittest.TestCase):
    def test_signed_tree_layouts(self):
        for entries, path in [
            (b"xray.json", "xray.json"),
            (b"config\nxray.json", "config/xray.json"),
        ]:
            with (
                self.subTest(path=path),
                patch("scripts.release.run", side_effect=[entries, b"{{NAME}}"]) as run,
            ):
                read = config_reader(("git",), "revision", {"NAME": "demo"})
                self.assertEqual(read("xray.json"), b"demo")
                run.assert_called_with("git", "show", "revision:" + path)
                with self.assertRaises(ValueError):
                    read("../local.json")

    def test_templates(self):
        values = {
            "HAPP_ROUTING": happ_header((CONFIG / "happ.json").read_bytes()),
            "SERVER_NAME": "example.org",
            "ALT_NAME": "example.net",
            "EXIT_IP": "192.0.2.1",
        }
        for name in ("xray.json", "relay.json", "Caddyfile"):
            data = (CONFIG / name).read_bytes()
            with self.assertRaises(ValueError):
                render(data, {})
            rendered = render(data, values)
            if name.endswith(".json"):
                self.assertIsInstance(json.loads(rendered), dict)
