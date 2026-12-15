"""Comptes et connexion au tableau de bord.

Deux rôles :
- technicien : voit le parc, acquitte les alertes ;
- admin (responsable maintenance) : en plus, réapprend les machines, règle les machines et
  les notifications, gère les comptes.

Mots de passe : jamais stockés en clair (PBKDF2-SHA256, 200 000 itérations, sel aléatoire).
Sessions : jeton aléatoire dans un cookie HttpOnly / SameSite=Strict, valable 12 h ; seule
son empreinte est gardée en base. Les capteurs envoient leurs mesures avec une clé
d'appareil (en-tête X-Device-Key), distincte des comptes.
"""
import hashlib
import hmac
import re
import secrets
import time
from datetime import datetime

from maintenai.storage import Storage

ROLES = ("admin", "technicien")
SESSION_S = 12 * 3600
ITERATIONS = 200_000
MIN_PASSWORD = 8
MAX_FAILURES, LOCK_S = 5, 60  # 5 essais ratés -> compte bloqué 1 minute


class AuthError(Exception):
    """Refus d'accès ou donnée invalide (message affichable à l'utilisateur)."""


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        _, iterations, salt, digest = stored.split("$")
        test = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(test.hex(), digest)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Accounts:
    def __init__(self, storage: Storage):
        self.s = storage
        self._failures: dict[str, list[float]] = {}

    # --- comptes -------------------------------------------------------------------------
    def has_users(self) -> bool:
        return bool(self.s._q("SELECT 1 FROM users LIMIT 1"))

    def users(self) -> list[dict]:
        return [dict(r) for r in self.s._q("SELECT id, username, name, role, created_at FROM users ORDER BY id")]

    def create(self, username: str, name: str, password: str, role: str) -> dict:
        username = (username or "").strip().lower()
        name = re.sub(r"[^\w .'-]", "", name or "", flags=re.UNICODE).strip()[:60]
        if not re.fullmatch(r"[a-z0-9._-]{3,32}", username):
            raise AuthError("Identifiant : 3 à 32 caractères (lettres, chiffres, . _ -).")
        if not name:
            raise AuthError("Nom affiché obligatoire.")
        if role not in ROLES:
            raise AuthError(f"Rôle inconnu : {role}.")
        if len(password or "") < MIN_PASSWORD:
            raise AuthError(f"Mot de passe : au moins {MIN_PASSWORD} caractères.")
        if self.s._q("SELECT 1 FROM users WHERE username = ?", (username,)):
            raise AuthError("Cet identifiant existe déjà.")
        uid = self.s._x("INSERT INTO users(username, name, role, pw_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                        (username, name, role, hash_password(password),
                         datetime.now().isoformat(timespec="seconds"))).lastrowid
        return {"id": uid, "username": username, "name": name, "role": role}

    def delete(self, user_id: int, by: dict) -> None:
        if user_id == by["id"]:
            raise AuthError("Vous ne pouvez pas supprimer votre propre compte.")
        target = self.s._q("SELECT role FROM users WHERE id = ?", (user_id,))
        if not target:
            raise AuthError("Compte inconnu.")
        if target[0]["role"] == "admin" and len(self.s._q("SELECT 1 FROM users WHERE role = 'admin'")) <= 1:
            raise AuthError("Il faut garder au moins un administrateur.")
        self.s._x("DELETE FROM users WHERE id = ?", (user_id,))

    def set_password(self, user_id: int, password: str) -> None:
        if len(password or "") < MIN_PASSWORD:
            raise AuthError(f"Mot de passe : au moins {MIN_PASSWORD} caractères.")
        self.s._x("UPDATE users SET pw_hash = ? WHERE id = ?", (hash_password(password), user_id))
        self.s._x("DELETE FROM sessions WHERE user_id = ?", (user_id,))  # déconnecte partout

    # --- connexion -----------------------------------------------------------------------
    def login(self, username: str, password: str) -> tuple[str, dict]:
        key = (username or "").strip().lower()
        now = time.time()
        recent = [t for t in self._failures.get(key, []) if now - t < LOCK_S]
        if len(recent) >= MAX_FAILURES:
            raise AuthError("Trop d'essais : réessayez dans une minute.")
        rows = self.s._q("SELECT * FROM users WHERE username = ?", (key,))
        if not rows or not check_password(password or "", rows[0]["pw_hash"]):
            self._failures[key] = recent + [now]
            raise AuthError("Identifiant ou mot de passe incorrect.")
        self._failures.pop(key, None)
        token = secrets.token_urlsafe(32)
        self.s._x("DELETE FROM sessions WHERE expires_at < ?", (now,))
        self.s._x("INSERT INTO sessions(token_hash, user_id, expires_at) VALUES (?, ?, ?)",
                  (_token_hash(token), rows[0]["id"], now + SESSION_S))
        return token, self._public(rows[0])

    def logout(self, token: str | None) -> None:
        if token:
            self.s._x("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))

    def user_for(self, token: str | None) -> dict | None:
        if not token:
            return None
        rows = self.s._q("SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id "
                         "WHERE s.token_hash = ? AND s.expires_at > ?", (_token_hash(token), time.time()))
        return self._public(rows[0]) if rows else None

    @staticmethod
    def _public(row) -> dict:
        return {"id": row["id"], "username": row["username"], "name": row["name"], "role": row["role"]}

    # --- clé des appareils (capteurs, ESP32, simulateur) ---------------------------------
    def device_key(self) -> str:
        key = self.s.get_setting("device_key")
        if not key:
            key = secrets.token_urlsafe(24)
            self.s.set_setting("device_key", key)
        return key

    def new_device_key(self) -> str:
        self.s.set_setting("device_key", None)
        return self.device_key()

    def check_device(self, key: str | None) -> bool:
        return bool(key) and hmac.compare_digest(key, self.device_key())
