import json
import os
import subprocess
import time
import urllib.parse as url

from siteconfig import PROFILES, settings

profiles = sorted(PROFILES.glob(os.getenv("PROFILE", "*.txt")))
if not profiles:
    raise SystemExit("Нет подходящих профилей")
for f in profiles:
    u = url.urlsplit(f.read_text().strip())
    q = dict(url.parse_qsl(u.query))
    stream = {
        "network": "tcp",
        "security": "reality",
        "realitySettings": {
            "serverName": q["sni"],
            "fingerprint": q["fp"],
            "publicKey": q["pbk"],
            "shortId": q["sid"],
        },
    }
    if os.getenv("TEST_INTERFACE"):
        stream["sockopt"] = {"interface": os.environ["TEST_INTERFACE"]}
    out = {
        "protocol": "vless",
        "settings": {
            "vnext": [
                {
                    "address": os.getenv("TEST_HOST", u.hostname),
                    "port": int(os.getenv("TEST_PORT", u.port)),
                    "users": [
                        {"id": u.username, "encryption": "none", "flow": q["flow"]}
                    ],
                }
            ]
        },
        "streamSettings": stream,
    }
    config = {
        "log": {"loglevel": "warning"},
        "inbounds": [{"protocol": "socks", "listen": "127.0.0.1", "port": 18976}],
        "outbounds": [out],
    }
    p = subprocess.Popen(
        ["xray", "run", "-c", "stdin:"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        p.stdin.write(json.dumps(config).encode())
        p.stdin.close()
        time.sleep(0.5)
        assert p.poll() is None
        ip = subprocess.check_output(
            [
                "curl",
                "--noproxy",
                "",
                "-fsS",
                "-m",
                "10",
                "-x",
                "socks5h://127.0.0.1:18976",
                "https://api.ipify.org",
            ],
            text=True,
        )
        print(f.stem, ip)
        assert ip == settings()["EXIT_IP"]
        if f.stem in ("Mac", "Files-Mac-04"):
            for site in [
                "https://example.com",
                "https://www.google.com/generate_204",
                "https://www.cloudflare.com/cdn-cgi/trace",
            ] * 3:
                subprocess.run(
                    [
                        "curl",
                        "--noproxy",
                        "",
                        "-fsS",
                        "-o",
                        "/dev/null",
                        "-w",
                        "%{http_code} %{time_total} " + site + "\n",
                        "-m",
                        "6",
                        "-x",
                        "socks5h://127.0.0.1:18976",
                        site,
                    ],
                    check=True,
                )
    finally:
        p.terminate()
        p.wait(timeout=3)
        if p.returncode:
            print(p.stdout.read().decode()[-1200:])
