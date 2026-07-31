#!/usr/bin/env python3
"""
Etherlume Pinterest OAuth Setup
-----------------------------------
Einmalig auszuführen, um Access Token + Refresh Token für die Pinterest API
zu erhalten. Startet einen kleinen lokalen Server auf localhost:8085 (muss
exakt der Redirect-URI aus dem Pinterest-Developer-App-Formular entsprechen),
öffnet den Autorisierungs-Link im Browser, fängt den Callback-Code ab und
tauscht ihn gegen die Tokens.

Voraussetzungen (aus dem Pinterest Developer Portal, "My apps" -> "Manage"):
    PINTEREST_APP_ID       -> Umgebungsvariable setzen
    PINTEREST_APP_SECRET   -> Umgebungsvariable setzen

Nutzung:
    python3 pinterest_oauth.py
    python3 pinterest_oauth.py --mock     # simuliert den Callback lokal, ohne echtes Pinterest

Ergebnis:
    Schreibt tokens.json (Access Token, Refresh Token, Ablaufzeit) ins
    aktuelle Verzeichnis. NICHT ins Git-Repo einchecken -> .gitignore prüfen!

Danach:
    Der Access Token aus tokens.json wird als PINTEREST_ACCESS_TOKEN für
    pinterest_publisher.py verwendet. Läuft der Token ab, ruft
    refresh_access_token() automatisch einen neuen ab (Refresh Token hält
    laut Pinterest i.d.R. deutlich länger).
"""

import argparse
import base64
import http.server
import json
import os
import secrets
import sys
import threading
import urllib.parse
import webbrowser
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

REDIRECT_URI = "http://localhost:8085/"
AUTH_URL = "https://www.pinterest.com/oauth/"
TOKEN_URL = "https://api.pinterest.com/v5/oauth/token"
SCOPES = "pins:write,boards:read,pins:read"
TOKENS_PATH = Path("./tokens.json")

# Wird vom lokalen Server befüllt, sobald der Callback reinkommt
_received_code = {"value": None, "state": None}


class CallbackHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)

        if "code" in params:
            _received_code["value"] = params["code"][0]
            _received_code["state"] = params.get("state", [None])[0]
            self.send_response(200)
            self.send_header("Content-type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(
                "<html><body style='font-family:sans-serif;text-align:center;margin-top:80px'>"
                "<h2>✓ Autorisierung erfolgreich</h2>"
                "<p>Du kannst dieses Fenster jetzt schließen und zum Terminal zurückkehren.</p>"
                "</body></html>".encode("utf-8")
            )
        else:
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b"Kein Code empfangen.")

    def log_message(self, format, *args):
        pass  # stiller Server, keine Konsolen-Spam-Logs


def start_local_server():
    server = http.server.HTTPServer(("localhost", 8085), CallbackHandler)
    thread = threading.Thread(target=server.handle_request)  # wartet auf GENAU 1 Request
    thread.start()
    return server, thread


def build_auth_url(app_id: str, state: str) -> str:
    params = {
        "client_id": app_id,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": SCOPES,
        "state": state,
    }
    return f"{AUTH_URL}?{urllib.parse.urlencode(params)}"


def exchange_code_for_tokens(code: str, app_id: str, app_secret: str) -> dict:
    credentials = base64.b64encode(f"{app_id}:{app_secret}".encode()).decode()
    headers = {
        "Authorization": f"Basic {credentials}",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT_URI,
    }
    resp = requests.post(TOKEN_URL, headers=headers, data=data, timeout=30)
    resp.raise_for_status()
    return resp.json()


def refresh_access_token(refresh_token: str, app_id: str, app_secret: str) -> dict:
    """Wird später vom Publisher-Skript aufgerufen, wenn der Access Token abgelaufen ist."""
    credentials = base64.b64encode(f"{app_id}:{app_secret}".encode()).decode()
    headers = {
        "Authorization": f"Basic {credentials}",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    data = {"grant_type": "refresh_token", "refresh_token": refresh_token}
    resp = requests.post(TOKEN_URL, headers=headers, data=data, timeout=30)
    resp.raise_for_status()
    return resp.json()


def save_tokens(token_data: dict):
    TOKENS_PATH.write_text(json.dumps(token_data, indent=2))
    print(f"\n✓ Tokens gespeichert in {TOKENS_PATH.resolve()}")


def run_mock_flow():
    """Simuliert den kompletten Ablauf lokal, ohne echte Pinterest-Zugangsdaten."""
    print("=== MOCK-Modus: simuliere OAuth-Ablauf ohne echtes Pinterest ===\n")
    state = secrets.token_urlsafe(16)
    fake_auth_url = build_auth_url("MOCK_APP_ID", state)
    print(f"1. Autorisierungs-URL, die normalerweise im Browser geöffnet würde:\n   {fake_auth_url}\n")

    server, thread = start_local_server()
    print("2. Lokaler Server läuft auf http://localhost:8085/ und wartet auf Callback...")

    # Simuliert, dass Pinterest den Nutzer mit einem Code zurückschickt
    import time
    time.sleep(0.5)
    fake_callback = f"http://localhost:8085/?code=MOCK_AUTH_CODE_abc123&state={state}"
    resp = requests.get(fake_callback, timeout=5)
    thread.join(timeout=5)

    print(f"3. Callback empfangen. Code: {_received_code['value']}, State-Match: {_received_code['state'] == state}\n")

    print("4. Würde jetzt Code gegen Tokens tauschen (simuliert):")
    fake_token_response = {
        "access_token": "MOCK_ACCESS_TOKEN_xyz",
        "refresh_token": "MOCK_REFRESH_TOKEN_xyz",
        "token_type": "bearer",
        "expires_in": 2592000,
        "scope": SCOPES,
    }
    print(json.dumps(fake_token_response, indent=2))
    save_tokens(fake_token_response)
    print("\n✓ Mock-Durchlauf erfolgreich. Ablauf-Logik funktioniert.")


def run_real_flow():
    app_id = os.environ.get("PINTEREST_APP_ID")
    app_secret = os.environ.get("PINTEREST_APP_SECRET")
    if not app_id or not app_secret:
        print("FEHLER: PINTEREST_APP_ID und PINTEREST_APP_SECRET müssen als Umgebungsvariablen gesetzt sein.")
        sys.exit(1)

    state = secrets.token_urlsafe(16)
    auth_url = build_auth_url(app_id, state)

    server, thread = start_local_server()
    print("Öffne Browser zur Autorisierung...")
    print(f"Falls sich nichts öffnet, diesen Link manuell aufrufen:\n{auth_url}\n")
    webbrowser.open(auth_url)

    print("Warte auf Autorisierung im Browser (bis zu 2 Minuten)...")
    thread.join(timeout=120)

    if not _received_code["value"]:
        print("FEHLER: Kein Code empfangen (Timeout oder Abbruch).")
        sys.exit(1)

    if _received_code["state"] != state:
        print("FEHLER: State-Mismatch — möglicher Sicherheitsvorfall, Abbruch.")
        sys.exit(1)

    print("Code erhalten, tausche gegen Tokens...")
    token_data = exchange_code_for_tokens(_received_code["value"], app_id, app_secret)
    save_tokens(token_data)
    print(f"\nAccess Token läuft ab in {token_data.get('expires_in', '?')} Sekunden.")
    print("PINTEREST_ACCESS_TOKEN für pinterest_publisher.py aus tokens.json entnehmen.")


def main():
    parser = argparse.ArgumentParser(description="Etherlume Pinterest OAuth Setup")
    parser.add_argument("--mock", action="store_true", help="Simuliert den Ablauf ohne echtes Pinterest")
    args = parser.parse_args()

    if args.mock:
        run_mock_flow()
    else:
        run_real_flow()


if __name__ == "__main__":
    main()
