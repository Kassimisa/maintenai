"""Notifications : prévenir le technicien sans qu'il ait à regarder le tableau de bord.

Canaux :
- e-mail (SMTP : Gmail, Outlook, serveur de l'usine…) ;
- webhook : message JSON envoyé à une adresse web. Compatible n8n, Slack, Microsoft Teams,
  ou tout outil capable de recevoir un webhook (et de relayer en SMS / WhatsApp).

Événements : nouvelle alerte, alerte qui réapparaît, capteur figé, prévision de panne,
machine hors ligne. Un même événement pour une même machine n'est envoyé qu'une fois toutes
les 10 minutes (pas d'avalanche de messages). Envoi en arrière-plan : la surveillance n'attend
jamais un serveur de messagerie lent.
"""
import queue
import smtplib
import ssl
import threading
import time
from email.message import EmailMessage
from urllib.parse import urlparse

import requests

EVENTS = {
    "alert": "Nouvelle alerte",
    "reopen": "Alerte qui réapparaît",
    "frozen": "Capteur figé",
    "forecast": "Prévision de panne",
    "offline": "Machine hors ligne",
}
REPEAT_S = 600
SECRET_MASK = "••••••••"

DEFAULT = {
    "email": {"enabled": False, "host": "", "port": 587, "security": "starttls", "username": "",
              "password": "", "sender": "", "recipients": []},
    "webhook": {"enabled": False, "url": "", "format": "json"},
    "events": {k: True for k in EVENTS},
    "dashboard_url": "",
}


def merge(current: dict, update: dict) -> dict:
    """Applique une modification venant du tableau de bord (mot de passe masqué = inchangé)."""
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULT.items()}
    for part in ("email", "webhook", "events"):
        out[part].update((current or {}).get(part, {}))
        out[part].update((update or {}).get(part, {}))
    out["dashboard_url"] = (update or {}).get("dashboard_url", (current or {}).get("dashboard_url", ""))
    if out["email"].get("password") == SECRET_MASK:
        out["email"]["password"] = (current or {}).get("email", {}).get("password", "")
    validate(out)
    return out


def validate(cfg: dict) -> None:
    mail, hook = cfg["email"], cfg["webhook"]
    if isinstance(mail.get("recipients"), str):
        mail["recipients"] = [r.strip() for r in mail["recipients"].replace(";", ",").split(",") if r.strip()]
    if mail["enabled"]:
        if not mail["host"] or not mail["recipients"] or not mail["sender"]:
            raise ValueError("E-mail : serveur, expéditeur et au moins un destinataire sont obligatoires.")
        if mail["security"] not in ("starttls", "ssl", "none"):
            raise ValueError("E-mail : sécurité starttls, ssl ou none.")
        mail["port"] = int(mail["port"])
    if hook["enabled"]:
        url = urlparse(hook["url"])
        if url.scheme not in ("http", "https") or not url.netloc:
            raise ValueError("Webhook : adresse http(s):// invalide.")
        if hook["format"] not in ("json", "slack", "teams"):
            raise ValueError("Webhook : format json, slack ou teams.")


def public(cfg: dict) -> dict:
    """Réglages renvoyés au navigateur : le mot de passe n'en sort jamais."""
    out = merge(cfg or {}, {}) if cfg else merge({}, {})
    if out["email"]["password"]:
        out["email"]["password"] = SECRET_MASK
    return out


def send_email(cfg: dict, subject: str, text: str) -> None:
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, cfg["sender"], ", ".join(cfg["recipients"])
    msg.set_content(text)
    ctx = ssl.create_default_context()
    if cfg["security"] == "ssl":
        server = smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=15, context=ctx)
    else:
        server = smtplib.SMTP(cfg["host"], cfg["port"], timeout=15)
    with server:
        if cfg["security"] == "starttls":
            server.starttls(context=ctx)
        if cfg.get("username"):
            server.login(cfg["username"], cfg.get("password", ""))
        server.send_message(msg)


def send_webhook(cfg: dict, event: str, machine: str, title: str, text: str, data: dict) -> None:
    if cfg["format"] == "slack":
        body = {"text": f"*{title}*\n{text}"}
    elif cfg["format"] == "teams":
        body = {"title": title, "text": text}
    else:
        body = {"source": "MaintenAI", "event": event, "machine": machine, "title": title,
                "text": text, "data": data, "sent_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    r = requests.post(cfg["url"], json=body, timeout=10)
    r.raise_for_status()


class Notifier:
    def __init__(self, get_config, log=print):
        self.get_config = get_config  # fonction : réglages à jour (modifiables depuis le tableau de bord)
        self.log = log
        self._last: dict[tuple[str, str], float] = {}
        self._queue: queue.Queue = queue.Queue(maxsize=500)
        threading.Thread(target=self._worker, daemon=True, name="notifications").start()

    def notify(self, event: str, machine: str, title: str, text: str, data: dict | None = None) -> bool:
        """Met un message en file d'envoi. Renvoie False s'il est ignoré (désactivé / répété)."""
        cfg = merge(self.get_config() or {}, {})
        if not cfg["events"].get(event, False) or not (cfg["email"]["enabled"] or cfg["webhook"]["enabled"]):
            return False
        key, now = (machine, event), time.monotonic()
        if now - self._last.get(key, -REPEAT_S) < REPEAT_S:
            return False
        self._last[key] = now
        try:
            self._queue.put_nowait((cfg, event, machine, title, text, data or {}))
        except queue.Full:
            return False
        return True

    def send_now(self, cfg: dict, event: str, machine: str, title: str, text: str,
                 data: dict | None = None) -> dict:
        """Envoie immédiatement sur chaque canal actif ; renvoie le résultat par canal."""
        if cfg.get("dashboard_url"):
            text += f"\n\nTableau de bord : {cfg['dashboard_url']}"
        out = {}
        if cfg["email"]["enabled"]:
            try:
                send_email(cfg["email"], f"[MaintenAI] {title}", text)
                out["email"] = "envoyé"
            except Exception as exc:  # serveur injoignable, identifiants refusés…
                out["email"] = f"échec : {exc}"
        if cfg["webhook"]["enabled"]:
            try:
                send_webhook(cfg["webhook"], event, machine, title, text, data or {})
                out["webhook"] = "envoyé"
            except Exception as exc:
                out["webhook"] = f"échec : {exc}"
        return out

    def _worker(self) -> None:
        while True:
            cfg, event, machine, title, text, data = self._queue.get()
            result = self.send_now(cfg, event, machine, title, text, data)
            failed = {k: v for k, v in result.items() if v != "envoyé"}
            if failed:
                self.log(f"[{machine}] ✉️  notification non envoyée : {failed}")
