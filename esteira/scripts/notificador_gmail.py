"""Notificador da demonstração: envia pelo Gmail os e-mails que o app da esteira enfileirou.

    DATABRICKS_CONFIG_PROFILE=<perfil> python3 esteira/scripts/notificador_gmail.py --app https://<app>.databricksapps.com

Na demo o envio sai do Gmail de quem roda o script (autenticação do skill google-auth).
Em produção, troque por um serviço de e-mail corporativo (SMTP, SendGrid etc.) chamado pelo app;
as notificações nativas dos jobs (falha e sucesso) continuam valendo em paralelo.
"""

from __future__ import annotations

import argparse
import base64
import json
import subprocess
import time
import urllib.request
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

GOOGLE_AUTH = Path.home() / ".claude/plugins/cache/fe-vibe/fe-google-tools/1.5.9/skills/google-auth/resources/google_auth.py"
QUOTA = "gcp-dev-field-eng-aiapiquota"


def token_databricks() -> str:
    out = subprocess.run(["databricks", "auth", "token", "-o", "json"], capture_output=True, text=True, check=True).stdout
    return json.loads(out)["access_token"]


def token_google() -> str:
    return subprocess.run(["python3", str(GOOGLE_AUTH), "token"], capture_output=True, text=True, check=True).stdout.strip()


def http(method: str, url: str, token: str, body: dict | None = None, extra: dict | None = None) -> dict:
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", **(extra or {})})
    with urllib.request.urlopen(req, timeout=60) as r:
        t = r.read()
        return json.loads(t) if t else {}


def enviar(n: dict, gtoken: str) -> None:
    msg = MIMEMultipart("alternative")
    msg["To"] = ", ".join(n["para"])
    msg["Subject"] = str(Header(n["assunto"], "utf-8"))
    msg.attach(MIMEText("Veja este e-mail num cliente com HTML.", "plain", "utf-8"))
    msg.attach(MIMEText(n["html"], "html", "utf-8"))
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    http("POST", "https://gmail.googleapis.com/gmail/v1/users/me/messages/send", gtoken, {"raw": raw}, {"x-goog-user-project": QUOTA})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", required=True)
    ap.add_argument("--intervalo", type=int, default=10)
    ap.add_argument("--uma-vez", action="store_true")
    a = ap.parse_args()
    while True:
        try:
            dtok = token_databricks()
            pend = http("GET", f"{a.app}/api/notificacoes?pendentes=1", dtok).get("notificacoes", [])
            if pend:
                gtok = token_google()
                for n in reversed(pend):
                    enviar(n, gtok)
                    http("POST", f"{a.app}/api/notificacoes/{n['id']}/enviada", dtok, {})
                    print(time.strftime("%H:%M:%S"), "enviado:", n["assunto"], "->", ", ".join(n["para"]), flush=True)
        except Exception as exc:  # noqa: BLE001
            print(time.strftime("%H:%M:%S"), "erro:", exc, flush=True)
        if a.uma_vez:
            break
        time.sleep(a.intervalo)


if __name__ == "__main__":
    main()
