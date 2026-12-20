"""Installed locally on each node. Never execute code from the fetched tree."""

import base64
import fcntl
import ipaddress
import json
import os
import re
import subprocess
import time
from pathlib import Path

if __package__:
    from .siteconfig import render, settings
else:
    from siteconfig import render, settings


def happ_header(raw):
    profile = json.loads(raw)
    if (
        profile.get("GlobalProxy") != "true"
        or profile.get("DomainStrategy") != "IPIfNonMatch"
        or profile.get("DirectIp") != ["geoip:ru"]
        or not profile.get("DirectSites")
    ):
        raise ValueError("Invalid smart routing defaults")
    payload = json.dumps(profile, ensure_ascii=False, separators=(",", ":")).encode()
    return "happ://routing/onadd/" + base64.b64encode(payload).decode("ascii")


def config_reader(git, revision, values):
    # Select one layout per signed revision. Never mix old and new files.
    entries = run(*git, "ls-tree", "--name-only", revision).splitlines()
    prefix = "config/" if b"config" in entries else ""

    def read(name):
        if name not in ("xray.json", "relay.json", "Caddyfile"):
            raise ValueError("Unexpected configuration file")
        data = run(*git, "show", f"{revision}:{prefix}{name}")
        if name == "Caddyfile" and b"{{HAPP_ROUTING}}" in data:
            routing = run(*git, "show", f"{revision}:{prefix}happ.json")
            values_with_routing = {**values, "HAPP_ROUTING": happ_header(routing)}
            return render(data, values_with_routing)
        return render(data, values)

    return read


def run(*args):
    return subprocess.check_output(args)


def write(path, data, mode=0o600):
    tmp = path.with_name(path.name + ".vpn-new")
    tmp.write_bytes(data)
    tmp.chmod(mode)
    tmp.replace(path)


def merge(template, live):
    (inbound,) = template["inbounds"]
    (current,) = live["inbounds"]
    if (
        inbound["protocol"] != "vless"
        or inbound["streamSettings"]["security"] != "reality"
    ):
        raise ValueError("Expected VLESS REALITY")
    inbound["settings"]["clients"] = current["settings"]["clients"]
    for key in ("privateKey", "shortIds"):
        inbound["streamSettings"]["realitySettings"][key] = current["streamSettings"][
            "realitySettings"
        ][key]
    return template


def relay(text, settings, site):
    host, port = settings["upstream"].split(":")
    minutes = settings["timeout_minutes"]
    if (
        not ipaddress.IPv4Address(host).is_global
        or port != "443"
        or type(minutes) != int
        or not 1 <= minutes <= 120
    ):
        raise ValueError("Unexpected relay settings")
    # Keep PROXY for the other applications sharing the TLS listener.
    # This loopback listener consumes the header before forwarding.
    endpoint = settings["upstream"]
    block = (
        f"    server {{ listen 8443; listen [::]:8443; proxy_pass {endpoint}; "
        f"proxy_timeout {minutes}m; access_log off; error_log /dev/null; }}"
        "\n    server { listen 127.0.0.1:18443 proxy_protocol; "
        f"proxy_pass {endpoint}; proxy_timeout {minutes}m; access_log off; error_log /dev/null; }}"
    )
    text, count = re.subn(
        r"^    server \{ listen 8443; listen \[::\]:8443; proxy_pass [\d.]+:443;[^\n]*"
        r"(?:\n    server \{ listen 127\.0\.0\.1:18443 proxy_protocol;[^\n]*)?",
        block,
        text,
        flags=re.MULTILINE,
    )
    if count != 1:
        raise ValueError("Unexpected nginx layout")
    for key in ("SERVER_NAME", "ALT_NAME"):
        text, count = re.subn(
            r"^( +" + re.escape(site[key]) + r" )([\d.]+:443|127\.0\.0\.1:18443);$",
            lambda m: m[1] + "127.0.0.1:18443;",
            text,
            flags=re.MULTILINE,
        )
        if count != 1:
            raise ValueError("Missing relay entry")
    return text


def health(role, site):
    if role == "de":
        run(
            "systemctl", "is-active", f"{site['UNIT_NAME']}", f"{site['UNIT_NAME']}-web"
        )
        run(
            "curl",
            "-sS",
            "--max-time",
            "5",
            "--resolve",
            f"{site['SERVER_NAME']}:9443:127.0.0.1",
            f"https://{site['SERVER_NAME']}:9443/",
        )
    else:
        run("systemctl", "is-active", "nginx")
        run(
            "curl",
            "-sS",
            "--max-time",
            "5",
            "--resolve",
            f"{site['SERVER_NAME']}:8443:127.0.0.1",
            f"https://{site['SERVER_NAME']}:8443/",
        )
        run(
            "curl",
            "-fsS",
            "--max-time",
            "5",
            "--resolve",
            f"{site['CHECK_NAME']}:443:127.0.0.1",
            f"https://{site['CHECK_NAME']}/health",
        )


def apply(role, read, site):
    changes = {}
    if role == "de":
        path = Path(f"/root/{site['UNIT_NAME']}/server.json")
        live = json.loads(path.read_bytes())
        config = merge(json.loads(read("xray.json")), live)
        candidate = Path("candidate.json")
        write(candidate, json.dumps(config, indent=2).encode())
        run(
            f"/opt/{site['UNIT_NAME']}/xray",
            "run",
            "-test",
            "-c",
            str(candidate.absolute()),
        )
        if config != live:
            changes[path] = (candidate.read_bytes(), f"{site['UNIT_NAME']}")
        web = Path(f"/opt/{site['UNIT_NAME']}/Caddyfile")
        data = read("Caddyfile")
        write(Path("Caddyfile"), data)
        run(
            f"/opt/{site['UNIT_NAME']}/caddy",
            "validate",
            "--config",
            str(Path("Caddyfile").absolute()),
        )
        if web.read_bytes() != data:
            changes[web] = (data, f"{site['UNIT_NAME']}-web")
    elif role == "ru":
        path = Path("/etc/nginx/nginx.conf")
        data = relay(path.read_text(), json.loads(read("relay.json")), site).encode()
        write(Path("candidate.conf"), data)
        run("nginx", "-t", "-c", str(Path("candidate.conf").absolute()))
        if data != path.read_bytes():
            changes[path] = (data, "nginx")
    else:
        raise ValueError(role)
    backups = {}
    action = "reload" if role == "ru" else "restart"
    try:
        for path, (data, unit) in changes.items():
            backups[path] = (path.read_bytes(), path.stat().st_mode & 0o777)
            write(Path(unit + ".previous"), backups[path][0])
            write(path, data, backups[path][1])
            run("systemctl", action, unit)
        if changes:
            time.sleep(3)
        for attempt in range(6):
            try:
                health(role, site)
                break
            except subprocess.CalledProcessError:
                if attempt == 5:
                    raise
                time.sleep(2)
    except Exception:
        for path, old in backups.items():
            write(path, *old)
        if backups:
            run("systemctl", action, *(changes[p][1] for p in backups))
        raise
    print("Changed:", [v[1] for v in changes.values()])


if __name__ == "__main__":
    os.umask(0o077)
    site = settings()
    role = Path("role").read_text().strip()
    if not Path("repo").exists():
        run("git", "init", "--bare", "repo")
    git = ("git", "--git-dir=repo")
    run(
        *git,
        "fetch",
        "--no-tags",
        f"{site['REPOSITORY']}",
        "refs/heads/main:refs/heads/main",
    )
    sha = run(*git, "rev-parse", "refs/heads/main").strip()
    if not Path("version").exists() or Path("version").read_bytes() != sha:
        run(
            *git,
            "-c",
            "gpg.ssh.allowedSignersFile=/var/lib/vpn-release/signers",
            "verify-commit",
            sha.decode(),
        )
        with Path("/var/lib/vpn-release/config.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            apply(role, config_reader(git, sha.decode(), site), site)
        write(Path("version"), sha)
    print(role, sha.decode())
