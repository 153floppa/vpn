"""Local test-profile measurements. Credentials stay in memory and never enter argv."""

import argparse
import copy
import json
import os
import re
import socket
import subprocess
import time
from datetime import UTC, datetime
from getpass import getpass
from urllib.parse import urlsplit

from siteconfig import PROFILES, settings


def fetch(url, interface):
    site = settings()
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc != site["SERVER_NAME"]
        or not re.fullmatch(r"/s/[0-9a-f]{64}-test", parsed.path)
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Нужна ссылка тестового профиля")
    args = ["curl", "-q", "-fs", "--noproxy", "*", "-m", "8", "-A", "Happ", "-K", "-"]
    if interface:
        args.extend(
            [
                "--interface",
                interface,
                "--resolve",
                f"{parsed.netloc}:443:{site['ENTRY_IP']}",
            ]
        )
    result = subprocess.run(
        args,
        input=f'url = "https://{parsed.netloc}{parsed.path}"\n'.encode(),
        check=False,
        capture_output=True,
    )
    if result.returncode:
        raise RuntimeError(f"Загрузка подписки, код curl {result.returncode}")
    (profile,) = json.loads(result.stdout)
    if profile["remarks"] != "Тестовый":
        raise ValueError("Ожидался тестовый профиль")
    return profile


def probe(original, route, interface, repeats):
    p = copy.deepcopy(original)
    if route != "auto":
        p.pop("observatory")
        p["routing"].pop("balancers")
        for rule in p["routing"]["rules"]:
            if rule.pop("balancerTag", None):
                rule["outboundTag"] = route
    if interface:
        for out in p["outbounds"]:
            if out["tag"] in ("relay", "vpn"):
                out["streamSettings"].setdefault("sockopt", {})["interface"] = interface
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    p["inbounds"][0]["port"] = port
    p["inbounds"].append(
        {
            "listen": "127.0.0.1",
            "port": port,
            "protocol": "dokodemo-door",
            "settings": {"network": "udp", "address": "8.8.8.8", "port": 53},
        }
    )
    with subprocess.Popen(
        ["xray", "run", "-c", "stdin:"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=dict(os.environ, XRAY_LOCATION_ASSET=str(PROFILES / "geo")),
    ) as proc:
        try:
            proc.stdin.write(json.dumps(p).encode())
            proc.stdin.close()
            time.sleep(1)
            if proc.poll() is not None:
                raise RuntimeError("Xray не запустился")
            start = time.monotonic()
            dns = subprocess.run(
                [
                    "dig",
                    "@127.0.0.1",
                    "-p",
                    str(port),
                    "+tries=1",
                    "+time=6",
                    "+short",
                    "example.org",
                    "A",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            print(
                json.dumps(
                    {
                        "utc": datetime.now(UTC).isoformat(),
                        "route": route,
                        "dns_ok": dns.returncode == 0
                        and bool(re.search(r"^\d+\.", dns.stdout, re.MULTILINE)),
                        "dns_ms": round(1000 * (time.monotonic() - start)),
                    }
                ),
                flush=True,
            )
            for i in range(repeats):
                if proc.poll() is not None:
                    raise RuntimeError("Xray остановлен")
                result = subprocess.run(
                    [
                        "curl",
                        "-q",
                        "--noproxy",
                        "",
                        "-s",
                        "-m",
                        "7",
                        "-x",
                        f"socks5h://127.0.0.1:{port}",
                        "-o",
                        os.devnull,
                        "-w",
                        "%{http_code} %{time_appconnect} %{time_starttransfer} %{time_total} %{size_download}",
                        "https://www.google.com/generate_204"
                        if i % 2 == 0
                        else "https://speed.cloudflare.com/__down?bytes=2500000",
                    ],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                fields = result.stdout.split()
                row = {
                    "utc": datetime.now(UTC).isoformat(),
                    "route": route,
                    "curl": result.returncode,
                    "probe": "204" if i % 2 == 0 else "download",
                }
                if len(fields) == 5:
                    row.update(
                        status=int(fields[0]),
                        tls_ms=round(float(fields[1]) * 1000),
                        first_byte_ms=round(float(fields[2]) * 1000),
                        total_ms=round(float(fields[3]) * 1000),
                        bytes=int(fields[4]),
                    )
                print(json.dumps(row), flush=True)
        finally:
            proc.terminate()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--interface")
    parser.add_argument("--repeats", type=int, choices=range(1, 11), default=4)
    args = parser.parse_args()
    profile = fetch(getpass("Ссылка тестовой подписки: "), args.interface)
    for route in ("auto", "backup", "vpn"):
        probe(profile, route, args.interface, args.repeats)
