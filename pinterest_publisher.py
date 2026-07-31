#!/usr/bin/env python3
"""
Etherlume Pinterest Publisher
--------------------------------
Läuft täglich (z.B. per Cron / Claude Code Routine) und verarbeitet die
Notion-Datenbank "Etherlume Pinterest Pins": nimmt sich Einträge mit
Status "Geplant", postet sie über die Pinterest API, setzt den Status
danach auf "Gepostet".

Trennt bewusst CONTENT-ERZEUGUNG (pin_generator.py, läuft bei jedem
Bundle) von PUBLISHING-TEMPO (dieses Skript, läuft 1x/Tag, postet nur
N Pins) -- das ist der Kern der ganzen Automatisierung.

Benötigte Umgebungsvariablen (lokal setzen, NIEMALS in Notion/Chat):
    NOTION_API_KEY        -> Notion-Integration-Token
    PINTEREST_ACCESS_TOKEN -> OAuth Access Token mit Scope pins:write, boards:read

Nutzung:
    python3 pinterest_publisher.py --limit 2
    python3 pinterest_publisher.py --limit 2 --dry-run     # nichts wird wirklich gepostet
    python3 pinterest_publisher.py --limit 2 --mock        # nutzt lokale Testdaten statt echter APIs

Cron-Beispiel (täglich 10:00 Uhr):
    0 10 * * * cd /pfad/zu/etherlume-automation && python3 pinterest_publisher.py --limit 2 >> publisher.log 2>&1
"""

import argparse
import json
import os
import random
import sys
from datetime import datetime, date
from pathlib import Path

try:
    import requests
except ImportError:
    print("Bitte installieren: pip3 install requests --break-system-packages")
    sys.exit(1)

try:
    from dotenv import load_dotenv
    load_dotenv()  # liest automatisch die .env-Datei im selben Ordner ein
except ImportError:
    print("Hinweis: python-dotenv nicht installiert -- .env wird nicht automatisch geladen.")
    print("Installieren mit: pip3 install python-dotenv --break-system-packages\n")

# ---------------------------------------------------------------------------
# KONFIGURATION
# ---------------------------------------------------------------------------

NOTION_DB_ID = "e7b6357d-8ceb-4eb3-b491-eaf061f8b4d3"  # Etherlume Pinterest Pins
NOTION_VERSION = "2022-06-28"
NOTION_API_BASE = "https://api.notion.com/v1"
PINTEREST_API_BASE = "https://api.pinterest.com/v5"

# Board-IDs -- HIER EINTRAGEN, sobald die Pinnwände auf Pinterest erstellt sind
NICHE_TO_BOARD_ID = {
    "Psychedelic Standard": "TODO_BOARD_ID_PSYCHEDELIC",
    "Pilzwesen": "TODO_BOARD_ID_MUSHROOM",
    "Wissen & Bewusstsein": "TODO_BOARD_ID_CONSCIOUSNESS",
}

MOCK_DATA_PATH = Path("./mock_notion_pins.json")


# ---------------------------------------------------------------------------
# NOTION
# ---------------------------------------------------------------------------

def notion_headers():
    key = os.environ.get("NOTION_API_KEY")
    if not key:
        raise RuntimeError("NOTION_API_KEY nicht gesetzt")
    return {
        "Authorization": f"Bearer {key}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }


def query_pending_pins(limit: int, mock: bool):
    """Holt Einträge mit Status 'Geplant', älteste zuerst."""
    if mock:
        if not MOCK_DATA_PATH.exists():
            raise RuntimeError(f"Mock-Datei fehlt: {MOCK_DATA_PATH}")
        data = json.loads(MOCK_DATA_PATH.read_text())
        pending = [p for p in data if p["status"] == "Geplant"]
        pending.sort(key=lambda p: p["created"])
        return pending[:limit]

    url = f"{NOTION_API_BASE}/databases/{NOTION_DB_ID}/query"
    payload = {
        "filter": {"property": "Status", "select": {"equals": "Geplant"}},
        "sorts": [{"property": "Erstellt", "direction": "ascending"}],
        "page_size": limit,
    }
    resp = requests.post(url, headers=notion_headers(), json=payload, timeout=30)
    resp.raise_for_status()
    results = resp.json().get("results", [])

    pins = []
    for page in results:
        props = page["properties"]
        pins.append({
            "page_id": page["id"],
            "title": _rich_text(props.get("Pin-Titel")),
            "niche": _select(props.get("Nische")),
            "image_url": _url(props.get("Bild-Quelle (GitHub)")),
            "target_link": _url(props.get("Ziel-Link")),
            "description": _rich_text(props.get("Notizen")) or "",
            "status": _select(props.get("Status")),
            "created": page.get("created_time", ""),
        })
    return pins


def _rich_text(prop):
    if not prop:
        return ""
    arr = prop.get("title") or prop.get("rich_text") or []
    return "".join(t.get("plain_text", "") for t in arr)


def _select(prop):
    if not prop or not prop.get("select"):
        return ""
    return prop["select"].get("name", "")


def _url(prop):
    if not prop:
        return ""
    return prop.get("url") or ""


def update_notion_status(page_id: str, status: str, post_date: str, mock: bool, dry_run: bool):
    if mock:
        data = json.loads(MOCK_DATA_PATH.read_text())
        for p in data:
            if p["page_id"] == page_id:
                p["status"] = status
                p["post_date"] = post_date
        MOCK_DATA_PATH.write_text(json.dumps(data, indent=2))
        return

    if dry_run:
        return

    url = f"{NOTION_API_BASE}/pages/{page_id}"
    payload = {
        "properties": {
            "Status": {"select": {"name": status}},
            "Post-Datum": {"date": {"start": post_date}},
        }
    }
    resp = requests.patch(url, headers=notion_headers(), json=payload, timeout=30)
    resp.raise_for_status()


# ---------------------------------------------------------------------------
# PINTEREST
# ---------------------------------------------------------------------------

def post_pin_to_pinterest(pin: dict, mock: bool, dry_run: bool):
    board_id = NICHE_TO_BOARD_ID.get(pin["niche"])
    if not board_id or board_id.startswith("TODO_"):
        raise RuntimeError(f"Keine Board-ID für Nische '{pin['niche']}' hinterlegt")

    payload = {
        "board_id": board_id,
        "title": pin["title"][:100],           # Pinterest-Limit
        "description": pin["description"][:500],
        "link": pin["target_link"] or None,
        "media_source": {
            "source_type": "image_url",
            "url": pin["image_url"],
        },
    }

    if mock or dry_run:
        print(f"  [SIMULIERT] Würde posten an Board '{pin['niche']}' ({board_id}): {payload['title']}")
        return {"id": "mock_pin_id_" + pin["page_id"][:8]}

    token = os.environ.get("PINTEREST_ACCESS_TOKEN")
    if not token:
        raise RuntimeError("PINTEREST_ACCESS_TOKEN nicht gesetzt")

    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    resp = requests.post(f"{PINTEREST_API_BASE}/pins", headers=headers, json=payload, timeout=30)
    resp.raise_for_status()
    return resp.json()


# ---------------------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Etherlume Pinterest Publisher")
    parser.add_argument("--limit", type=int, default=None, help="Max. Pins pro Lauf (Standard: zufaellig 2 oder 3)")
    parser.add_argument("--dry-run", action="store_true", help="Ruft echte APIs auf, postet aber nicht wirklich / schreibt nicht zurück")
    parser.add_argument("--mock", action="store_true", help="Nutzt lokale Testdaten statt Notion/Pinterest-APIs")
    args = parser.parse_args()

    if args.limit is None:
        args.limit = random.choice([2, 3])  # wirkt organischer als immer exakt gleich viel

    print(f"=== Etherlume Pinterest Publisher — {datetime.now().isoformat(timespec='seconds')} ===")
    mode = "MOCK" if args.mock else ("DRY-RUN" if args.dry_run else "LIVE")
    print(f"Modus: {mode} | Limit: {args.limit}")

    try:
        pins = query_pending_pins(args.limit, args.mock)
    except Exception as e:
        print(f"FEHLER beim Abrufen der Notion-Warteschlange: {e}")
        sys.exit(1)

    if not pins:
        print("Keine Pins mit Status 'Geplant' gefunden. Nichts zu tun.")
        return

    print(f"{len(pins)} Pin(s) in der Warteschlange gefunden:\n")

    today = date.today().isoformat()
    success_count = 0

    for pin in pins:
        print(f"→ {pin['title']} (Nische: {pin['niche']})")
        try:
            result = post_pin_to_pinterest(pin, args.mock, args.dry_run)
            update_notion_status(pin["page_id"], "Gepostet", today, args.mock, args.dry_run)
            print(f"  ✓ Gepostet (Pinterest-ID: {result.get('id', '?')}), Notion-Status aktualisiert\n")
            success_count += 1
        except Exception as e:
            print(f"  ✗ FEHLER: {e} — Eintrag bleibt 'Geplant', wird beim nächsten Lauf erneut versucht\n")

    print(f"Fertig: {success_count}/{len(pins)} erfolgreich gepostet.")


if __name__ == "__main__":
    main()