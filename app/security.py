"""Token- und Code-Erzeugung für das Benutzerportal (TB-2, ADR-0003).

Gerätetokens entstehen zufällig (secrets, 32 Bytes), werden nie im
Klartext gespeichert und stets als SHA256-Hash abgelegt. Vergleich von
Geheimnissen nur mit secrets.compare_digest.
"""

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Final

#: Zufallslänge eines Gerätetokens in Bytes (ADR-0003: langlebiges Token).
DEVICE_TOKEN_BYTES: Final[int] = 32

#: Cookie-Name für das Gerätetoken.
COOKIE_NAME: Final[str] = "device_token"

#: MaxAge des Gerätcookies: 365 Tage (Ticket TB-2, ADR-0003).
COOKIE_MAX_AGE_SECONDS: Final[int] = 365 * 24 * 3600

#: Gültigkeitsdauer eines Einlösecodes (Invite) ab Erzeugung.
INVITE_VALIDITY_DAYS: Final[int] = 7


def generate_device_token() -> str:
    """Neues zufälliges Gerätetoken als Hex-String (32 Bytes Entropie)."""
    return secrets.token_hex(DEVICE_TOKEN_BYTES)


def generate_invite_code() -> str:
    """Neuer zufälliger Einlösecode (16 Hexzeichen) für die Weitergabe durch den Admin."""
    return secrets.token_hex(8)


def hash_token(token: str) -> str:
    """SHA256-Hash eines Tokens (Hex) – Speicherform in devices.token_hash."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def tokens_match(a: str, b: str) -> bool:
    """Timing-sicherer Secret-Vergleich (z. B. Admin-Token gegen Header)."""
    return secrets.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def invite_expiry(created_at: datetime) -> datetime:
    """Ablaufzeitstempel für einen jetzt erzeugten Invite-Code."""
    return created_at + timedelta(days=INVITE_VALIDITY_DAYS)
