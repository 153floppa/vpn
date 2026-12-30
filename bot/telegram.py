"""Private Telegram UI. All privileged operations go through a local socket."""

import html
import json
import os
import secrets
import socket
import subprocess
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path


class Notice(Exception):
    pass


def manager(op, **kwargs):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(35)
        sock.connect("/run/vpn-keys.sock")
        sock.sendall(json.dumps(dict(op=op, **kwargs)).encode() + b"\n")
        sock.shutdown(socket.SHUT_WR)
        with sock.makefile("rb") as reply:
            result = json.load(reply)
    if "error" in result:
        raise Notice(result["error"])
    return result


def allowed(update, owner):
    cb = update.get("callback_query")
    message = (cb or {}).get("message") or update.get("message") or {}
    chat = message.get("chat", {})
    sender = (cb or message).get("from", {})
    return (
        chat.get("type") == "private"
        and chat.get("id") == owner
        and sender.get("id") == owner
        and not sender.get("is_bot")
    )


def size(n):
    for unit in ("Б", "КиБ", "МиБ", "ГиБ", "ТиБ"):
        if n < 1024 or unit == "ТиБ":
            return f"{n:.2f} {unit}" if unit != "Б" else f"{n} Б"
        n /= 1024


def report(months, counter=None):
    period = datetime.now(UTC).strftime("%Y-%m")
    parts = []
    for title, history in [
        (period + " · UTC", [months.get(period, {})]),
        ("За всё время", months.values()),
    ]:
        up = down = 0
        for rows in history:
            for key, counts in rows.items():
                if (
                    counter is None
                    or counter == key
                    or (isinstance(counter, tuple) and key in counter)
                ):
                    up += counts.get("uplink", 0)
                    down += counts.get("downlink", 0)
        parts.append(
            f"<b>{title}</b> · {size(up + down)}\n↓ Получено {size(down)}\n↑ Отправлено {size(up)}"
        )
    return "\n\n".join(parts)


def diagnostic_report(data):
    def stamp(ts):
        return datetime.fromtimestamp(ts, UTC).strftime("%H:%M:%S") if ts else "—"

    networks = {
        "wifi": "Wi-Fi",
        "mobile": "Мобильная сеть",
        "unknown": "Сеть не указана",
    }
    lines = [
        "<b>Тестовый · последний час · UTC</b>",
        f"Замеров {data['samples']} · последний {stamp(data['last'])}",
        f"Трафик в последний раз {stamp(data['active'])}",
    ]
    for name, r in zip(("Прямой вход", "Через b1"), data["routes"]):
        lines.extend(
            [
                "",
                f"<b>{name}</b> · {r['active']} с активности",
                f"↓ {size(r['down'])}  ↑ {size(r['up'])}",
                f"Макс. средняя за интервал ↓ {r['peak']} Мбит/с",
            ]
        )
    lines.extend(
        [
            "",
            f"Интервалы с отправкой без загрузки · {data['one_way']}",
            f"Пропуски · {data['gaps']}   Ошибки замера · {data['errors']}",
            f"Сбросы счётчиков · {data['resets']}",
        ]
    )
    if data["recent"]:
        lines.extend(["", "<b>Последние интервалы ↓ / ↑</b>"])
        for t, u, d, ru, rd in data["recent"]:
            routes = " + ".join(n for n, b in (("прямой", u + d), ("b1", ru + rd)) if b)
            lines.append(f"{stamp(t)} {routes} · {size(d + rd)} / {size(u + ru)}")
    if data["markers"]:
        lines.extend(["", "<b>Отметки сбоев</b>"])
        lines.extend(
            f"{stamp(m['t'])} · {networks[m['mark']]}" for m in data["markers"]
        )
    lines.extend(
        [
            "",
            "Служебные проверки тоже дают трафик. Отсутствие байтов само по себе не доказывает обрыв.",
        ]
    )
    return "\n".join(lines)


def keyboard(rows):
    return {
        "inline_keyboard": [
            [{"text": text, "callback_data": data} for text, data in row]
            for row in rows
        ]
    }


HOME = [("‹ Главное меню", "home")]
MENU = [
    [("Создать ключ", "new")],
    [("Создать тестовый профиль", "test")],
    [("Мои ключи", "list:0"), ("Общий расход", "total")],
]
PAGE = 8


class Bot:
    def __init__(self, owner, token):
        self.owner = owner
        self.endpoint = "https://api.telegram.org/bot" + token + "/"
        self.pending = None
        self.confirm = None

    def api(self, method, photo=None, **params):
        if photo is None:
            data = json.dumps(params).encode()
            mime = "application/json"
        else:
            boundary = secrets.token_hex(18)
            mime = "multipart/form-data; boundary=" + boundary
            data = b""
            for k, v in params.items():
                value = v if isinstance(v, str) else json.dumps(v)
                data += f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{value}\r\n'.encode()
            data += (
                f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="key.png"\r\nContent-Type: image/png\r\n\r\n'.encode()
                + photo
                + f"\r\n--{boundary}--\r\n".encode()
            )
        request = urllib.request.Request(
            self.endpoint + method, data, {"Content-Type": mime}
        )
        with urllib.request.urlopen(request, timeout=45) as response:
            return json.load(response)["result"]

    def show(self, text, rows, mid=None):
        args = {
            "chat_id": self.owner,
            "text": text,
            "parse_mode": "HTML",
            "reply_markup": keyboard(rows),
            "link_preview_options": {"is_disabled": True},
        }
        if mid:
            try:
                return self.api("editMessageText", message_id=mid, **args)
            except urllib.error.HTTPError as error:
                if error.code != 400:
                    raise
                if b"message is not modified" in error.read():
                    return
        return self.api("sendMessage", protect_content=True, **args)

    def home(self, mid=None):
        self.show(
            "<b>Dmitr_kalita</b>\n\nСоздайте ключ для устройства или выберите существующий.",
            MENU,
            mid,
        )

    def card(self, key, mid=None, note=""):
        data = manager("snapshot")
        c = next((x for x in data["keys"] if x["key"] == key), None)
        if not c:
            raise Notice("Ключ уже отозван или не найден.")
        title = html.escape(c["name"])
        counter = (c["counter"], c["second"]) if c.get("test") else c["counter"]
        extra = (
            [[("Диагностика", "diag:" + key), ("Сейчас сбой", "issue:" + key)]]
            if c.get("test")
            else []
        )
        self.show(
            note + f"<b>{title}</b>\n\n" + report(data["months"], counter),
            [
                [("Подписка", "sub:" + key)],
                *extra,
                [("Переименовать", "rename:" + key), ("Обновить", "card:" + key)],
                [("Отозвать ключ", "ask:" + key)],
                [("‹ К списку", "list:0"), ("Меню", "home")],
            ],
            mid,
        )

    def handle(self, update):
        if not allowed(update, self.owner):
            return
        cb = update.get("callback_query")
        msg = cb["message"] if cb else update["message"]
        mid = msg["message_id"] if cb else None
        if cb:
            try:
                self.api("answerCallbackQuery", callback_query_id=cb["id"])
            except OSError:
                pass
            action, _, key = cb.get("data", "").partition(":")
        else:
            text = msg.get("text", "").strip()
            if not text:
                return
            if self.pending and not text.startswith("/"):
                op, key, until = self.pending
                if until > time.monotonic():
                    result = manager(op, key=key, name=text)
                    self.pending = None
                    self.card(
                        result["key"],
                        note=(
                            "Ключ создан. Нажмите «Подписка» для импорта.\n\n"
                            if op in ("create", "create_test")
                            else "Название изменено.\n\n"
                        ),
                    )
                    return
            action = {
                "/new": "new",
                "/test": "test",
                "/keys": "list",
                "/stats": "total",
            }.get(text.split()[0], "home")
            key = "0"
        self.pending = None
        confirm = self.confirm
        self.confirm = None
        if action == "home":
            self.home(mid)
        elif action == "test":
            self.pending = ("create_test", "", time.monotonic() + 300)
            self.show(
                "<b>Тестовый профиль</b>\n\nТолько для вашего устройства. Раз в 15 секунд сервер записывает объёмы по маршрутам, состояние счётчиков и нагрузку. Подробности хранятся 72 часа. Сайты и содержимое запросов в отчёт не попадают.\n\nОтправьте название устройства, до 40 символов.",
                [[("Отмена", "home")]],
                mid,
            )
        elif action == "issue":
            self.show(
                "<b>Сейчас сбой</b>\nВыберите сеть. Время отметки фиксируется при выборе.",
                [
                    [("Wi-Fi", "wifi:" + key), ("Мобильная", "mobile:" + key)],
                    [("Не знаю", "unknown:" + key)],
                    [("Назад", "card:" + key)],
                ],
                mid,
            )
        elif action in ("diag", "wifi", "mobile", "unknown"):
            data = (
                manager("diagnostics", key=key)
                if action == "diag"
                else manager("mark", key=key, network=action)
            )
            note = "" if action == "diag" else "Сбой отмечен.\n\n"
            self.show(
                note + diagnostic_report(data),
                [
                    [("Обновить", "diag:" + key), ("Сейчас сбой", "issue:" + key)],
                    [("К ключу", "card:" + key)],
                ],
                mid,
            )
        elif action in ("new", "rename"):
            self.pending = (
                "create" if action == "new" else "rename",
                key,
                time.monotonic() + 300,
            )
            self.show(
                "<b>Название ключа</b>\n\nОтправьте название одним сообщением, до 40 символов. Например, «Телефон».",
                [[("Отмена", "home")]],
                mid,
            )
        elif action == "list":
            entries = manager("snapshot")["keys"]
            page = min(int(key), max(0, (len(entries) - 1) // PAGE))
            rows = [
                [(c["name"], "card:" + c["key"])]
                for c in entries[page * PAGE : (page + 1) * PAGE]
            ]
            nav = []
            if page:
                nav.append(("‹ Назад", f"list:{page - 1}"))
            if (page + 1) * PAGE < len(entries):
                nav.append(("Дальше ›", f"list:{page + 1}"))
            if nav:
                rows.append(nav)
            self.show(
                f"<b>Активные ключи · {len(entries)}</b>\n\n"
                + (
                    "Выберите ключ для просмотра расхода."
                    if entries
                    else "Пока нет активных ключей."
                ),
                rows + [[("Создать ключ", "new")], HOME],
                mid,
            )
        elif action == "card":
            self.card(key, mid)
        elif action == "total":
            data = manager("snapshot")
            self.show(
                f"<b>Общий расход</b> · активных ключей {len(data['keys'])}\n\n"
                + report(data["months"])
                + "\n\nУчтён трафик всех ключей, включая отозванные, с начала сбора статистики.",
                [[("Обновить", "total")], HOME],
                mid,
            )
        elif action in ("sub", "v4", "v6"):
            subscription = manager("subscription", key=key)
            uri = subscription["uri"]
            title = (
                "Dmitr_kalita · Тестовый"
                if subscription.get("test")
                else "Dmitr_kalita"
            )
            qr = subprocess.check_output(
                ["qrencode", "-o", "-", "-s", "8"],
                input=uri.encode(),
                timeout=5,
                stderr=subprocess.DEVNULL,
            )
            self.api(
                "sendPhoto",
                photo=qr,
                chat_id=self.owner,
                protect_content=True,
                parse_mode="HTML",
                caption=f"<b>{title}</b>\n\n<code>{html.escape(uri)}</code>\n\nДобавьте ссылку в приложение. Не публикуйте её.",
                reply_markup={
                    "inline_keyboard": [
                        [
                            {"text": "Копировать", "copy_text": {"text": uri}},
                            {"text": "Скрыть", "callback_data": "hide"},
                        ]
                    ]
                },
            )
        elif action == "hide":
            if msg.get("photo"):
                self.api("deleteMessage", chat_id=self.owner, message_id=mid)
        elif action == "ask":
            target = next(
                (c for c in manager("snapshot")["keys"] if c["key"] == key), None
            )
            if not target:
                raise Notice("Ключ уже отозван.")
            nonce = secrets.token_hex(10)
            self.confirm = (nonce, key, mid, time.monotonic() + 90)
            self.show(
                f"Отозвать ключ <b>{html.escape(target['name'])}</b>?\n\nНовые подключения прекратятся. Уже открытые соединения могут работать до закрытия. Отмена после отзыва невозможна.",
                [[("Да, отозвать", "yes:" + nonce)], [("Отмена", "card:" + key)]],
                mid,
            )
        elif action == "yes":
            if (
                not confirm
                or key != confirm[0]
                or mid != confirm[2]
                or time.monotonic() > confirm[3]
            ):
                raise Notice("Подтверждение устарело. Откройте ключ заново.")
            manager("revoke", key=confirm[1])
            self.show("Ключ отозван.", [[("‹ К списку", "list:0")], HOME], mid)
        else:
            self.home(mid)

    def poll(self):
        offset = None
        while True:
            try:
                updates = self.api(
                    "getUpdates",
                    offset=offset or 0,
                    timeout=25,
                    allowed_updates=["message", "callback_query"],
                )
                for update in updates:
                    offset = update["update_id"] + 1
                    if not allowed(update, self.owner):
                        continue
                    try:
                        self.handle(update)
                    except Notice as error:
                        self.show(html.escape(str(error)), [HOME])
                    except Exception:  # noqa: BLE001 - keep credentials and requests out of logs
                        print("Request failed", flush=True)
                        self.show(
                            "Не удалось выполнить запрос. Проверьте список ключей.",
                            MENU,
                        )
            except Exception:  # noqa: BLE001 - keep credentials and requests out of logs
                print("Polling or delivery failed", flush=True)
                time.sleep(5)


if __name__ == "__main__":
    credentials = json.loads(
        (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "telegram.json").read_bytes()
    )
    client = Bot(credentials["owner"], credentials["token"])
    import sys

    sys.excepthook = lambda *_: print("Bot initialization failed", file=sys.stderr)
    if client.api("getMe")["id"] != credentials["bot"]:
        raise SystemExit("Bot identity mismatch")
    client.api(
        "setMyCommands",
        commands=[
            {"command": k, "description": v}
            for k, v in [
                ("start", "Главное меню"),
                ("new", "Создать ключ"),
                ("test", "Создать тестовый профиль"),
                ("keys", "Мои ключи"),
                ("stats", "Общий расход"),
                ("cancel", "Отмена"),
            ]
        ],
        scope={"type": "chat", "chat_id": client.owner},
    )
    client.poll()
