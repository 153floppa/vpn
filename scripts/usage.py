"""Aggregate Xray byte counters locally, with no connection history."""

import fcntl
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

if __package__:
    from .siteconfig import settings
else:
    from siteconfig import settings


def accumulate(state, raw, instance, month):
    previous = state.get("last", {}) if state.get("instance") == instance else {}
    totals = state.setdefault("months", {}).setdefault(month, {})
    current = {}
    for stat in raw.get("stat") or []:
        parts = stat["name"].split(">>>")
        if (
            len(parts) != 4
            or parts[0] != "user"
            or parts[2] != "traffic"
            or parts[3] not in ("uplink", "downlink")
        ):
            continue
        _, label, _, direction = parts
        count = int(stat.get("value", 0))
        current[stat["name"]] = count
        old = previous.get(stat["name"], 0)
        row = totals.setdefault(label, {"uplink": 0, "downlink": 0})
        row[direction] += count - old if count >= old else count
    state.update(instance=instance, last=current)
    return state


if __name__ == "__main__":
    os.umask(0o077)
    unit = settings()["UNIT_NAME"]
    path = Path("/var/lib/vpn-usage/totals.json")
    lock = path.with_suffix(".lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX)
    state = json.loads(path.read_text()) if path.exists() else {}

    def instance():
        return subprocess.check_output(
            ["systemctl", "show", unit, "-p", "InvocationID", "--value"], text=True
        ).strip()

    start = instance()
    raw = json.loads(
        subprocess.check_output(
            [
                f"/opt/{unit}/xray",
                "api",
                "statsquery",
                "--server=127.0.0.1:10085",
                "-pattern",
                "user>>>",
            ]
        )
    )
    if not start or start != instance():
        sys.exit(1)
    month = datetime.now(UTC).strftime("%Y-%m")
    accumulate(state, raw, start, month)
    tmp = path.with_suffix(".new")
    tmp.write_text(json.dumps(state))
    tmp.replace(path)
    if "--quiet" not in sys.argv:
        for period, rows in state["months"].items():
            for key, values in sorted(rows.items()):
                print(
                    period,
                    key,
                    "↑ {:.2f} MiB ↓ {:.2f} MiB".format(
                        values["uplink"] / 2**20, values["downlink"] / 2**20
                    ),
                )
