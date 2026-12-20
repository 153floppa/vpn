"""Instantaneous per-key rates. Both samples stay in memory."""

import json
import subprocess
import time

if __package__:
    from .siteconfig import settings
else:
    from siteconfig import settings


def sample():
    binary = "/opt/" + settings()["UNIT_NAME"] + "/xray"
    raw = json.loads(
        subprocess.check_output(
            [
                binary,
                "api",
                "statsquery",
                "--server=127.0.0.1:10085",
                "-pattern",
                "user>>>",
            ]
        )
    )
    data = {}
    for stat in raw.get("stat") or []:
        kind, key, metric, direction = stat["name"].split(">>>")
        if kind == "user" and metric == "traffic":
            data.setdefault(key, {})[direction] = int(stat.get("value", 0))
    return time.monotonic(), data


if __name__ == "__main__":
    start, before = sample()
    time.sleep(3)
    end, after = sample()
    for key, counts in sorted(after.items()):
        rates = [
            8e-6
            * max(0, counts.get(d, 0) - before.get(key, {}).get(d, 0))
            / (end - start)
            for d in ("uplink", "downlink")
        ]
        print(key, "↑ {:.3f} Mbps ↓ {:.3f} Mbps".format(*tuple(rates)))
