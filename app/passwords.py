"""직원 PIN 해시 (PBKDF2-SHA256, 표준 라이브러리만 사용 → 시드·init_db.py에서도 사용)."""
import hashlib
import hmac
import secrets
from typing import Optional


def hash_pin(pin: str, salt: Optional[str] = None) -> str:
    salt = salt or secrets.token_hex(8)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt.encode(), 100_000).hex()
    return f"{salt}${digest}"


def verify_pin(pin: str, stored: str) -> bool:
    salt, _, _digest = stored.partition("$")
    return bool(salt) and hmac.compare_digest(hash_pin(pin, salt), stored)
