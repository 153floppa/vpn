"""Route synthetic requests into two loopback responders with the supplied Xray data."""

import argparse
import json
import os
import subprocess
import threading
import time
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from siteconfig import CONFIG


class Responder(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(self.server.label.encode())

    def log_message(self, *args):
        pass


def check(assets):
    profile = json.loads((CONFIG / "happ.json").read_bytes())
    with ExitStack() as stack:
        outbounds = []
        for tag in ("vpn", "direct"):
            server = stack.enter_context(
                ThreadingHTTPServer(("127.0.0.1", 0), Responder)
            )
            server.label = tag
            threading.Thread(target=server.serve_forever, daemon=True).start()
            stack.callback(server.shutdown)
            outbounds.append(
                {
                    "protocol": "freedom",
                    "tag": tag,
                    "settings": {"redirect": f"127.0.0.1:{server.server_port}"},
                }
            )
        cfg = {
            "log": {"loglevel": "warning"},
            "dns": {
                "hosts": {
                    "outside.example": "1.1.1.1",
                    "cdn.example": "77.88.8.8",
                    "tbank.ru": "1.1.1.1",
                    "music.yandex.ru": "1.1.1.1",
                    "example.su": "1.1.1.1",
                    "xn--e1afmkfd.xn--p1ai": "1.1.1.1",
                    "music.yandex.com": "1.1.1.1",
                    "tbank-online.com": "1.1.1.1",
                    "api.yandex.net": "1.1.1.1",
                    "tbank.ru.example": "1.1.1.1",
                },
                "servers": ["127.0.0.1"],
            },
            "inbounds": [{"listen": "127.0.0.1", "port": 18979, "protocol": "socks"}],
            "outbounds": outbounds,
            "routing": {
                "domainStrategy": profile["DomainStrategy"],
                "rules": [
                    {
                        "type": "field",
                        "domain": profile["DirectSites"],
                        "outboundTag": "direct",
                    },
                    {
                        "type": "field",
                        "ip": profile["DirectIp"],
                        "outboundTag": "direct",
                    },
                ],
            },
        }
        proc = subprocess.Popen(
            ["xray", "run", "-c", "stdin:"],
            stdin=subprocess.PIPE,
            env=dict(os.environ, XRAY_LOCATION_ASSET=str(assets.resolve())),
        )
        try:
            proc.stdin.write(json.dumps(cfg).encode())
            proc.stdin.close()
            time.sleep(0.8)
            if proc.poll() is not None:
                raise RuntimeError("Xray failed to start")
            cases = {
                "direct": [
                    "music.yandex.ru",
                    "tbank.ru",
                    "example.su",
                    "xn--e1afmkfd.xn--p1ai",
                    "music.yandex.com",
                    "tbank-online.com",
                    "api.yandex.net",
                    "77.88.8.8",
                    "cdn.example",
                ],
                "vpn": ["1.1.1.1", "outside.example", "tbank.ru.example"],
            }
            for tag, hosts in cases.items():
                for host in hosts:
                    result = subprocess.check_output(
                        [
                            "curl",
                            "-q",
                            "--noproxy",
                            "",
                            "-fsS",
                            "-m",
                            "4",
                            "-x",
                            "socks5h://127.0.0.1:18979",
                            f"http://{host}/",
                        ],
                        text=True,
                    )
                    if result != tag:
                        raise RuntimeError(f"{host}: expected {tag}, got {result}")
                print(tag, len(hosts), "OK")
        finally:
            proc.terminate()
            proc.wait(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "assets", type=Path, help="Directory with geoip.dat and geosite.dat"
    )
    check(parser.parse_args().assets)
