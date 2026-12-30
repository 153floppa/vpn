import json
import unittest

from bot.manager import happ_profile
from scripts.entry_nginx import dual_stack

NAME = "files.example.org"
IP = "192.0.2.1"
NGINX = """
stream {
    map $ssl_preread_server_name $vpn_upstream {
        other.example.org caddy;
        default xray;
    }
    server {
        listen 443 reuseport;
        proxy_protocol on;
    }
}
"""


class EntryTests(unittest.TestCase):
    def test_shared_listener(self):
        updated = dual_stack(NGINX)
        self.assertEqual(updated, dual_stack(updated))
        self.assertIn("other.example.org caddy;", updated)
        self.assertIn("default xray;", updated)
        self.assertIn("listen 443 reuseport;", updated)
        self.assertIn("listen [::]:443 reuseport;", updated)

    def test_reject_conflict(self):
        with self.assertRaises(ValueError):
            dual_stack(NGINX + "listen [::]:443;")

    def test_single_profile(self):
        site = {
            "ENTRY_IP": IP, "ENTRY_V6": "2001:db8::1", "BACKUP_IP": "192.0.2.2",
            "BACKUP_HOST": "relay.example.org", "EXIT_IP": "192.0.2.3",
            "BACKUP_ID": "00000000-0000-4000-8000-000000000001",
        }
        uri = ("vless://test@entry.example.org:8443?sni=files.example.org"
               "&fp=chrome&flow=xtls-rprx-vision&pbk=test&sid=1234")
        profile, = json.loads(happ_profile(uri, site))
        self.assertEqual(profile["remarks"], "Основной")
        out = {o["tag"]: o for o in profile["outbounds"]}
        main = out["vpn"]["settings"]["vnext"][0]
        spare = out["backup"]["settings"]["vnext"][0]
        self.assertEqual(main["address"], "entry.example.org")
        self.assertEqual(spare, dict(main, address=site["EXIT_IP"], port=443))
        self.assertEqual(out["backup"]["streamSettings"]["sockopt"]["dialerProxy"], "relay")
        self.assertEqual(out["relay"]["settings"]["vnext"][0]["address"], site["BACKUP_IP"])
        self.assertEqual(out["relay"]["streamSettings"]["tlsSettings"]["serverName"], site["BACKUP_HOST"])
        self.assertEqual(profile["observatory"]["subjectSelector"], ["backup"])
        routing = profile["routing"]
        self.assertEqual(routing["domainStrategy"], "IPOnDemand")
        self.assertEqual(routing["rules"][-2]["ip"], ["geoip:ru"])
        self.assertEqual(routing["rules"][-1]["balancerTag"], "entry")
        self.assertEqual(routing["rules"][0]["balancerTag"], "entry")
        self.assertEqual(routing["balancers"][0]["fallbackTag"], "vpn")
