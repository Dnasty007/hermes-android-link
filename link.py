"""Link Hermes to an Android phone over Wi-Fi.

The phone sends texts only to people listed in config.json. USB is the first
connection. After that, the phone stays on the same Wi-Fi as this PC.
The link listens on this PC only. Numbers, the Wi-Fi address, and the token
stay in local files and are not part of the program.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import secrets
import shutil
import subprocess
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

APP_DIR = Path(__file__).resolve().parent
STATE_DIR = APP_DIR / "state"
CONFIG_PATH = APP_DIR / "config.json"
TOKEN_PATH = STATE_DIR / "token"
HOST_RE = re.compile(r"^[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+$")
MESSAGES_PACKAGE = "com.google.android.apps.messaging"
MAX_BODY = 1000
EXAMPLE_NUMBER = "15555550100"
EXAMPLE_WIFI = "192.0.2.20"
EXAMPLE_SSH = "root@203.0.113.10"


def default_config() -> dict:
    return {
        "phone_wifi": "",
        "listen": "127.0.0.1:8767",
        "contacts": [],
        "messaging_package": MESSAGES_PACKAGE,
        "ssh_host": "",
    }


def load_config() -> dict:
    cfg = default_config()
    if CONFIG_PATH.exists():
        stored = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if not isinstance(stored, dict):
            raise SystemExit("config.json must be an object")
        cfg.update(stored)
    if not isinstance(cfg.get("contacts"), list):
        cfg["contacts"] = []
    return cfg


def write_config_updates(path: Path, updates: dict) -> None:
    current = {}
    if path.exists():
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            current = loaded
    current.update(updates)
    path.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")


def digits_only(value: str) -> str:
    return "".join(ch for ch in value if ch.isdigit())


def resolve_contact(contacts: list, raw: str) -> dict | None:
    key = re.sub(r"[^a-z]", "", (raw or "").lower())
    nums = digits_only(raw or "")
    for contact in contacts:
        if not isinstance(contact, dict):
            continue
        name = str(contact.get("name") or "")
        number = digits_only(str(contact.get("number") or ""))
        name_key = re.sub(r"[^a-z]", "", name.lower())
        if key and name_key and key == name_key:
            return contact
        if len(nums) >= 10 and len(number) >= 10 and nums[-10:] == number[-10:]:
            return contact
    return None


def parse_contact(raw: str) -> dict:
    if "=" not in (raw or ""):
        raise SystemExit(f"NEED_USER contact\nASK Use Name={EXAMPLE_NUMBER}\nSTOP")
    name, number = raw.split("=", 1)
    number = digits_only(number)
    if not name.strip() or len(number) < 10:
        raise SystemExit("NEED_USER contact\nASK The number needs at least 10 digits.\nSTOP")
    return {"name": name.strip(), "number": number}


def attr(tag: str, name: str) -> str:
    match = re.search(rf'\s{name}="([^"]*)"', tag)
    return html.unescape(match.group(1)) if match else ""


def nodes(xml: str) -> list[str]:
    return re.findall(r"<node\s[^>]*>", xml or "")


def send_point(xml: str) -> tuple[int, int] | None:
    for tag in nodes(xml):
        if attr(tag, "clickable") != "true":
            continue
        rid = attr(tag, "resource-id")
        desc = attr(tag, "content-desc").lower()
        if "Draft:Send" not in rid and desc != "send message":
            continue
        bounds = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', tag)
        if not bounds:
            continue
        x1, y1, x2, y2 = (int(bounds.group(i)) for i in range(1, 5))
        width, height = x2 - x1, y2 - y1
        if width < 40 or height < 40 or width > 500 or height > 500:
            continue
        return (x1 + x2) // 2, (y1 + y2) // 2
    return None


def draft_text(xml: str) -> str | None:
    for tag in nodes(xml):
        if "compose_message_text" not in attr(tag, "resource-id"):
            continue
        return attr(tag, "text")
    return None


def draft_matches(xml: str, body: str) -> bool:
    text = draft_text(xml)
    if text is None:
        return False
    if text in {"", "Text message", "RCS message"}:
        return False
    needle = re.sub(r"[^\w\s]", "", body).strip()[:24]
    flat = re.sub(r"[^\w\s]", "", text)
    return text == body or (bool(needle) and needle in flat) or body[:24] in text


def draft_cleared(xml: str, body: str) -> bool:
    text = draft_text(xml)
    if text is None:
        return False
    if text in {"", "Text message", "RCS message"}:
        return True
    return not draft_matches(xml, body)


def phone_needles(number: str) -> list[str]:
    digits = digits_only(number)
    if len(digits) < 10:
        return []
    last = digits[-10:]
    area, prefix, line = last[:3], last[3:6], last[6:]
    found = [
        f"{prefix}-{line}",
        f"{area}-{prefix}-{line}",
        f"({area}) {prefix}-{line}",
        last,
    ]
    if digits != last:
        found.append(digits)
    return found


def recipient_visible(xml: str, number: str, name: str = "") -> bool:
    needles = [item for item in phone_needles(number) if item]
    wanted = name.strip()
    if not needles and not wanted:
        return False
    for tag in nodes(xml):
        rid = attr(tag, "resource-id")
        if "message_text" in rid or "compose_message_text" in rid:
            continue
        text = attr(tag, "text")
        desc = attr(tag, "content-desc")
        hay = text + " " + desc
        if any(needle in hay for needle in needles):
            return True
        if wanted and (text == wanted or desc == wanted):
            return True
    return False


def sms_uri(number: str, body: str) -> str:
    digits = digits_only(number)
    return "sms:+" + digits + "?body=" + quote(body, safe="")


def shell_quote(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def health_body() -> dict:
    return {"ok": True, "phone": "android"}


def parse_listen(value: str) -> tuple[str, int]:
    host, sep, port = (value or "").partition(":")
    if sep != ":" or host not in {"127.0.0.1", "localhost"}:
        raise SystemExit("listen must stay on 127.0.0.1")
    if not port.isdigit() or not (1 <= int(port) <= 65535):
        raise SystemExit("listen port is not valid")
    return host, int(port)


def find_adb() -> str:
    found = shutil.which("adb")
    if found:
        return found
    local = Path.home() / "AppData" / "Local" / "Microsoft" / "WinGet" / "Packages"
    if local.is_dir():
        matches = sorted(local.glob("Google.PlatformTools*/platform-tools/adb.exe"))
        if matches:
            return str(matches[0])
    return ""


def adb_devices(adb: str) -> list[tuple[str, str]]:
    proc = subprocess.run([adb, "devices"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, text=True)
    rows = []
    for line in proc.stdout.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2:
            rows.append((parts[0], parts[1]))
    return rows


def setup_lines(facts: dict) -> list[str]:
    lines = ["STATUS python ok"]
    if not facts.get("adb"):
        lines += [
            "STATUS adb missing",
            "NEED_USER adb",
            "ASK Platform tools did not install. Ask the user to approve the installer, then run py -3 link.py setup again.",
            "STOP",
        ]
        return lines
    lines.append("STATUS adb ok")
    state = facts.get("device") or "none"
    lines.append("STATUS phone " + state)
    if state == "unauthorized":
        lines += [
            "NEED_USER usb_allow",
            "ASK Tell the user to tap Allow on the phone's USB debugging prompt, then run py -3 link.py setup again.",
            "STOP",
        ]
        return lines
    if state != "device":
        lines += [
            "NEED_USER usb",
            "ASK Tell the user to plug the phone in, turn on Developer options, and turn on USB debugging. Then run py -3 link.py setup again.",
            "STOP",
        ]
        return lines
    if not facts.get("phone_wifi"):
        lines += [
            "NEED_USER phone_wifi",
            f"ASK Ask once for the phone's Wi-Fi address, like {EXAMPLE_WIFI}. Then run py -3 link.py setup --phone-wifi ADDRESS",
            "STOP",
        ]
        return lines
    lines.append("STATUS phone_wifi ok")
    if int(facts.get("contacts") or 0) < 1:
        lines += [
            "NEED_USER contact",
            f"ASK Ask for one person Hermes may text: a name and a phone number. Then run py -3 link.py setup --contact Name={EXAMPLE_NUMBER}",
            "STOP",
        ]
        return lines
    lines.append("STATUS contacts " + str(facts["contacts"]))
    lines += [
        "NEXT py -3 link.py serve",
        "READY Leave the phone on the same Wi-Fi, unlocked when a text is sent. USB is only needed again after the phone reboots.",
    ]
    if facts.get("ssh_host"):
        lines += [
            "STATUS ssh_host ok",
            "NEXT py -3 link.py install-remote",
            "NEXT py -3 link.py tunnel",
        ]
    return lines


def ensure_token(path: Path = TOKEN_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(secrets.token_hex(24) + "\n", encoding="utf-8")


def add_contact(raw: str) -> None:
    contact = parse_contact(raw)
    cfg = load_config()
    name_key = re.sub(r"[^a-z]", "", contact["name"].lower())
    contacts = []
    for item in cfg["contacts"]:
        if not isinstance(item, dict):
            continue
        if re.sub(r"[^a-z]", "", str(item.get("name", "")).lower()) == name_key:
            continue
        contacts.append(item)
    contacts.append(contact)
    write_config_updates(CONFIG_PATH, {"contacts": contacts})


def learn_wifi(adb: str, serial: str) -> str:
    subprocess.run([adb, "-s", serial, "tcpip", "5555"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    proc = subprocess.run(
        [adb, "-s", serial, "shell", "ip", "-4", "addr", "show", "wlan0"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        text=True,
    )
    match = re.search(r"inet (\d{1,3}(?:\.\d{1,3}){3})/", proc.stdout)
    if not match:
        return ""
    target = match.group(1) + ":5555"
    subprocess.run([adb, "connect", target], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    return target


def save_phone_wifi(phone_wifi: str) -> str:
    if not re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?", phone_wifi or ""):
        raise SystemExit(f"NEED_USER phone_wifi\nASK Use an address like {EXAMPLE_WIFI}\nSTOP")
    if ":" not in phone_wifi:
        phone_wifi += ":5555"
    write_config_updates(CONFIG_PATH, {"phone_wifi": phone_wifi})
    return phone_wifi


def save_ssh_host(raw: str) -> None:
    if not HOST_RE.fullmatch(raw or ""):
        raise SystemExit(f"NEED_USER ssh_host\nASK Use USER@HOST, like {EXAMPLE_SSH}\nSTOP")
    write_config_updates(CONFIG_PATH, {"ssh_host": raw})


def run_setup(phone_wifi: str | None, contact: str | None, ssh_host: str | None) -> int:
    if contact:
        add_contact(contact)
    if phone_wifi:
        save_phone_wifi(phone_wifi)
    if ssh_host:
        save_ssh_host(ssh_host)
    cfg = load_config()
    adb = find_adb()
    if not adb:
        subprocess.run(
            ["winget", "install", "--id", "Google.PlatformTools", "-e", "--accept-package-agreements", "--accept-source-agreements"],
            check=False,
        )
        adb = find_adb()
    device = "none"
    serial = ""
    if adb:
        subprocess.run([adb, "start-server"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        rows = adb_devices(adb)
        for name, state in rows:
            if state == "device" and ":" not in name:
                device = "device"
                serial = name
                break
            if state == "unauthorized":
                device = "unauthorized"
        if device != "device":
            for name, state in rows:
                if state == "device":
                    device = "device"
                    serial = name
                    break
    wifi = str(cfg.get("phone_wifi") or "")
    if adb and device == "device" and serial and not wifi:
        learned = learn_wifi(adb, serial)
        if learned:
            write_config_updates(CONFIG_PATH, {"phone_wifi": learned})
            wifi = learned
            cfg = load_config()
    if wifi and int(len(cfg.get("contacts") or [])) >= 1:
        ensure_token()
    facts = {
        "adb": bool(adb),
        "device": device,
        "phone_wifi": wifi,
        "contacts": len(cfg.get("contacts") or []),
        "ssh_host": bool(str(cfg.get("ssh_host") or "")),
    }
    lines = setup_lines(facts)
    for line in lines:
        print(line, flush=True)
    return 0 if any(line.startswith("READY") for line in lines) else 2


class BridgeHandler(BaseHTTPRequestHandler):
    config: dict = {}
    token: str = ""
    adb: str = ""

    def log_message(self, fmt: str, *args) -> None:
        return

    def _json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        return secrets.compare_digest(self.headers.get("X-Link-Token", ""), self.token)

    def do_GET(self) -> None:
        if self.path.split("?", 1)[0] != "/health":
            self._json(404, {"ok": False})
            return
        if not self._authorized():
            self._json(403, {"ok": False, "error": "bad token"})
            return
        self._json(200, health_body())

    def do_POST(self) -> None:
        if self.path.split("?", 1)[0] != "/send":
            self._json(404, {"ok": False})
            return
        if not self._authorized():
            self._json(403, {"ok": False, "error": "bad token"})
            return
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length > 8000:
            self._json(400, {"ok": False, "error": "bad json"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._json(400, {"ok": False, "error": "bad json"})
            return
        if not isinstance(payload, dict):
            self._json(400, {"ok": False, "error": "bad json"})
            return
        contact = resolve_contact(self.config.get("contacts") or [], str(payload.get("to") or ""))
        if contact is None:
            self._json(403, {"ok": False, "error": "that number is not allowed"})
            return
        body = str(payload.get("body") or "").strip()
        if not body:
            self._json(400, {"ok": False, "error": "empty message"})
            return
        if len(body) > MAX_BODY:
            self._json(400, {"ok": False, "error": "message is too long"})
            return
        try:
            send_text(
                self.adb,
                str(self.config.get("phone_wifi") or ""),
                contact,
                body,
                str(self.config.get("messaging_package") or MESSAGES_PACKAGE),
            )
        except RuntimeError as exc:
            self._json(500, {"ok": False, "sent": False, "error": str(exc)})
            return
        self._json(200, {"ok": True, "sent": True, "to": contact.get("name")})


def adb_shell(adb: str, serial: str, script: str) -> str:
    proc = subprocess.run(
        [adb, "-s", serial, "shell", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError("adb failed")
    return proc.stdout


def choose_serial(adb: str, wifi: str) -> tuple[str, str]:
    if wifi:
        subprocess.run([adb, "connect", wifi], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    rows = adb_devices(adb)
    for name, state in rows:
        if state == "device" and wifi and name == wifi:
            return name, "wifi"
    for name, state in rows:
        if state == "device":
            return name, "usb" if ":" not in name else "wifi"
    raise RuntimeError("the phone is not connected")


def dump_ui(adb: str, serial: str) -> str:
    remote = "/data/local/tmp/link-ui.xml"
    adb_shell(adb, serial, "uiautomator dump " + remote)
    local = STATE_DIR / "ui.xml"
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [adb, "-s", serial, "pull", remote, str(local)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    subprocess.run(
        [adb, "-s", serial, "shell", "rm", "-f", remote],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if not local.exists() or local.stat().st_size == 0:
        raise RuntimeError("the screen could not be read")
    return local.read_text(encoding="utf-8", errors="replace")


def send_text(adb: str, wifi: str, contact: dict, body: str, package: str) -> None:
    serial, _via = choose_serial(adb, wifi)
    adb_shell(adb, serial, "input keyevent 224")
    window = adb_shell(adb, serial, "dumpsys window")
    if "isKeyguardShowing=true" in window:
        raise RuntimeError("the phone is locked")
    number = digits_only(str(contact.get("number") or ""))
    uri = sms_uri(number, body)
    adb_shell(adb, serial, "input keyevent 3")
    time.sleep(0.4)
    launch = (
        "am start -a android.intent.action.SENDTO -d "
        + shell_quote(uri)
        + " -p "
        + shell_quote(package)
    )
    adb_shell(adb, serial, launch)
    xml = ""
    for _ in range(8):
        time.sleep(0.5)
        xml = dump_ui(adb, serial)
        if draft_matches(xml, body) and recipient_visible(xml, number, str(contact.get("name") or "")):
            break
    else:
        if xml and not recipient_visible(xml, number, str(contact.get("name") or "")):
            raise RuntimeError("the draft opened on the wrong conversation")
        raise RuntimeError("the draft on screen does not match")
    if not draft_matches(xml, body):
        raise RuntimeError("the draft on screen does not match")
    for _attempt in range(3):
        point = send_point(xml)
        if point is None:
            raise RuntimeError("the Send button was not on screen")
        time.sleep(0.8)
        x, y = point
        adb_shell(adb, serial, f"input swipe {x} {y} {x} {y} 140")
        time.sleep(1.2)
        xml = dump_ui(adb, serial)
        if draft_cleared(xml, body):
            return
    raise RuntimeError("Send was pressed but the draft is still on screen")


def tunnel_argv(ssh_host: str, port: int) -> list[str]:
    forward = f"127.0.0.1:{port}:127.0.0.1:{port}"
    return [
        "ssh",
        "-N",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "ServerAliveInterval=30",
        "-R",
        forward,
        ssh_host,
    ]


def remote_install_argv(ssh_host: str, local_script: Path, local_token: Path) -> list[list[str]]:
    remote_script = "~/.hermes/scripts/hermes_phone.py"
    remote_token = "~/.hermes-android-link-token"
    return [
        ["ssh", ssh_host, "mkdir -p ~/.hermes/scripts"],
        ["scp", str(local_script), f"{ssh_host}:{remote_script}"],
        ["scp", str(local_token), f"{ssh_host}:{remote_token}"],
        ["ssh", ssh_host, "chmod 600 ~/.hermes-android-link-token ~/.hermes/scripts/hermes_phone.py"],
    ]


def require_ssh_host(cfg: dict) -> str:
    host = str(cfg.get("ssh_host") or "")
    if not HOST_RE.fullmatch(host):
        raise SystemExit(
            "NEED_USER ssh_host\n"
            f"ASK Hermes on another computer needs one SSH address, like {EXAMPLE_SSH}. "
            "Then run py -3 link.py setup --ssh-host USER@HOST\n"
            "STOP"
        )
    return host


def install_remote() -> int:
    cfg = load_config()
    host = require_ssh_host(cfg)
    if not TOKEN_PATH.exists():
        raise SystemExit("Run py -3 link.py setup first")
    script = APP_DIR / "hermes_phone.py"
    commands = remote_install_argv(host, script, TOKEN_PATH)
    for command in commands:
        proc = subprocess.run(command, check=False)
        if proc.returncode != 0:
            raise SystemExit("The Hermes computer did not accept the link files")
    print("STATUS hermes_client installed", flush=True)
    print("NEXT py -3 link.py tunnel", flush=True)
    return 0


def tunnel() -> None:
    cfg = load_config()
    host = require_ssh_host(cfg)
    _listen_host, port = parse_listen(str(cfg.get("listen") or "127.0.0.1:8767"))
    subprocess.run(tunnel_argv(host, port), check=False)


def serve() -> None:
    cfg = load_config()
    if not TOKEN_PATH.exists():
        raise SystemExit("Run py -3 link.py setup first")
    if not cfg.get("contacts"):
        raise SystemExit(f"Add one allowed contact with py -3 link.py setup --contact Name={EXAMPLE_NUMBER}")
    if not str(cfg.get("phone_wifi") or ""):
        raise SystemExit(f"Set the phone Wi-Fi address with py -3 link.py setup --phone-wifi {EXAMPLE_WIFI}")
    token = TOKEN_PATH.read_text(encoding="utf-8").strip()
    if not token:
        raise SystemExit("Run py -3 link.py setup first")
    host, port = parse_listen(str(cfg.get("listen") or "127.0.0.1:8767"))
    BridgeHandler.config = cfg
    BridgeHandler.token = token
    BridgeHandler.adb = find_adb()
    if not BridgeHandler.adb:
        raise SystemExit("adb is not installed")
    server = ThreadingHTTPServer((host, port), BridgeHandler)
    print(f"listening on http://{host}:{port}", flush=True)
    server.serve_forever()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Link Hermes to an Android phone over Wi-Fi.")
    parser.add_argument("command", choices=("setup", "serve", "install-remote", "tunnel"))
    parser.add_argument("--phone-wifi", help=f"phone address on the same Wi-Fi, like {EXAMPLE_WIFI}")
    parser.add_argument("--contact", help=f"person Hermes may text, like Alex={EXAMPLE_NUMBER}")
    parser.add_argument("--ssh-host", help=f"SSH address of a Hermes computer, like {EXAMPLE_SSH}")
    args = parser.parse_args(argv)
    if args.command == "setup":
        return run_setup(args.phone_wifi, args.contact, args.ssh_host)
    if args.command == "install-remote":
        return install_remote()
    if args.command == "tunnel":
        tunnel()
        return 0
    serve()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(0)
