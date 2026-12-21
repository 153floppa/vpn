import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bot import manager
from scripts.siteconfig import CONFIG

URI = (
    "vless://test@[2001:db8::1]:8443?type=tcp&flow=xtls-rprx-vision&sni=example.org&fp=chrome&pbk="
    + "A" * 43
    + "&sid=0012#Main"
)


class SubscriptionTests(unittest.TestCase):
    def test_subscription(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(manager, "PROFILES", Path(folder)),
            patch.object(manager, "link", return_value=URI),
        ):
            site = {
                "SERVER_NAME": "example.org",
                "ENTRY_IP": "192.0.2.1",
                "ENTRY_V6": "2001:db8::1",
            }
            client = {"id": "example"}
            url = manager.publish(site, {}, client)
            path = manager.profile_path(client)
            self.assertEqual(url, f"https://example.org/s/{path.name}")
            self.assertRegex(path.name, r"^[0-9a-f]{64}$")
            self.assertEqual(base64.b64decode(path.read_bytes()), URI.encode())
            full = path.with_suffix(".json")
            self.assertEqual(full.stat().st_mode & 0o777, 0o640)
            (profile,) = json.loads(full.read_bytes())
            self.assertEqual(profile["remarks"], "Основной")
            self.assertEqual(
                profile["dns"]["servers"][0]["address"], "https://8.8.8.8/dns-query"
            )
            self.assertEqual(
                profile["dns"]["servers"][1]["address"], "https://1.1.1.1/dns-query"
            )
            self.assertEqual(profile["routing"]["rules"][0]["outboundTag"], "vpn")
            self.assertEqual(profile["routing"]["rules"][-1]["ip"], ["geoip:ru"])
            self.assertEqual(profile["outbounds"][0]["protocol"], "vless")
            self.assertEqual(
                profile["outbounds"][0]["streamSettings"]["sockopt"]["domainStrategy"],
                "ForceIP",
            )
            yaml = path.with_suffix(".yaml")
            self.assertEqual(yaml.stat().st_mode & 0o777, 0o640)
            data = yaml.read_text()
            self.assertIn('"short-id": "0012"', data)
            self.assertIn('"server": "2001:db8::1"', data)
            self.assertIn("DOMAIN-SUFFIX,ru,DIRECT", data)
            self.assertTrue(data.endswith("GEOIP,ru,DIRECT\n  - MATCH,Основной\n"))
            self.assertEqual(path.stat().st_mode & 0o777, 0o640)
            self.assertEqual(manager.publish(site, {}, client), url)
            self.assertNotEqual(path, manager.profile_path({"id": "another"}))

    def test_domain_profile(self):
        domain = URI.replace("[2001:db8::1]", "entry.example.org")
        data = manager.clash_profile(domain).decode()
        self.assertIn('"server": "entry.example.org"', data)
        self.assertIn('"servername": "example.org"', data)

    def test_metadata(self):
        text = (CONFIG / "Caddyfile").read_text()
        self.assertIn("Profile-Title Dmitr_kalita", text)
        self.assertIn("Profile-Web-Page-Url https://github.com/153floppa/vpn", text)
        self.assertIn("private, no-store", text)
