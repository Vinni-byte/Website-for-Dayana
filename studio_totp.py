"""Second-factor storage and verification for the Studio account."""

import base64
import hashlib
import re
import secrets

import pyotp
import qrcode
from cryptography.fernet import Fernet, InvalidToken
from qrcode.image.svg import SvgPathFillImage


def token_digest(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def configured_cipher(key):
    try:
        return Fernet(key.encode("ascii")) if key else None
    except (ValueError, UnicodeError):
        return None


def authenticator_details(secret):
    uri = pyotp.TOTP(secret).provisioning_uri(name="Dayana Jadarian", issuer_name="Dayana Studio")
    image = qrcode.make(uri, image_factory=SvgPathFillImage)
    return base64.b64encode(image.to_string()).decode("ascii")


def matching_step(secret, value, now):
    if not re.fullmatch(r"[0-9]{6}", value):
        return None
    totp = pyotp.TOTP(secret)
    return now // totp.interval if totp.verify(value, for_time=now) else None


class StudioTOTP:
    def __init__(self, connection, cipher):
        self.connection = connection
        self.cipher = cipher

    def enabled(self):
        return self.connection.execute("SELECT 1 FROM studio_totp WHERE id = 1").fetchone() is not None

    def consume(self, value, now):
        """Verify and consume a code inside the caller’s write transaction."""
        row = self.connection.execute("SELECT secret, last_step FROM studio_totp WHERE id = 1").fetchone()
        if not row:
            return False
        normalized = value.replace("-", "").lower() if len(value) <= 39 else ""
        if re.fullmatch(r"[0-9a-f]{32}", normalized):
            return bool(self.connection.execute(
                "DELETE FROM studio_recovery_codes WHERE code_hash = ?", (token_digest(normalized),)
            ).rowcount)
        if not self.cipher or not re.fullmatch(r"[0-9]{6}", value):
            return False
        try:
            secret = self.decrypt(row["secret"])
        except InvalidToken:
            return False
        step = matching_step(secret, value, now)
        if step is None or step <= row["last_step"]:
            return False
        self.connection.execute("UPDATE studio_totp SET last_step = ? WHERE id = 1", (step,))
        return True

    def decrypt(self, ciphertext):
        return self.cipher.decrypt(ciphertext).decode("ascii")

    def enable(self, ciphertext, step):
        self.connection.execute("""
            INSERT INTO studio_totp (id, secret, last_step) VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET secret = excluded.secret, last_step = excluded.last_step
        """, (ciphertext, step))
        self.connection.execute("DELETE FROM studio_recovery_codes")
        codes = [secrets.token_hex(16) for _ in range(10)]
        self.connection.executemany(
            "INSERT INTO studio_recovery_codes (code_hash) VALUES (?)",
            [(token_digest(code),) for code in codes],
        )
        return ["-".join(code[i:i + 4] for i in range(0, len(code), 4)) for code in codes]

    def disable(self):
        self.connection.execute("DELETE FROM studio_totp")
        self.connection.execute("DELETE FROM studio_recovery_codes")
