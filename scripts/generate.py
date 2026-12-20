import json
import os
import secrets
import subprocess
import uuid

import qrcode
from siteconfig import CONFIG, PROFILES, render, settings

site = settings()
os.umask(0o077)
folder = PROFILES
folder.mkdir(exist_ok=True)
if any(folder.iterdir()):
    raise SystemExit("Сначала сохраните имеющиеся профили в другом месте")
private, public, *_ = [
    line.split()[-1]
    for line in subprocess.check_output(["xray", "x25519"], text=True).splitlines()
]
sid = secrets.token_hex(8)
clients = []
for name in ("Mac", "Phone", "Tablet", "Laptop"):
    uid = str(uuid.uuid4())
    clients.append({"id": uid, "flow": "xtls-rprx-vision", "email": name})
    uri = f"vless://{uid}@[{site['ENTRY_V6']}]:8443?encryption=none&security=reality&type=tcp&sni={site['SERVER_NAME']}&fp=chrome&pbk={public}&sid={sid}&flow=xtls-rprx-vision#Dmitr_kalita"
    (folder / f"{name}.txt").write_text(uri + "\n")
    qrcode.make(uri).save(folder / f"{name}.png")

server = json.loads(render((CONFIG / "xray.json").read_bytes(), site))
inbound = server["inbounds"][0]
inbound["settings"]["clients"] = clients
inbound["streamSettings"]["realitySettings"].update(privateKey=private, shortIds=[sid])
(folder / "server.json").write_text(json.dumps(server, indent=2))
