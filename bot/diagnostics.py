"""Short-lived samples for explicitly issued test identities only."""

import json
import os
import re
import time
from pathlib import Path

ROOT = Path("/var/lib/vpn-usage/test")
RETENTION = 72 * 3600
TITLE = "Тестовый"
NETWORKS = ("wifi", "mobile", "unknown")


def is_test(client):
    return bool(re.fullmatch("test-[a-f0-9]{32}", client.get("email", "")))


def is_relay(client):
    return bool(re.fullmatch("relay-[a-f0-9]{32}", client.get("email", "")))


def counters(client):
    if not is_test(client):
        raise ValueError("Not a test identity")
    name = client["email"]
    return name, "relay-" + name[5:]


def folder(client):
    return ROOT / counters(client)[0]


def purge(client, now=None):
    path = folder(client)
    if not path.exists():
        return
    for file in path.glob("*.jsonl"):
        if now is None or (int(file.stem) + 1) * 3600 <= now - RETENTION:
            file.unlink()
    if now is None:
        path.rmdir()


def append(client, event):
    directory = folder(client)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / (str(event["t"] // 3600) + ".jsonl")
    with path.open("a") as stream:
        stream.write(json.dumps(event, separators=(",", ":")) + "\n")
    purge(client, event["t"])


def read(client, now, hours=1):
    since = now - min(hours * 3600, RETENTION)
    for path in sorted(folder(client).glob("*.jsonl")):
        if int(path.stem) < since // 3600:
            continue
        for line in path.read_text().splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if since <= event["t"] <= now:
                yield event


def sample(store, run):
    clients = [c for c in store.clients if is_test(c)]
    if not clients:
        return
    now = int(time.time())
    cmd = (
        "systemctl",
        "show",
        store.site["UNIT_NAME"],
        "-p",
        "InvocationID",
        "--value",
    )
    try:
        instance = run(*cmd).decode().strip()
        stats = {}
        for prefix in ("test-", "relay-"):
            data = json.loads(
                run(
                    store.binary,
                    "api",
                    "statsquery",
                    store.api,
                    "-pattern",
                    "user>>>" + prefix,
                )
            )
            for stat in data.get("stat") or []:
                stats[stat["name"]] = int(stat.get("value", 0))
        if not instance or instance != run(*cmd).decode().strip():
            raise RuntimeError("Xray changed during sample")
    except Exception:
        for client in clients:
            append(client, {"t": now, "error": True})
        raise
    for client in clients:
        values = [
            stats.get(f"user>>>{name}>>>traffic>>>{d}", 0)
            for name in counters(client)
            for d in ("uplink", "downlink")
        ]
        append(
            client,
            {
                "t": now,
                "instance": instance,
                "bytes": values,
                "load": round(os.getloadavg()[0], 2),
            },
        )


def summary(events):
    result = {
        "samples": 0,
        "errors": 0,
        "gaps": 0,
        "resets": 0,
        "last": None,
        "active": None,
        "one_way": 0,
        "markers": [],
        "routes": [],
        "recent": [],
        "load": None,
    }
    for _ in range(2):
        result["routes"].append({"up": 0, "down": 0, "peak": 0, "active": 0})
    prev = None
    for row in events:
        if "mark" in row:
            result["markers"] = (result["markers"] + [row])[-5:]
            continue
        if "error" in row:
            result["errors"] += 1
            prev = None
            continue
        result.update(samples=result["samples"] + 1, last=row["t"], load=row["load"])
        old, prev = prev, row
        if not old:
            continue
        dt = row["t"] - old["t"]
        delta = [v - u for v, u in zip(row["bytes"], old["bytes"])]
        if old["instance"] != row["instance"] or min(delta) < 0:
            result["resets"] += 1
            continue
        if dt <= 0 or dt > 40:
            result["gaps"] += 1
            continue
        if any(delta):
            result["active"] = row["t"]
            result["recent"] = (result["recent"] + [[row["t"], *delta]])[-6:]
        if sum(delta[::2]) and not sum(delta[1::2]):
            result["one_way"] += 1
        for i, r in enumerate(result["routes"]):
            up, down = delta[2 * i : 2 * i + 2]
            r["up"] += up
            r["down"] += down
            r["peak"] = max(r["peak"], round(8 * down / dt / 1e6, 3))
            if up + down:
                r["active"] += dt
    return result
