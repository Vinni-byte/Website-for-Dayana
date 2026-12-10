import os
import re
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import pyotp
from cryptography.fernet import Fernet
from werkzeug.security import generate_password_hash

from app import create_app
from journal_db import CONTENT_SCHEMA, STUDIO_SCHEMA


PASSWORD = "local-test-passphrase"
NEW_PASSWORD = "another-local-passphrase"
ORIGIN = "https://studio.example"


class StudioTOTPTest(unittest.TestCase):
    def enter_context(self, context):
        result = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return result

    def setUp(self):
        directory = self.enter_context(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "journal.sqlite3"
        self.key = Fernet.generate_key()
        self.current_time = int(time.time()) // 30 * 30 + 1
        self.enter_context(patch("studio_auth.time.time", lambda: self.current_time))
        self.enter_context(patch.dict(os.environ, {
            "DAYANA_DATABASE": str(self.path),
            "DAYANA_SECRET_KEY": "test-signing-key",
            "DAYANA_TOTP_KEY": self.key.decode(),
            "DAYANA_OWNER_PASSWORD_HASH": "",
            "DAYANA_LOCAL_HTTP": "0",
            "DAYANA_TRUST_PROXY": "0",
        }))
        with sqlite3.connect(self.path) as db:
            for statement in CONTENT_SCHEMA + STUDIO_SCHEMA:
                db.execute(statement)
            db.execute("PRAGMA user_version = 2")
            db.execute("INSERT INTO posts (id, title, body) VALUES (9, 'Old post', 'Old content')")
            db.execute("INSERT INTO studio_account VALUES (1, ?)", (generate_password_hash(PASSWORD),))
        self.app = create_app()
        self.owner = self.app.test_client()

    def get(self, client, route):
        return client.get(route, base_url=ORIGIN)

    def form(self, client, route, **data):
        return client.post(route, base_url=ORIGIN, data=data)

    def post(self, client, route, form_page=None, **data):
        page = self.get(client, form_page or route)
        token = re.search(rb'name="csrf_token" value="([^"]+)', page.data).group(1).decode()
        return self.form(client, route, csrf_token=token, **data)

    def password(self, client, password=PASSWORD):
        return self.post(client, "/studio/sign-in", password=password)

    def verify(self, client, factor):
        return self.post(client, "/studio/sign-in/verify", factor=factor)

    def setup_link(self):
        result = self.app.test_cli_runner().invoke(args=["studio-setup", "--site-url", ORIGIN])
        self.assertEqual(result.exit_code, 0)
        return result.output.strip().split("#")[-1]

    def start_enrollment(self, action="enroll", factor=""):
        return self.post(
            self.owner, "/studio/settings/authenticator", form_page="/studio/settings", action=action,
            authenticator_password=PASSWORD, authenticator_factor=factor,
        )

    def enroll(self, factor=""):
        self.assertTrue(self.start_enrollment(factor=factor).location.endswith("/confirm"))
        page = self.get(self.owner, "/studio/settings/authenticator/confirm")
        self.assertIn(b"data:image/svg+xml;base64,", page.data)
        secret = re.search(rb'<code class="manual-key">([A-Z2-7]+)</code>', page.data).group(1).decode()
        totp = pyotp.TOTP(secret)
        result = self.post(self.owner, "/studio/settings/authenticator/confirm", factor=totp.at(self.current_time))
        codes = re.findall(rb"<code>([0-9a-f-]{39})</code>", result.data)
        self.assertEqual(len(codes), 10)
        self.assertEqual(result.headers["Cache-Control"], "no-store")
        with sqlite3.connect(self.path) as db:
            ciphertext, = db.execute("SELECT secret FROM studio_totp").fetchone()
            self.assertEqual(Fernet(self.key).decrypt(ciphertext), secret.encode())
            self.assertNotIn(secret.encode(), ciphertext)
            stored = {row[0] for row in db.execute("SELECT code_hash FROM studio_recovery_codes")}
            self.assertEqual(len(stored), 10)
            self.assertTrue(all(re.fullmatch(r"[a-f0-9]{64}", item) for item in stored))
            self.assertNotIn(codes[0].decode().replace("-", ""), stored)
        return totp, [code.decode() for code in codes]

    def next_code(self, totp):
        old = totp.at(self.current_time)
        while totp.at(self.current_time) == old:
            self.current_time += 30
        return totp.at(self.current_time)

    def test_enrollment_login_replay_and_recovery_codes(self):
        self.assertEqual(self.password(self.owner).status_code, 303)
        other = self.app.test_client()
        self.password(other)
        totp, codes = self.enroll()
        self.assertEqual(self.get(other, "/studio").status_code, 302)
        self.assertEqual(self.get(other, "/journal/9").status_code, 200)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 4)
        self.assertEqual(self.password(other).location, "/studio/sign-in/verify")
        self.assertEqual(self.get(other, "/studio").status_code, 302)
        for route in ("/studio/settings", "/studio/collections", "/studio/new", "/studio/9/edit", "/studio/9/delete"):
            self.assertEqual(self.get(other, route).status_code, 302)
        self.assertEqual(self.form(other, "/studio/sign-in/verify", factor=codes[0]).status_code, 400)
        self.assertEqual(self.verify(other, "abcdef").status_code, 401)
        used_at_enrollment = totp.at(self.current_time)
        self.assertEqual(self.verify(other, used_at_enrollment).status_code, 401)
        next_code = self.next_code(totp)
        self.assertEqual(self.verify(other, used_at_enrollment).status_code, 401)
        saved = self.verify(other, next_code)
        self.assertEqual(saved.location, "/studio")
        self.assertIn("Secure", saved.headers["Set-Cookie"])
        self.assertIn("HttpOnly", saved.headers["Set-Cookie"])
        self.assertIn("SameSite=Lax", saved.headers["Set-Cookie"])
        third = self.app.test_client()
        self.password(third)
        self.assertEqual(self.verify(third, next_code).status_code, 401)
        self.assertEqual(self.verify(third, codes[0]).status_code, 303)
        fourth = self.app.test_client()
        self.password(fourth)
        self.assertEqual(self.verify(fourth, codes[0]).status_code, 401)
        self.current_time += 301
        self.assertEqual(self.get(fourth, "/studio/sign-in/verify").location, "/studio/sign-in")

    def test_password_change_and_operator_recovery_keep_factor(self):
        self.password(self.owner)
        _, codes = self.enroll()
        old_session = self.app.test_client()
        self.password(old_session)
        self.verify(old_session, codes[0])
        settings = "/studio/settings"
        fields = {"current_password": PASSWORD, "password": NEW_PASSWORD, "confirm_password": NEW_PASSWORD}
        self.assertEqual(self.post(self.owner, settings, **fields).status_code, 422)
        self.assertEqual(self.post(self.owner, settings, **{**fields, "current_password": "wrong"}, factor=codes[1]).status_code, 422)
        self.assertEqual(self.post(self.owner, settings, **fields, factor=codes[1]).status_code, 303)
        self.assertEqual(self.get(old_session, "/studio").status_code, 302)
        self.assertEqual(self.password(old_session).status_code, 401)
        self.assertEqual(self.password(old_session, NEW_PASSWORD).location, "/studio/sign-in/verify")
        recovery = self.app.test_client()
        link = self.setup_link()
        fields = {"setup_code": link, "password": PASSWORD, "confirm_password": PASSWORD}
        self.assertEqual(self.post(recovery, "/studio/setup", **fields).status_code, 422)
        self.assertEqual(self.post(recovery, "/studio/setup", **fields, factor=codes[2]).status_code, 303)
        self.assertEqual(self.get(self.owner, "/studio").status_code, 302)
        self.assertEqual(self.get(old_session, "/studio/sign-in/verify").location, "/studio/sign-in")
        self.assertEqual(self.post(recovery, "/studio/setup", **fields, factor=codes[3]).status_code, 422)
        self.assertEqual(self.password(old_session).location, "/studio/sign-in/verify")
        self.assertEqual(self.verify(old_session, codes[3]).status_code, 303)

    def test_replace_disable_and_rate_limit(self):
        self.password(self.owner)
        _, codes = self.enroll()
        self.assertEqual(self.start_enrollment().status_code, 422)
        _, replacements = self.enroll(factor=codes[0])
        visitor = self.app.test_client()
        self.password(visitor)
        self.assertEqual(self.verify(visitor, codes[1]).status_code, 401)
        self.assertEqual(self.verify(visitor, replacements[0]).status_code, 303)
        self.assertEqual(self.start_enrollment(action="disable").status_code, 422)
        self.current_time += 901
        other = self.app.test_client()
        self.password(other)
        for _ in range(8):
            self.assertEqual(self.verify(other, "invalid").status_code, 401)
        blocked = self.verify(other, replacements[1])
        self.assertEqual(blocked.status_code, 429)
        self.assertGreater(int(blocked.headers["Retry-After"]), 0)
        self.assertEqual(self.get(self.owner, "/studio/settings").status_code, 200)
        self.current_time += 901
        self.assertEqual(self.start_enrollment(action="disable", factor=replacements[1]).status_code, 303)
        self.assertEqual(self.get(visitor, "/studio").status_code, 302)
        self.assertEqual(self.password(other).location, "/studio")

    def test_anonymous_visitor_cannot_initiate_recovery(self):
        self.password(self.owner)
        self.enroll()
        visitor = self.app.test_client()
        self.assertEqual(self.get(visitor, "/studio/forgot-password").status_code, 404)
        self.assertEqual(self.get(visitor, "/studio/settings").status_code, 302)
        fields = {"setup_code": "a" * 43, "password": NEW_PASSWORD, "confirm_password": NEW_PASSWORD,
                  "reset_lost_authenticator": "1"}
        self.assertEqual(self.form(visitor, "/studio/setup", **fields).status_code, 400)
        self.assertEqual(self.post(visitor, "/studio/setup", **fields).status_code, 422)
        self.assertEqual(self.password(visitor, NEW_PASSWORD).status_code, 401)
        self.assertEqual(self.password(visitor).location, "/studio/sign-in/verify")
        self.assertEqual(self.get(self.owner, "/studio").status_code, 200)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM studio_setup").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM studio_totp").fetchone()[0], 1)

    def test_operator_emergency_recovery_preserves_site_content(self):
        self.password(self.owner)
        _, codes = self.enroll()
        old_link = self.setup_link()
        challenged = self.app.test_client()
        self.assertEqual(self.password(challenged).location, "/studio/sign-in/verify")

        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO collections (id, kind, name) VALUES (1, 'topic', 'Life')")
            db.execute("INSERT INTO post_topics VALUES (9, 1)")
            db.execute("UPDATE posts SET video_id = ? WHERE id = 9", ("dQw4w9WgXcQ",))
            tables = ("posts", "collections", "post_topics")
            original = [db.execute(f"SELECT * FROM {table}").fetchall() for table in tables]

        runner = self.app.test_cli_runner()
        args = ["studio-setup", "--site-url", ORIGIN, "--reset-lost-authenticator"]
        self.assertNotEqual(runner.invoke(args=args, input="n\n").exit_code, 0)
        self.assertEqual(self.get(self.owner, "/studio").status_code, 200)
        result = runner.invoke(args=args, input="y\n")
        self.assertEqual(result.exit_code, 0, result.output)
        link = result.output.strip().split("#")[-1]
        self.assertEqual(self.get(self.owner, "/studio").status_code, 302)
        self.assertEqual(self.get(challenged, "/studio/sign-in/verify").location, "/studio/sign-in")
        self.assertEqual(self.password(challenged).status_code, 401)

        recovery = self.app.test_client()
        fields = {"password": NEW_PASSWORD, "confirm_password": NEW_PASSWORD}
        self.assertEqual(self.post(recovery, "/studio/setup", setup_code=old_link, **fields).status_code, 422)
        self.assertEqual(self.post(recovery, "/studio/setup", setup_code=link, **fields).status_code, 303)
        self.assertEqual(self.post(recovery, "/studio/setup", setup_code=link, **fields).status_code, 422)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM studio_totp").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM studio_recovery_codes").fetchone()[0], 0)
            self.assertEqual([db.execute(f"SELECT * FROM {table}").fetchall() for table in tables], original)

        action = "/studio/settings/authenticator"
        setup = self.post(recovery, action, form_page="/studio/settings", action="enroll",
                          authenticator_password=NEW_PASSWORD)
        self.assertEqual(setup.status_code, 303)
        enrollment = self.get(recovery, setup.location)
        secret = re.search(rb'<code class="manual-key">([A-Z2-7]+)</code>', enrollment.data).group(1).decode()
        totp = pyotp.TOTP(secret)
        confirm = self.post(recovery, setup.location, factor=totp.at(self.current_time))
        self.assertIn(b"Save your recovery codes", confirm.data)
        self.assertEqual(self.password(challenged, NEW_PASSWORD).location, "/studio/sign-in/verify")
        self.assertEqual(self.verify(challenged, codes[0]).status_code, 401)
        self.assertEqual(self.verify(challenged, self.next_code(totp)).status_code, 303)


if __name__ == "__main__":
    unittest.main()
