#!/usr/bin/env python3
"""Zet alle Tado-kamers uit zolang jij weg bent, en hervat het schema als je thuiskomt.

"Jij" is de ingelogde Tado-gebruiker. Alleen telefoons van dat account met
locatievoorziening aan tellen mee. Een telefoon die thuis blijft liggen houdt
het huis op het schema. Een telefoon zonder verse locatie telt niet als "weg".

Eerste keer dat het script je thuis ziet, verandert het niets. Zo blijft een
handmatige stand (bijvoorbeeld de woonkamer uit) staan. Pas na een echte
overgang weg -> thuis wordt het schema hervat.

Het refresh-token van Tado wisselt bij elk gebruik. Dit script bewaart het in
hetzelfde bestand als het eerdere Shelly-script, zodat dat token geldig blijft.

Eenmalig:

  python3 tado_away.py --dry-run
  python3 tado_away.py

Cron, elke twee minuten:

  */2 * * * * /usr/bin/python3 /pad/tado_away.py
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
from pathlib import Path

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


def presence_from_devices(devices: list[dict], owner_name: str) -> tuple[str, list[str]]:
    """Bepaal home, away of unknown voor de telefoons van owner_name.

    home: minstens één verse locatie is thuis.
    away: elke telefoon met locatie-aan heeft een verse locatie en die is weg.
    unknown: geen bruikbare telefoon, of een locatie is te oud om "weg" te vertrouwen.
    """
    mine = []
    for device in devices:
        if device.get("ownerName") != owner_name:
            continue
        settings = device.get("settings") or {}
        if not settings.get("geoTrackingEnabled"):
            continue
        mine.append(device)
    if not mine:
        return "unknown", []

    labels = []
    seen_home = False
    seen_stale = False
    seen_away = False
    for device in mine:
        label = device.get("name") or "telefoon"
        location = device.get("location") or {}
        if not location or location.get("stale"):
            seen_stale = True
            labels.append(f"{label}: locatie verouderd")
            continue
        if location.get("atHome"):
            seen_home = True
            labels.append(f"{label}: thuis")
        else:
            seen_away = True
            labels.append(f"{label}: weg")
    if seen_home:
        return "home", labels
    if seen_stale or not seen_away:
        return "unknown", labels
    return "away", labels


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
    print(f"account {owner}")
    print(f"huis-stand {home_state.get('presence')} ({locked}), script kijkt naar jouw telefoons")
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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="alleen printen, Tado niet wijzigen")
    parser.add_argument("--loop", action="store_true", help="blijf draaien")
    parser.add_argument("--interval", type=int, default=int(os.environ.get("INTERVAL", "120")))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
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
