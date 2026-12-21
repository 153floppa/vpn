"""Check one short-lived subscription without printing its URL or credentials."""

import argparse
import base64
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from email.parser import BytesParser
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from check_happ import check_profile
from release import happ_header
from siteconfig import CONFIG, PROFILES, settings

REMOTE = """cd /opt/vpn-bot && runuser -u vpn-bot -- python3 -c 'import json,sys,telegram; print(json.dumps(telegram.manager(**json.load(sys.stdin))))'"""


def request(host, op, **args):
    raw = subprocess.check_output(
        ["ssh", "-o", "BatchMode=yes", "--", host, REMOTE],
        input=json.dumps({"op": op, **args}).encode(),
        timeout=50,
    )
    return json.loads(raw)


def fetch(path, expected, agent="Happ"):
    start = time.monotonic()
    url = f"https://{settings()['SERVER_NAME']}{path}"
    raw = subprocess.check_output(
        [
            "curl",
            "-q",
            "--noproxy",
            "*",
            "--max-time",
            "12",
            "--max-filesize",
            "16384",
            "-A",
            agent,
            "-si",
            "-K",
            "-",
        ],
        input=f'url = "{url}"\n'.encode(),
    )
    status, _, data = raw.partition(b"\r\n")
    if int(status.split()[1]) != expected:
        raise RuntimeError(f"Expected HTTP {expected}")
    headers, _, body = data.partition(b"\r\n\r\n")
    if expected == 200:
        print(agent, len(body), "bytes", round((time.monotonic() - start) * 1000), "ms")
    return BytesParser().parsebytes(headers), body


def check(host, failures=False):
    site = settings()
    addresses = {
        ip_address(info[4][0])
        for info in socket.getaddrinfo(
            site["ENTRY_HOST"], 8443, type=socket.SOCK_STREAM
        )
    }
    if addresses != {ip_address(site["ENTRY_IP"]), ip_address(site["ENTRY_V6"])}:
        raise ValueError("Check entry A and AAAA records before testing")
    PROFILES.mkdir(mode=0o700, exist_ok=True)
    key = request(host, "create", name="QA-" + secrets.token_hex(6))["key"]
    try:
        url = urlsplit(request(host, "subscription", key=key)["uri"])
        if (
            url.scheme != "https"
            or url.netloc != settings()["SERVER_NAME"]
            or not re.fullmatch(r"/s/[a-f0-9]{64}", url.path)
        ):
            raise ValueError("Invalid subscription URL")
        meta, payload = fetch(url.path, 200)
        if meta.get_content_type() != "application/json" or meta.get("Routing"):
            raise ValueError("Invalid Happ format")
        (config,) = json.loads(payload)
        if config["dns"]["hosts"].get("full:" + site["ENTRY_HOST"]) != [
            site["ENTRY_IP"],
            site["ENTRY_V6"],
        ]:
            raise ValueError("Invalid entry fallback")
        check_profile(payload, failures)
        headers, body = fetch(url.path + "?format=vless", 200)
        if (
            headers.get("Routing") != happ_header((CONFIG / "happ.json").read_bytes())
            or headers.get("Profile-Title") != "Dmitr_kalita"
            or headers.get("Profile-Web-Page-Url") != "https://github.com/153floppa/vpn"
        ):
            raise ValueError("Unexpected Happ metadata")
        content = base64.b64decode(body, validate=True).decode().strip()
        profile = urlsplit(content)
        if (
            len(content.splitlines()) != 1
            or profile.scheme != "vless"
            or profile.hostname != settings()["ENTRY_HOST"]
        ):
            raise ValueError("Expected one domain profile")
        for agent in (
            "HiddifyNext/2",
            "Karing/1",
            "Clash-Verge/2",
            "FlClash/1",
            "ClashMetaForAndroid/2",
            "mihomo",
        ):
            path = url.path if agent != "mihomo" else url.path + "?format=clash"
            meta, payload = fetch(path, 200, agent if agent != "mihomo" else "Custom")
            if meta.get("Routing") or "no-store" not in meta.get("Cache-Control", ""):
                raise ValueError("Unexpected client headers")
            if agent.startswith("Hiddify"):
                if payload != body:
                    raise ValueError("Unexpected Hiddify subscription")
            elif (
                profile.hostname.encode() not in payload
                or profile.username.encode() not in payload
                or not payload.endswith("MATCH,Основной\n".encode())
            ):
                raise ValueError("Unexpected YAML profile")
        fetch(url.path + ".yaml", 404)
        fetch(url.path + ".json", 404)
        with tempfile.NamedTemporaryFile(dir=PROFILES, suffix=".tmp", mode="w") as f:
            f.write(content)
            f.flush()
            env = dict(os.environ, PROFILE=Path(f.name).name)
            for variable in ("TEST_HOST", "TEST_PORT"):
                env.pop(variable, None)
            subprocess.run(
                [sys.executable, Path(__file__).with_name("check.py")],
                env=env,
                stdout=subprocess.DEVNULL,
                check=True,
            )
    finally:
        request(host, "revoke", key=key)
    fetch(url.path, 404)
    fetch(url.path, 404, "Karing")
    fetch(url.path, 404, "Hiddify")
    print("Subscription, connection and revocation verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", help="SSH alias of the exit node")
    parser.add_argument(
        "--failures",
        action="store_true",
        help="Simulate DNS and single-stack failures on a dual-stack test network",
    )
    args = parser.parse_args()
    check(args.host, args.failures)
