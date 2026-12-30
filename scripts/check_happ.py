"""Run an isolated copy of the subscription with simulated network failures."""

import json
import os
import subprocess
import time

from siteconfig import PROFILES, settings


def check_profile(payload, failures=True):
    site = settings()
    for failure in ("none", "primary DNS", "IPv4", "IPv6") if failures else ("none",):
        (profile,) = json.loads(payload)
        vpn = profile["outbounds"][0]
        target = vpn["settings"]["vnext"][0]
        hosts = profile["dns"]["hosts"]
        addresses = hosts.pop("full:" + target["address"])
        if addresses != [site["ENTRY_IP"], site["ENTRY_V6"]]:
            raise RuntimeError("Unexpected entry addresses")
        # No public DNS record can resolve this test name.
        target["address"] = "entry.invalid"
        hosts["full:entry.invalid"] = addresses
        if failure == "primary DNS":
            profile["dns"]["servers"][0]["address"] = "https://127.0.0.1:1/dns-query"
        elif failure == "IPv4":
            addresses[0] = "127.0.0.1"
            vpn["streamSettings"]["sockopt"]["happyEyeballs"]["prioritizeIPv6"] = False
        elif failure == "IPv6":
            addresses[1] = "::1"
            vpn["streamSettings"]["sockopt"]["happyEyeballs"]["prioritizeIPv6"] = True
        relay = next((o for o in profile["outbounds"] if o["tag"] == "relay"), None)
        if relay and failure in ("IPv4", "IPv6"):
            # Force the dual-stack path so the relay cannot mask a failed test.
            profile.pop("observatory")
            profile["routing"].pop("balancers")
            for rule in profile["routing"]["rules"]:
                if rule.pop("balancerTag", None):
                    rule["outboundTag"] = "vpn"
        if os.getenv("TEST_INTERFACE"):
            if relay:
                relay["streamSettings"]["sockopt"] = {"interface": os.environ["TEST_INTERFACE"]}
            vpn["streamSettings"]["sockopt"]["interface"] = os.environ["TEST_INTERFACE"]
        profile["inbounds"][0]["port"] = 18976
        profile["inbounds"].append(
            {
                "listen": "127.0.0.1",
                "port": 18977,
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
                proc.stdin.write(json.dumps(profile).encode())
                proc.stdin.close()
                time.sleep(1)
                if proc.poll() is not None:
                    raise RuntimeError("Xray failed to start")
                dns = subprocess.run(
                    [
                        "dig",
                        "@127.0.0.1",
                        "-p",
                        "18977",
                        "+tries=1",
                        "+time=8",
                        "+short",
                        "example.org",
                        "A",
                    ],
                    capture_output=True,
                    check=False,
                    text=True,
                )
                if dns.returncode or not dns.stdout.strip():
                    raise RuntimeError("DNS failed: " + failure)
                ip = subprocess.check_output(
                    [
                        "curl",
                        "-q",
                        "--noproxy",
                        "",
                        "-fsS",
                        "-m",
                        "12",
                        "-x",
                        "socks5h://127.0.0.1:18976",
                        "https://api.ipify.org",
                    ],
                    text=True,
                )
                if ip.strip() != site["EXIT_IP"]:
                    raise RuntimeError("Unexpected exit")
                print("Verified DNS and exit, failure =", failure, flush=True)
            finally:
                proc.terminate()
