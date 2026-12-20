"""Check one short-lived subscription without printing its URL or credentials."""

import argparse
import base64
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from email.parser import BytesParser
from pathlib import Path
from urllib.parse import urlsplit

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


def fetch(path, expected):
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
    return BytesParser().parsebytes(headers), body


def check(host):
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
        headers, body = fetch(url.path, 200)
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
            or profile.hostname != settings()["ENTRY_V6"]
        ):
            raise ValueError("Expected one IPv6 profile")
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
    print("Subscription, connection and revocation verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", help="SSH alias of the exit node")
    check(parser.parse_args().host)
