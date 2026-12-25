#!/usr/bin/env python3
"""Write protection for the order automation.

Everything that can place a Libri order or change a TikTok shipment goes through
this module. The default is read-only. See docs/hybrid-automation.md.
"""
from __future__ import annotations

import contextlib
import os
import re
import urllib.parse
import urllib.request

KILL_SWITCH_VAR = "ORDER_AUTOMATION_KILL_SWITCH"
LIVE_VAR = "ORDER_AUTOMATION_LIVE"
CONFIRM_VAR = "ORDER_AUTOMATION_CONFIRM"
CONFIRM_PHRASE = "LIVE"

# TikTok endpoints that use POST but only read.
TIKTOK_READ_POSTS = {"/order/202309/orders/search"}


class WriteBlocked(RuntimeError):
    """A write was attempted while writes are not allowed."""


def kill_switch_engaged(environ: dict | None = None) -> bool:
    """Fail closed: any value except empty/off/false/0/no stops the automation."""
    value = (environ if environ is not None else os.environ).get(KILL_SWITCH_VAR, "")
    return str(value).strip().casefold() not in {"", "off", "false", "0", "no"}


def live_refusal_reason(environ: dict | None = None) -> str:
    """Empty string means live writes are permitted by the environment."""
    env = environ if environ is not None else os.environ
    if kill_switch_engaged(env):
        return f"kill switch {KILL_SWITCH_VAR} is engaged"
    if str(env.get(LIVE_VAR, "")).strip() != "true":
        return f"{LIVE_VAR} is not 'true'"
    if str(env.get(CONFIRM_VAR, "")).strip() != CONFIRM_PHRASE:
        return f"{CONFIRM_VAR} is not '{CONFIRM_PHRASE}'"
    return ""


def require_live_writes(action: str) -> None:
    reason = live_refusal_reason()
    if reason:
        raise WriteBlocked(f"Refusing to {action}: {reason}. No write was performed.")


def mask_id(value: object) -> str:
    text = str(value or "").strip()
    return "…" + text[-6:] if len(text) > 6 else (text or "?")


def sanitize(value: object) -> str:
    """Mask long identifiers (order, package, tracking numbers); keep EANs."""
    text = " ".join(str(value or "").split())
    text = re.sub(r"(?<!\d)(?!97[89]\d{10}(?!\d))\d{10,}", lambda m: mask_id(m.group(0)), text)
    return text[:200]


class Gate:
    """Writes are allowed only inside `with gate.writes():` of a live run."""

    def __init__(self, live: bool):
        self.live = live
        self.open = False
        self.blocked = 0

    @contextlib.contextmanager
    def writes(self):
        if not self.live:
            raise WriteBlocked("Shadow mode: writes cannot be enabled.")
        require_live_writes("enable writes")
        self.open = True
        try:
            yield
        finally:
            self.open = False

    def check(self, what: str) -> None:
        if not self.open:
            self.blocked += 1
            raise WriteBlocked(f"Blocked write outside a live write window: {what}")


class GuardedOpener:
    """Libri session that rejects every non-GET request unless the gate is open.

    Login happens before the session is wrapped. Requests to the bare host are
    rewritten to www, because the redirect there drops POST bodies.
    """

    def __init__(self, opener, gate: Gate):
        self._opener = opener
        self._gate = gate

    def open(self, request, data=None, timeout=60):
        if isinstance(request, str):
            request = urllib.request.Request(request, data=data)
        url = request.full_url
        parsed = urllib.parse.urlsplit(url)
        if parsed.netloc.casefold() == "mein.libri.de":
            request.full_url = urllib.parse.urlunsplit(parsed._replace(netloc="www.mein.libri.de"))
        if request.get_method() != "GET":
            self._gate.check(f"Libri {request.get_method()} {parsed.path}")
        return self._opener.open(request, timeout=timeout)


def guard_tiktok(client, gate: Gate):
    """Wrap client.request so only known reads pass while the gate is closed."""
    original = client.request

    def request(method, path, params=None, body=None, retry_alt_signature=True):
        verb = method.upper()
        is_read = verb == "GET" or (verb == "POST" and path in TIKTOK_READ_POSTS)
        if not is_read:
            gate.check(f"TikTok {verb} {path}")
            retry_alt_signature = False  # never repeat a write
        return original(method, path, params=params, body=body, retry_alt_signature=retry_alt_signature)

    client.request = request
    return client
