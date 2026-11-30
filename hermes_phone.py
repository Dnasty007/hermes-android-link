#!/usr/bin/env python3
"""Ask the local Hermes Android Link to send one text.

This file has no phone numbers and no token. The token is read from the
environment, from LINK_TOKEN_FILE, or from ~/.hermes-android-link-token.
There is no default recipient. Pass --to with a name the link already allows.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path


def token_text() -> str:
    env = os.environ.get("LINK_TOKEN", "").strip()
    if env:
        return env
    named = os.environ.get("LINK_TOKEN_FILE", "").strip()
    candidates = []
    if named:
        candidates.append(Path(named))
    candidates.append(Path.home() / ".hermes-android-link-token")
    candidates.append(Path(__file__).resolve().parent / "state" / "token")
    for path in candidates:
        if path.is_file():
            return path.read_text(encoding="utf-8").strip()
    raise SystemExit("The link token is missing. Finish setup on the phone PC first.")


def endpoint() -> str:
    return os.environ.get("LINK_URL", "http://127.0.0.1:8767").rstrip("/")


def request(method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
    headers = {"X-Link-Token": token_text()}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(endpoint() + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read().decode("utf-8")
            body = json.loads(raw) if raw else {}
            return resp.status, body if isinstance(body, dict) else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            body = {"ok": False, "error": "link refused"}
        if not isinstance(body, dict):
            body = {"ok": False, "error": "link refused"}
        return exc.code, body
    except urllib.error.URLError:
        return 0, {"ok": False, "error": "link is not running"}


def cmd_check() -> int:
    code, body = request("GET", "/health")
    report = {
        "ok": code == 200 and bool(body.get("ok")),
        "phone": body.get("phone") or "android",
        "http": code,
    }
    if body.get("error"):
        report["error"] = body.get("error")
    print(json.dumps(report))
    return 0 if report["ok"] else 1


def cmd_send(who: str, body: str) -> int:
    if not who.strip():
        raise SystemExit("NEED a contact name. Pass --to NAME")
    if not body.strip():
        raise SystemExit("NEED a message.")
    code, result = request("POST", "/send", {"to": who, "body": body})
    report = {
        "sent": bool(result.get("sent")),
        "to": result.get("to") or who,
        "http": code,
    }
    if result.get("error"):
        report["error"] = result.get("error")
    print(json.dumps(report))
    return 0 if report["sent"] else 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in {"-h", "--help"}:
        print("usage: hermes_phone.py --check")
        print("       hermes_phone.py --to NAME --body TEXT")
        print("There is no default recipient.")
        return 0
    if args[0] == "--check":
        return cmd_check()
    who = ""
    body_parts: list[str] = []
    i = 0
    while i < len(args):
        if args[i] == "--to" and i + 1 < len(args):
            who = args[i + 1]
            i += 2
            continue
        if args[i] == "--body" and i + 1 < len(args):
            body_parts.append(args[i + 1])
            i += 2
            continue
        body_parts.append(args[i])
        i += 1
    return cmd_send(who, " ".join(body_parts).strip())


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(0)
