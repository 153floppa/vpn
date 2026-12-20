import base64
import json
import unittest
from unittest.mock import patch

from scripts.release import config_reader, happ_header
from scripts.siteconfig import CONFIG


class RoutingTests(unittest.TestCase):
    def test_single_subscription(self):
        raw = (CONFIG / "happ.json").read_bytes()
        with patch(
            "scripts.release.run",
            side_effect=[b"config", (CONFIG / "Caddyfile").read_bytes(), raw],
        ) as git:
            data = config_reader(("git",), "signed", {"SERVER_NAME": "example.org"})(
                "Caddyfile"
            )
            git.assert_called_with("git", "show", "signed:config/happ.json")
        (header,) = [
            line.strip()
            for line in data.decode().splitlines()
            if line.strip().startswith("Routing ")
        ]
        prefix = 'Routing "happ://routing/onadd/'
        self.assertTrue(header.startswith(prefix))
        decoded = json.loads(base64.b64decode(header[len(prefix) : -1], validate=True))
        self.assertEqual(decoded, json.loads(raw))
        self.assertEqual(decoded["Name"], "Умный VPN")
        self.assertEqual(decoded["DirectIp"], ["geoip:ru"])
        self.assertTrue(
            {
                "domain:ru",
                "domain:xn--p1ai",
                "domain:su",
                "geosite:category-ru",
                "domain:yandex.net",
            }
            <= set(decoded["DirectSites"])
        )

    def test_no_direct_default(self):
        rules = json.loads((CONFIG / "happ.json").read_bytes())
        for field, value in (
            ("GlobalProxy", "false"),
            ("DirectIp", ["0.0.0.0/0"]),
            ("DomainStrategy", "AsIs"),
        ):
            with self.assertRaises(ValueError):
                happ_header(json.dumps({**rules, field: value}))
