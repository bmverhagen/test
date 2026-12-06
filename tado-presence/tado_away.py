#!/usr/bin/env python3
"""Zet alle Tado-kamers uit als Annejet én de iPhone 13 van Bas weg zijn.

De iPhone 17 telt niet mee, ook niet als die van Bas is en locatie aan heeft.
Uit alleen als beide vereiste telefoons een verse locatie hebben en weg zijn.
Is één van de twee thuis, dan geldt het huis als thuis. Een ontbrekende of
verouderde locatie zet de verwarming niet uit.

Eerste keer dat het script thuis ziet, verandert het niets. Het schema wordt
alleen hervat bij de overgang weg -> thuis.

Het refresh-token van Tado wisselt bij elk gebruik en staat in STATE_FILE.

Draaiend, elke 2 minuten:

  python3 tado_away.py --loop --interval 120
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TADO_CLIENT_ID = "1bb50063-6b0c-4d11-bd99-387f4a91cc46"
DEFAULT_TOKEN_URL = "https://login.tado.com/oauth2/token"
DEFAULT_API_BASE = "https://my.tado.com/api/v2"
DEFAULT_HOPS = "https://hops.tado.com"
DEFAULT_STATE = Path.home() / ".tado-shelly-state.json"


class HttpFailure(Exception):
    def __init__(self, status: int, method: str, url: str, body: str):
        self.status = status
        super().__init__(f"HTTP {status} {method} {url}\n{body}")


def request_json(method: str, url: str, headers: dict | None = None, form: dict | None = None, payload: dict | None = None, timeout: float = 20):
    data = None
    hdrs = {"Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        hdrs["Content-Type"] = "application/x-www-form-urlencoded"
    elif payload is not None:
        data = json.dumps(payload).encode()
        hdrs["Content-Type"] = "application/json"
    elif method == "POST":
        data = b""
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:500]
        raise HttpFailure(exc.code, method, url, detail) from exc


def load_state(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n")
    tmp.replace(path)


def _is_annejet(device: dict) -> bool:
    return "annejet" in (device.get("ownerName") or "").lower()


def _is_bas_iphone_13(device: dict) -> bool:
    name = device.get("name") or ""
    owner = (device.get("ownerName") or "").lower()
    if "17" in name:
        return False
    return "bas" in owner and "13" in name


def _is_iphone_17(device: dict) -> bool:
    return "17" in (device.get("name") or "")


def _phone_status(device: dict) -> str:
    """home, away of unknown voor één toestel."""
    settings = device.get("settings") or {}
    if not settings.get("geoTrackingEnabled"):
        return "unknown"
    location = device.get("location") or {}
    if not location or location.get("stale") or location.get("atHome") is None:
        return "unknown"
    return "home" if location.get("atHome") else "away"


def presence_from_devices(devices: list[dict], owner_name: str | None = None) -> tuple[str, list[str]]:
    """Weg alleen als Annejet én de iPhone 13 van Bas allebei vers én weg zijn.

    owner_name blijft in de handtekening zodat oudere aanroepen niet breken.
    De iPhone 17 wordt nooit gebruikt.
    """
    del owner_name
    labels = []
    for device in devices:
        if _is_iphone_17(device):
            labels.append(f"{device.get('name') or 'iPhone 17'}: genegeerd")
    annejet = [device for device in devices if _is_annejet(device)]
    iphone_13 = [device for device in devices if _is_bas_iphone_13(device)]

    def describe(group: list[dict], who: str) -> str:
        if not group:
            labels.append(f"{who}: niet gevonden")
            return "unknown"
        statuses = [_phone_status(device) for device in group]
        for device, status in zip(group, statuses):
            name = device.get("name") or who
            if status == "home":
                labels.append(f"{name} ({who}): thuis")
            elif status == "away":
                labels.append(f"{name} ({who}): weg")
            else:
                labels.append(f"{name} ({who}): locatie onbekend")
        if any(status == "home" for status in statuses):
            return "home"
        if statuses and all(status == "away" for status in statuses):
            return "away"
        return "unknown"

    annejet_state = describe(annejet, "Annejet")
    iphone_13_state = describe(iphone_13, "iPhone 13")
    if annejet_state == "away" and iphone_13_state == "away":
        return "away", labels
    if annejet_state == "home" or iphone_13_state == "home":
        return "home", labels
    return "unknown", labels


def action_for(presence: str, last: str | None) -> str:
    """off, resume of none. Hervatten alleen bij de overgang weg -> thuis."""
    if presence == "away":
        return "off"
    if presence == "home" and last == "away":
        return "resume"
    return "none"


def room_needs_off(room: dict) -> bool:
    setting = room.get("setting") or {}
    termination = (room.get("manualControlTermination") or {}).get("type")
    return not (setting.get("power") == "OFF" and termination == "MANUAL")


def refresh_access_token(token_url: str, refresh_token: str) -> dict:
    return request_json(
        "POST",
        token_url,
        form={
            "client_id": TADO_CLIENT_ID,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        },
    )


def auth_headers(access_token: str) -> dict:
    return {"Authorization": f"Bearer {access_token}"}


def turn_room_off(hops: str, access_token: str, home_id: str, room_id: int) -> None:
    request_json(
        "POST",
        f"{hops}/homes/{home_id}/rooms/{room_id}/manualControl?ngsw-bypass=true",
        headers=auth_headers(access_token),
        payload={
            "setting": {"power": "OFF", "isBoost": False, "temperature": None},
            "termination": {"type": "MANUAL"},
        },
    )


def resume_schedule(hops: str, access_token: str, home_id: str) -> None:
    request_json(
        "POST",
        f"{hops}/homes/{home_id}/quickActions/resumeSchedule?ngsw-bypass=true",
        headers=auth_headers(access_token),
    )


def run_once(dry_run: bool) -> int:
    state_path = Path(os.environ.get("STATE_FILE", DEFAULT_STATE))
    token_url = os.environ.get("TADO_TOKEN_URL", DEFAULT_TOKEN_URL)
    api_base = os.environ.get("TADO_API_BASE", DEFAULT_API_BASE).rstrip("/")
    hops = os.environ.get("TADO_HOPS", DEFAULT_HOPS).rstrip("/")
    state = load_state(state_path)
    refresh_token = state.get("refresh_token") or os.environ.get("TADO_REFRESH_TOKEN")
    if not refresh_token:
        print(f"Geen Tado-token. Zet TADO_REFRESH_TOKEN of laat het token in {state_path} staan.", file=sys.stderr)
        return 2

    try:
        token = refresh_access_token(token_url, refresh_token)
    except HttpFailure as exc:
        print(str(exc), file=sys.stderr)
        return 1
    access_token = token.get("access_token")
    if not access_token:
        print("Geen access_token van Tado.", file=sys.stderr)
        return 1
    rotated = token.get("refresh_token")
    if rotated:
        state["refresh_token"] = rotated
        save_state(state_path, state)

    headers = auth_headers(access_token)
    try:
        me = request_json("GET", f"{api_base}/me", headers=headers)
        homes = me.get("homes") or []
        home_id = os.environ.get("TADO_HOME_ID") or (str(homes[0]["id"]) if homes else "")
        if not home_id:
            print("Geen home-id.", file=sys.stderr)
            return 1
        devices = request_json("GET", f"{api_base}/homes/{home_id}/mobileDevices", headers=headers)
        home_state = request_json("GET", f"{api_base}/homes/{home_id}/state", headers=headers)
        rooms = request_json("GET", f"{hops}/homes/{home_id}/rooms?ngsw-bypass=true", headers=headers)
    except HttpFailure as exc:
        print(str(exc), file=sys.stderr)
        return 1

    owner = me.get("name") or ""
    presence, labels = presence_from_devices(devices, owner)
    last = state.get("presence_mode")
    action = action_for(presence, last if isinstance(last, str) else None)
    prefix = "dry-run: " if dry_run else ""
    locked = "vastgezet" if home_state.get("presenceLocked") else "automatisch"
    now = datetime.now(ZoneInfo("Europe/Amsterdam")).strftime("%Y-%m-%d %H:%M")
    print(f"{now} Europe/Amsterdam")
    print(f"account {owner}")
    print(f"huis-stand {home_state.get('presence')} ({locked}), regel: Annejet én iPhone 13 weg. iPhone 17 telt niet mee")
    for label in labels:
        print(f"  {label}")
    if not labels:
        print("  geen telefoon van dit account met locatie aan")
    print(f"aanwezigheid {presence}, vorige {last or 'onbekend'}, actie {action}")

    if action == "off":
        changed = 0
        for room in rooms:
            name = (room.get("name") or str(room.get("id"))).strip()
            if not room_needs_off(room):
                print(f"{prefix}{name}: blijft uit")
                continue
            changed += 1
            if dry_run:
                print(f"{prefix}{name}: zou uit gezet worden")
                continue
            try:
                turn_room_off(hops, access_token, home_id, int(room["id"]))
            except HttpFailure as exc:
                print(f"{name}: {exc}", file=sys.stderr)
                return 1
            print(f"{name}: uit")
        if not dry_run:
            state["presence_mode"] = "away"
            save_state(state_path, state)
        print(f"{prefix}weg: {changed} kamer(s) uit gezet, de rest stond al uit")
        return 0

    if action == "resume":
        if dry_run:
            print(f"{prefix}thuis gekomen: schema zou hervat worden")
            return 0
        try:
            resume_schedule(hops, access_token, home_id)
        except HttpFailure as exc:
            print(str(exc), file=sys.stderr)
            return 1
        state["presence_mode"] = "home"
        save_state(state_path, state)
        print("thuis: schema hervat")
        return 0

    if presence == "unknown":
        print("geen wijziging: locatie is niet zeker genoeg om het huis om te zetten")
        return 0
    print("thuis: geen wijziging. Het schema wordt hervat zodra je eerst weg bent geweest en weer thuiskomt.")
    return 0


def login_and_save() -> int:
    """Eenmalig inloggen. Het refresh-token komt in STATE_FILE, niet op het scherm."""
    state_path = Path(os.environ.get("STATE_FILE", DEFAULT_STATE))
    started = request_json(
        "POST",
        "https://login.tado.com/oauth2/device_authorize",
        form={"client_id": TADO_CLIENT_ID, "scope": "offline_access"},
    )
    url = started.get("verification_uri_complete") or started.get("verification_uri")
    print(f"Open deze link en log in: {url}")
    print(f"Code: {started.get('user_code')}")
    interval = int(started.get("interval") or 5)
    deadline = time.time() + int(started.get("expires_in") or 300)
    while time.time() < deadline:
        time.sleep(interval)
        try:
            token = request_json(
                "POST",
                DEFAULT_TOKEN_URL,
                form={
                    "client_id": TADO_CLIENT_ID,
                    "device_code": started["device_code"],
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                },
            )
        except HttpFailure as exc:
            if exc.status in {400, 428}:
                continue
            print(str(exc), file=sys.stderr)
            return 1
        if token.get("refresh_token"):
            state = load_state(state_path)
            state["refresh_token"] = token["refresh_token"]
            save_state(state_path, state)
            try:
                state_path.chmod(0o600)
            except OSError:
                pass
            print(f"Ingelogd. Token staat in {state_path}")
            return 0
    print("De link is verlopen. Start --login opnieuw.", file=sys.stderr)
    return 1


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="alleen printen, Tado niet wijzigen")
    parser.add_argument("--loop", action="store_true", help="blijf draaien")
    parser.add_argument("--login", action="store_true", help="eenmalig inloggen op deze computer")
    parser.add_argument("--interval", type=int, default=int(os.environ.get("INTERVAL", "120")))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.login:
        return login_and_save()
    if not args.loop:
        return run_once(args.dry_run)
    while True:
        started = time.time()
        code = run_once(args.dry_run)
        if code == 2:
            return code
        wait = max(0, args.interval - int(time.time() - started))
        time.sleep(wait)


if __name__ == "__main__":
    raise SystemExit(main())
