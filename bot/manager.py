"""One local, socket-activated request. No Telegram credentials or network listener."""

import base64
import copy
import fcntl
import hashlib
import ipaddress
import json
import os
import subprocess
import sys
import tempfile
import time
import unicodedata
import uuid
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

if __package__:
    from . import diagnostics as diag
else:
    # Python -I excludes the root-owned installation directory.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import diagnostics as diag

LOCK = Path("/var/lib/vpn-release/config.lock")
TOTALS = Path("/var/lib/vpn-usage/totals.json")
SITE = Path("/usr/local/sbin/local.json")


class Invalid(Exception):
    pass


def label(value):
    name = " ".join(unicodedata.normalize("NFC", value).split())
    if not 1 <= len(name) <= 40 or any(
        unicodedata.category(c) in ("Cf", "Cc", "Cs") for c in name
    ):
        raise Invalid("Введите название от 1 до 40 символов без скрытых знаков.")
    return name


def ref(client):
    return hashlib.sha256(client["id"].encode()).hexdigest()[:20]


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def run(*args):
    return subprocess.check_output(args, stderr=subprocess.DEVNULL, timeout=10)


def link(site, inbound, client):
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    reality = inbound["streamSettings"]["realitySettings"]
    private = X25519PrivateKey.from_private_bytes(
        base64.urlsafe_b64decode(reality["privateKey"] + "==")
    )
    public = (
        base64.urlsafe_b64encode(
            private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        )
        .decode()
        .rstrip("=")
    )
    host = site["ENTRY_HOST"]
    return (
        f"vless://{client['id']}@{host}:8443?encryption=none&security=reality&type=tcp"
        f"&sni={site['SERVER_NAME']}&fp=chrome&pbk={public}&sid={reality['shortIds'][0]}"
        f"&flow={client['flow']}#{quote('Основной', safe='')}"
    )


PROFILES = Path("/var/lib/vpn-profiles")


def profile_path(client):
    token = hashlib.sha256(("happ:v1:" + client["id"]).encode()).hexdigest()
    return PROFILES / (token + ("-test" if diag.is_test(client) else ""))


def routing_policy():
    config = Path(__file__).with_name("happ.json")
    if not config.exists():
        config = Path(__file__).resolve().parents[1] / "config/happ.json"
    return json.loads(config.read_bytes())


def happ_profile(uri, site):
    endpoint = urlsplit(uri)
    q = parse_qs(endpoint.query)
    policy = routing_policy()
    # Resolve the VPN endpoint locally, before encrypted DNS can use the tunnel.
    dns = {
        "hosts": {"full:" + endpoint.hostname: [site["ENTRY_IP"], site["ENTRY_V6"]]},
        "servers": [
            {"address": "https://8.8.8.8/dns-query", "timeoutMs": 2000},
            {"address": "https://1.1.1.1/dns-query", "timeoutMs": 3000},
        ],
        "tag": "resolver",
    }
    vpn = {
        "tag": "vpn",
        "protocol": "vless",
        "settings": {
            "vnext": [
                {
                    "address": endpoint.hostname,
                    "port": endpoint.port,
                    "users": [
                        {
                            "id": endpoint.username,
                            "encryption": "none",
                            "flow": q["flow"][0],
                        }
                    ],
                }
            ]
        },
        "streamSettings": {
            "network": "tcp",
            "security": "reality",
            "realitySettings": {
                "serverName": q["sni"][0],
                "fingerprint": q["fp"][0],
                "publicKey": q["pbk"][0],
                "shortId": q["sid"][0],
            },
            "sockopt": {
                "domainStrategy": "ForceIP",
                "happyEyeballs": {
                    "tryDelayMs": 250,
                    "prioritizeIPv6": True,
                    "interleave": 1,
                    "maxConcurrentTry": 2,
                },
            },
        },
    }
    rules = [
        {"type": "field", "inboundTag": ["resolver"], "outboundTag": "vpn"},
        {"type": "field", "port": 53, "network": "tcp,udp", "outboundTag": "dns-out"},
        {"type": "field", "domain": policy["DirectSites"], "outboundTag": "direct"},
        {"type": "field", "ip": policy["DirectIp"], "outboundTag": "direct"},
    ]
    profile = {
        "remarks": "Основной",
        "log": {"loglevel": "none"},
        "dns": dns,
        "inbounds": [
            {
                "tag": "socks",
                "listen": "127.0.0.1",
                "port": 10808,
                "protocol": "socks",
                "settings": {"udp": True, "auth": "noauth"},
                "sniffing": {
                    "enabled": True,
                    "destOverride": ["http", "tls", "quic"],
                    "routeOnly": True,
                },
            }
        ],
        "outbounds": [
            vpn,
            {
                "tag": "direct",
                "protocol": "freedom",
                "settings": {"domainStrategy": "UseIP"},
            },
            {"tag": "dns-out", "protocol": "dns", "settings": {"nonIPQuery": "drop"}},
        ],
        "routing": {"domainStrategy": policy["DomainStrategy"], "rules": rules},
    }
    if site.get("BACKUP_IP"):
        address = str(ipaddress.IPv4Address(site["BACKUP_IP"]))
        if address == site["ENTRY_IP"]:
            raise ValueError("Backup must use a separate address")
        backup = copy.deepcopy(vpn)
        backup["tag"] = "backup"
        backup["settings"]["vnext"][0].update(address=site["EXIT_IP"], port=443)
        backup["streamSettings"]["sockopt"] = {"dialerProxy": "relay"}
        relay = {
            "tag": "relay",
            "protocol": "vless",
            "settings": {
                "vnext": [
                    {
                        "address": address,
                        "port": 443,
                        "users": [
                            {
                                "id": str(uuid.UUID(site["BACKUP_ID"])),
                                "encryption": "none",
                            }
                        ],
                    }
                ]
            },
            "streamSettings": {
                "network": "grpc",
                "grpcSettings": {"serviceName": "relay"},
                "security": "tls",
                "tlsSettings": {"serverName": site["BACKUP_HOST"], "alpn": ["h2"]},
            },
        }
        profile["outbounds"].extend([backup, relay])
        # A catch-all rule would skip GeoIP with IPIfNonMatch.
        profile["routing"]["domainStrategy"] = "IPOnDemand"
        rules[0] = {"type": "field", "inboundTag": ["resolver"], "balancerTag": "entry"}
        rules.append({"type": "field", "network": "tcp,udp", "balancerTag": "entry"})
        profile["routing"]["balancers"] = [
            {
                "tag": "entry",
                "selector": ["backup"],
                "fallbackTag": "vpn",
                "strategy": {"type": "leastPing"},
            }
        ]
        profile["observatory"] = {
            "subjectSelector": ["backup"],
            "probeURL": "https://www.gstatic.com/generate_204",
            "probeInterval": "30s",
        }
    return json.dumps([profile], ensure_ascii=False, separators=(",", ":")).encode()


def clash_profile(uri):
    endpoint = urlsplit(uri)
    params = parse_qs(endpoint.query)
    policy = routing_policy()
    proxy = {
        "name": "Основной",
        "type": "vless",
        "server": endpoint.hostname,
        "port": endpoint.port,
        "uuid": endpoint.username,
        "tls": True,
        "network": params["type"][0],
        "udp": True,
        "flow": params["flow"][0],
        "servername": params["sni"][0],
        "client-fingerprint": params["fp"][0],
        "reality-opts": {"public-key": params["pbk"][0], "short-id": params["sid"][0]},
    }
    rules = []
    kinds = {"domain": "DOMAIN-SUFFIX", "geosite": "GEOSITE", "geoip": "GEOIP"}
    for entry in policy["DirectSites"] + policy["DirectIp"]:
        kind, value = entry.split(":", 1)
        rules.append(f"{kinds[kind]},{value},DIRECT")
    rules.append("MATCH,Основной")
    # JSON values are valid YAML and preserve strings such as numeric short IDs.
    lines = [
        "mode: rule",
        "geodata-mode: true",
        "geox-url:",
        "  geoip: " + json.dumps(policy["Geoipurl"]),
        "  geosite: " + json.dumps(policy["Geositeurl"]),
        "proxies:",
        "  - " + json.dumps(proxy, ensure_ascii=False),
        "rules:",
    ]
    return ("\n".join(lines + ["  - " + rule for rule in rules]) + "\n").encode()


def write_profile(path, payload):
    with tempfile.NamedTemporaryFile(dir=PROFILES, delete=False) as tmp:
        tmp.write(payload)
        tmp.flush()
        os.fchmod(tmp.fileno(), 0o640)
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)


def publish(site, inbound, client, relay=None):
    path = profile_path(client)
    uri = link(site, inbound, client)
    payload = happ_profile(uri, site)
    yaml = clash_profile(uri)
    if diag.is_test(client):
        if not relay or relay["email"] != diag.counters(client)[1]:
            raise Invalid("Не найден второй маршрут тестового ключа.")
        (profile,) = json.loads(payload)
        profile["remarks"] = diag.TITLE
        route = next(o for o in profile["outbounds"] if o["tag"] == "backup")
        route["settings"]["vnext"][0]["users"][0]["id"] = relay["id"]
        payload = json.dumps(
            [profile], ensure_ascii=False, separators=(",", ":")
        ).encode()
        uri = uri.partition("#")[0] + "#" + quote(diag.TITLE)
        yaml = yaml.replace("Основной".encode(), diag.TITLE.encode())
    write_profile(path.with_suffix(".json"), payload)
    write_profile(path.with_suffix(".yaml"), yaml)
    write_profile(path, base64.b64encode(uri.encode()))
    return f"https://{site['SERVER_NAME']}/s/{path.name}"


class Store:
    def __init__(self, site, folder=None, api="127.0.0.1:10085"):
        self.site = site
        unit = site["UNIT_NAME"]
        self.binary = f"/opt/{unit}/xray"
        self.folder = folder or Path("/root") / unit
        self.path = self.folder / "server.json"
        self.names_file = self.folder / "key-names.json"
        self.names = (
            json.loads(self.names_file.read_bytes()) if self.names_file.exists() else {}
        )
        self.config = json.loads(self.path.read_bytes())
        (self.inbound,) = self.config["inbounds"]
        self.clients = self.inbound["settings"]["clients"]
        self.api = "--server=" + api
        self.tag = "-tag=" + self.inbound["tag"]

    def name(self, c):
        name = self.names.get(ref(c), c["email"])
        return f"{diag.TITLE} · {name}" if diag.is_test(c) else name

    def live(self):
        data = json.loads(run(self.binary, "api", "inbounduser", self.api, self.tag))
        return {
            u["email"]: u["account"]["id"]
            for u in data.get("users", [])
            if u.get("email")
        }

    def sync(self):
        desired = {c["email"]: c for c in self.clients}
        live = self.live()
        for email, uid in live.items():
            if desired.get(email, {}).get("id") != uid:
                run(self.binary, "api", "rmu", self.api, self.tag, email)
        missing = [c for c in self.clients if live.get(c["email"]) != c["id"]]
        if missing:
            with tempfile.NamedTemporaryFile(mode="w", suffix=".json") as f:
                json.dump(
                    {
                        "inbounds": [
                            {
                                "tag": self.inbound["tag"],
                                "protocol": "vless",
                                "port": self.inbound["port"],
                                "settings": {"decryption": "none", "clients": missing},
                            }
                        ]
                    },
                    f,
                )
                f.flush()
                run(self.binary, "api", "adu", self.api, f.name)
        if self.live() != {k: c["id"] for k, c in desired.items()}:
            raise RuntimeError("Xray state mismatch")

    def commit(self):
        old = json.loads(self.path.read_bytes())
        save(self.path, self.config)
        try:
            self.sync()
        except Exception:
            save(self.path, old)
            self.clients = old["inbounds"][0]["settings"]["clients"]
            self.sync()
            raise

    def request(self, r):
        op = r["op"]
        visible = [c for c in self.clients if not diag.is_relay(c)]
        client = next((c for c in visible if ref(c) == r.get("key")), None)
        relay = None
        if client and diag.is_test(client):
            relay = next(
                (c for c in self.clients if c["email"] == diag.counters(client)[1]),
                None,
            )
        if op in ("diagnostics", "mark"):
            if not client or not diag.is_test(client):
                raise Invalid("Диагностика доступна только для тестового ключа.")
            now = int(time.time())
            if op == "mark":
                network = r.get("network")
                if network not in diag.NETWORKS:
                    raise Invalid("Выберите сеть.")
                diag.append(client, {"t": now, "mark": network})
            return diag.summary(diag.read(client, now, hours=1))
        if op == "snapshot":
            self.sync()
            run("/usr/bin/python3", "/usr/local/sbin/usage.py", "--quiet")
            rows = json.loads(TOTALS.read_bytes())["months"]
            return {
                "keys": [
                    {
                        "key": ref(c),
                        "name": self.name(c),
                        "counter": c["email"],
                        **(
                            {"test": True, "second": diag.counters(c)[1]}
                            if diag.is_test(c)
                            else {}
                        ),
                    }
                    for c in visible
                ],
                "months": rows,
            }
        testing = op == "create_test"
        if testing:
            if not self.site.get("BACKUP_IP"):
                raise Invalid("Сначала настройте ретранслятор.")
            op = "create"
            client = None
        if op != "create" and not client:
            raise Invalid("Ключ уже отозван или не найден.")
        if op in ("create", "rename"):
            name = label(r["name"])
            title = (
                f"{diag.TITLE} · {name}"
                if testing or (client and diag.is_test(client))
                else name
            )
            if any(
                self.name(c).casefold() == title.casefold() and c is not client
                for c in visible
            ):
                raise Invalid("Название занято. Введите другое.")
            if op == "create":
                client = {
                    "id": str(uuid.uuid4()),
                    "email": ("test-" if testing else "k") + uuid.uuid4().hex,
                    "flow": "xtls-rprx-vision",
                }
                self.clients.append(client)
                if testing:
                    self.clients.append(
                        dict(
                            client, id=str(uuid.uuid4()), email=diag.counters(client)[1]
                        )
                    )
            key = ref(client)
            self.names[key] = name
            save(self.names_file, self.names)
            if op == "create":
                self.commit()
            return {"key": key}
        if op == "revoke":
            run("/usr/bin/python3", "/usr/local/sbin/usage.py", "--quiet")
            profile_path(client).with_suffix(".json").unlink(missing_ok=True)
            profile_path(client).with_suffix(".yaml").unlink(missing_ok=True)
            profile_path(client).unlink(missing_ok=True)
            self.clients.remove(client)
            if relay:
                self.clients.remove(relay)
            self.commit()
            if diag.is_test(client):
                diag.purge(client)
            self.names.pop(ref(client), None)
            save(self.names_file, self.names)
            return {}
        if op == "subscription":
            return {
                "uri": publish(self.site, self.inbound, client, relay),
                "test": diag.is_test(client),
            }
        raise Invalid("Неизвестная команда.")


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] == ["--sample"]:
        with LOCK.open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            diag.sample(Store(json.loads(SITE.read_bytes())), run)
        sys.exit(0)
    try:
        req = json.loads(sys.stdin.buffer.readline(2048))
        with LOCK.open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            result = Store(json.loads(SITE.read_bytes())).request(req)
        print(json.dumps(result))
    except Invalid as exc:
        print(json.dumps({"error": str(exc)}))
    except Exception:  # noqa: BLE001 - never return configuration or process output
        print(
            json.dumps(
                {"error": "Не удалось выполнить операцию. Обновите список ключей."}
            )
        )
