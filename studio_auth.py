import hashlib
import hmac
import secrets
import time
from functools import wraps
from urllib.parse import urlsplit

import click
import pyotp
from cryptography.fernet import InvalidToken
from flask import abort, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash


from studio_totp import StudioTOTP, authenticator_details, configured_cipher, matching_step


IDLE_SECONDS = 30 * 60
SESSION_SECONDS = 12 * 60 * 60
ATTEMPT_SECONDS = 15 * 60
SETUP_SECONDS = 30 * 60
CHALLENGE_SECONDS = 5 * 60
ENROLLMENT_SECONDS = 10 * 60


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def init_studio_auth(app, db):
    def csrf_token():
        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_urlsafe(32)
        return session["csrf_token"]

    app.jinja_env.globals["csrf_token"] = csrf_token

    @app.before_request
    def verify_studio_form():
        if request.path.startswith("/studio/") or request.path == "/studio":
            if request.method not in {"GET", "HEAD", "OPTIONS"}:
                expected = session.get("csrf_token")
                supplied = request.form.get("csrf_token", "")
                if not expected or not hmac.compare_digest(expected.encode(), supplied.encode()):
                    abort(400)

    @app.after_request
    def private_studio(response):
        if request.path.startswith("/studio/") or request.path == "/studio":
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
        return response

    def password_hash():
        row = db().execute("SELECT password_hash FROM studio_account WHERE id = 1").fetchone()
        return row["password_hash"] if row else app.config["OWNER_PASSWORD_HASH"]

    def password_error(password):
        if not 12 <= len(password) <= 128:
            return "Use a password of 12–128 characters."
        if password != request.form.get("confirm_password"):
            return "The new passwords don’t match."
        return None

    def reserve_attempt(scope):
        now = int(time.time())
        ip = request.remote_addr or "unknown"
        buckets = ((f"{scope}:ip:{digest(ip)}", 8), (f"{scope}:account", 30))
        connection = db()
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("DELETE FROM studio_attempts WHERE expires_at <= ?", (now,))
            for key, limit in buckets:
                row = connection.execute(
                    "SELECT count, expires_at FROM studio_attempts WHERE bucket = ?", (key,)
                ).fetchone()
                if row and row["count"] >= limit:
                    return row["expires_at"] - now
            for key, _ in buckets:
                connection.execute("""
                    INSERT INTO studio_attempts (bucket, count, expires_at) VALUES (?, 1, ?)
                    ON CONFLICT(bucket) DO UPDATE SET count = count + 1
                """, (key, now + ATTEMPT_SECONDS))
        return 0

    cipher = configured_cipher(app.config["TOTP_KEY"])

    def second_factor():
        return StudioTOTP(db(), cipher)

    def account_page(page, error=None, status=200, **details):
        return render_template(
            "studio_account.html", page=page, error=error,
            two_factor=second_factor().enabled(), can_enroll=cipher is not None, **details,
        ), status

    def throttled(page, retry, **details):
        body, status = account_page(page, "Too many attempts. Try again later.", 429, **details)
        return body, status, {"Retry-After": str(retry)}

    def active_session():
        token = session.get("studio_session")
        now = int(time.time())
        return token and db().execute("""
            SELECT 1 FROM studio_sessions
            WHERE token_hash = ? AND expires_at > ? AND last_seen > ?
        """, (digest(token), now, now - IDLE_SECONDS)).fetchone()

    def revoke_access():
        connection = db()
        connection.execute("DELETE FROM studio_sessions")
        connection.execute("DELETE FROM studio_challenges")
        connection.execute("DELETE FROM studio_setup")

    def begin_challenge():
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        connection = db()
        connection.execute("DELETE FROM studio_challenges WHERE expires_at <= ?", (now,))
        connection.execute("INSERT INTO studio_challenges VALUES (?, ?)", (digest(token), now + CHALLENGE_SECONDS))
        return token

    def start_session():
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        connection = db()
        connection.execute(
            "DELETE FROM studio_sessions WHERE expires_at <= ? OR last_seen <= ?",
            (now, now - IDLE_SECONDS),
        )
        connection.execute(
            "INSERT INTO studio_sessions VALUES (?, ?, ?)", (digest(token), now + SESSION_SECONDS, now)
        )
        return token

    def set_cookie_session(token):
        session.clear()
        session["studio_session"] = token

    def owner_only(view):
        @wraps(view)
        def protected(*args, **kwargs):
            if not app.secret_key:
                abort(503, description="Dayana’s studio is awaiting configuration.")
            token = session.get("studio_session")
            if token:
                now = int(time.time())
                connection = db()
                with connection:
                    active = connection.execute("""
                        UPDATE studio_sessions SET last_seen = MAX(last_seen, ?)
                        WHERE token_hash = ? AND expires_at > ? AND last_seen > ?
                    """, (now, digest(token), now, now - IDLE_SECONDS))
                if active.rowcount:
                    return view(*args, **kwargs)
                session.clear()
            return redirect(url_for("login"))

        return protected

    @app.route("/studio/sign-in", methods=["GET", "POST"])
    def login():
        if not app.secret_key:
            abort(503, description="Dayana’s studio is awaiting configuration.")
        saved_hash = password_hash()
        error = None
        if request.method == "POST":
            retry = reserve_attempt("sign-in")
            if retry:
                return throttled("login", retry)
            password = request.form.get("password", "")
            if saved_hash and len(password) <= 1024 and check_password_hash(saved_hash, password):
                connection = db()
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    if password_hash() == saved_hash:
                        previous = session.get("studio_session")
                        if previous:
                            connection.execute("DELETE FROM studio_sessions WHERE token_hash = ?", (digest(previous),))
                        previous_challenge = session.get("studio_challenge")
                        if previous_challenge:
                            connection.execute(
                                "DELETE FROM studio_challenges WHERE token_hash = ?", (digest(previous_challenge),)
                            )
                        requires_factor = second_factor().enabled()
                        token = begin_challenge() if requires_factor else start_session()
                    else:
                        token = None
                if token:
                    if requires_factor:
                        session.clear()
                        session["studio_challenge"] = token
                        return redirect(url_for("studio_verify"), code=303)
                    set_cookie_session(token)
                    return redirect(url_for("studio"), code=303)
            error = "That password didn’t match."
        return account_page("login", error, 401 if error else 200)

    @app.route("/studio/sign-in/verify", methods=["GET", "POST"])
    def studio_verify():
        challenge = session.get("studio_challenge")
        if not challenge:
            return redirect(url_for("login"))
        connection = db()

        def challenge_active(now):
            return connection.execute(
                "SELECT 1 FROM studio_challenges WHERE token_hash = ? AND expires_at > ?",
                (digest(challenge), now),
            ).fetchone()

        if not challenge_active(int(time.time())):
            session.clear()
            return redirect(url_for("login"))
        if request.method == "POST":
            retry = reserve_attempt("second-factor")
            if retry:
                return throttled("verify", retry)
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                now = int(time.time())
                if not challenge_active(now):
                    session.clear()
                    return redirect(url_for("login"), code=303)
                if second_factor().consume(request.form.get("factor", "").strip(), now):
                    connection.execute("DELETE FROM studio_challenges WHERE token_hash = ?", (digest(challenge),))
                    token = start_session()
                else:
                    token = None
            if token:
                set_cookie_session(token)
                return redirect(url_for("studio"), code=303)
            return account_page("verify", "Enter a current authentication code or an unused recovery code.", 401)
        return account_page("verify")

    @app.post("/studio/sign-out")
    @owner_only
    def logout():
        connection = db()
        with connection:
            connection.execute("DELETE FROM studio_sessions WHERE token_hash = ?", (digest(session["studio_session"]),))
        session.clear()
        return redirect(url_for("home"), code=303)

    @app.route("/studio/settings", methods=["GET", "POST"])
    @owner_only
    def studio_settings():
        error = None
        if request.method == "POST":
            retry = reserve_attempt("password-change")
            if retry:
                return throttled("settings", retry)
            current = request.form.get("current_password", "")
            password = request.form.get("password", "")
            saved_hash = password_hash()
            if not saved_hash or len(current) > 1024 or not check_password_hash(saved_hash, current):
                error = "That current password didn’t match."
            else:
                error = password_error(password)
            if error is None:
                if second_factor().enabled():
                    retry = reserve_attempt("second-factor")
                    if retry:
                        return throttled("settings", retry)
                new_hash = generate_password_hash(password)
                connection = db()
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    if not active_session() or password_hash() != saved_hash:
                        abort(409)
                    if second_factor().enabled() and not second_factor().consume(
                        request.form.get("factor", "").strip(), int(time.time())
                    ):
                        error = "Enter a current authentication code or an unused recovery code."
                    else:
                        update_password(new_hash)
                        token = start_session()
                if error is None:
                    set_cookie_session(token)
                    return redirect(url_for("studio_settings", updated=1), code=303)
        return account_page("settings", error, 422 if error else 200)

    def update_password(new_hash):
        connection = db()
        connection.execute("""
            INSERT INTO studio_account (id, password_hash) VALUES (1, ?)
            ON CONFLICT(id) DO UPDATE SET password_hash = excluded.password_hash
        """, (new_hash,))
        revoke_access()
        connection.execute("DELETE FROM studio_attempts")

    @app.post("/studio/settings/authenticator")
    @owner_only
    def studio_authenticator():
        action = request.form.get("action")
        if action not in {"enroll", "disable"}:
            abort(400)
        retry = reserve_attempt("authenticator-settings")
        if retry:
            return throttled("settings", retry)
        enabled = second_factor().enabled()
        current = request.form.get("authenticator_password", "")
        saved_hash = password_hash()
        if not saved_hash or len(current) > 1024 or not check_password_hash(saved_hash, current):
            return account_page("settings", "That current password didn’t match.", 422)
        if enabled:
            retry = reserve_attempt("second-factor")
            if retry:
                return throttled("settings", retry)
        if action == "enroll" and not cipher:
            return account_page("settings", "Authenticator setup is unavailable. Contact the site operator.", 503)

        connection = db()
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            if not active_session() or password_hash() != saved_hash or enabled != second_factor().enabled():
                abort(409)
            if action == "disable" and not enabled:
                abort(409)
            now = int(time.time())
            if enabled and not second_factor().consume(request.form.get("authenticator_factor", "").strip(), now):
                return account_page("settings", "Enter a current authentication code or an unused recovery code.", 422)
            if action == "enroll":
                ciphertext = cipher.encrypt(pyotp.random_base32().encode("ascii"))
                connection.execute("""
                    INSERT INTO studio_enrollment VALUES (?, ?, ?)
                    ON CONFLICT(session_hash) DO UPDATE SET secret = excluded.secret, expires_at = excluded.expires_at
                """, (digest(session["studio_session"]), ciphertext, now + ENROLLMENT_SECONDS))
            else:
                second_factor().disable()
                revoke_access()
                token = start_session()
        if action == "enroll":
            return redirect(url_for("studio_enroll"), code=303)
        set_cookie_session(token)
        return redirect(url_for("studio_settings"), code=303)

    @app.route("/studio/settings/authenticator/confirm", methods=["GET", "POST"])
    @owner_only
    def studio_enroll():
        if not cipher:
            abort(503)
        connection = db()
        session_hash = digest(session["studio_session"])

        def enrollment():
            return connection.execute(
                "SELECT secret, expires_at FROM studio_enrollment WHERE session_hash = ?", (session_hash,)
            ).fetchone()

        pending = enrollment()
        if not pending or pending["expires_at"] <= time.time():
            return redirect(url_for("studio_settings"))
        try:
            secret = second_factor().decrypt(pending["secret"])
        except InvalidToken:
            return redirect(url_for("studio_settings"))
        if request.method == "POST":
            retry = reserve_attempt("second-factor")
            if retry:
                return throttled("enroll", retry, qr=authenticator_details(secret), manual_key=secret)
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                now = int(time.time())
                latest = enrollment()
                if not active_session() or latest != pending or pending["expires_at"] <= now:
                    return redirect(url_for("studio_settings"), code=303)
                step = matching_step(secret, request.form.get("factor", "").strip(), now)
                if step is not None:
                    codes = second_factor().enable(pending["secret"], step)
                    revoke_access()
                    token = start_session()
                else:
                    codes = None
            if codes:
                set_cookie_session(token)
                return account_page("codes", codes=codes)
        error = "Enter the current six-digit code from your authenticator." if request.method == "POST" else None
        return account_page("enroll", error, 422 if error else 200,
                            qr=authenticator_details(secret), manual_key=secret)

    @app.route("/studio/setup", methods=["GET", "POST"])
    def studio_setup():
        if not app.secret_key:
            abort(503)
        error = None
        if request.method == "POST":
            retry = reserve_attempt("setup")
            if retry:
                return throttled("setup", retry)
            code = request.form.get("setup_code", "").strip()
            password = request.form.get("password", "")
            error = password_error(password)
            if error is None:
                code_hash = digest(code) if len(code) == 43 else ""
                connection = db()
                setup = connection.execute("SELECT token_hash, expires_at FROM studio_setup WHERE id = 1").fetchone()
                if setup and setup["expires_at"] > time.time() and hmac.compare_digest(code_hash, setup["token_hash"]):
                    if second_factor().enabled():
                        retry = reserve_attempt("second-factor")
                        if retry:
                            return throttled("setup", retry)
                    new_hash = generate_password_hash(password)
                    with connection:
                        connection.execute("BEGIN IMMEDIATE")
                        now = int(time.time())
                        valid_link = connection.execute(
                            "SELECT 1 FROM studio_setup WHERE id = 1 AND token_hash = ? AND expires_at > ?",
                            (code_hash, now),
                        ).fetchone()
                        if valid_link and (
                            not second_factor().enabled()
                            or second_factor().consume(request.form.get("factor", "").strip(), now)
                        ):
                            update_password(new_hash)
                            token = start_session()
                        else:
                            token = None
                    if token:
                        set_cookie_session(token)
                        return redirect(url_for("studio"), code=303)
                error = "Check your setup link and, if enabled, your authentication or recovery code."
        return account_page("setup", error, 422 if error else 200)

    @app.cli.command("studio-setup")
    @click.option("--site-url", required=True, help="Public HTTPS origin of the site.")
    @click.option(
        "--reset-lost-authenticator", is_flag=True,
        help="After verifying the owner directly, revoke existing credentials and issue an emergency setup link.",
    )
    def provision_studio(site_url, reset_lost_authenticator):
        """Generate a one-time Studio setup or recovery link."""
        origin = urlsplit(site_url)
        if origin.scheme != "https" or not origin.hostname or origin.username or origin.password or (
            origin.path not in ("", "/") or origin.query or origin.fragment
        ):
            raise click.ClickException("Provide the HTTPS site origin without a path.")
        if not app.secret_key:
            raise click.ClickException("Configure DAYANA_SECRET_KEY first.")
        if reset_lost_authenticator:
            if not cipher:
                raise click.ClickException("Configure DAYANA_TOTP_KEY so the owner can enroll a new authenticator.")
            click.confirm(
                "Have you verified Dayana directly and confirmed her authenticator and recovery codes are unavailable? "
                "This revokes her password, authenticator, recovery codes, and all sessions.",
                abort=True,
            )
            # Prevent password-only access after removing the lost factor.
            replacement_hash = generate_password_hash(secrets.token_urlsafe(48))
        token = secrets.token_urlsafe(32)
        connection = db()
        with connection:
            if reset_lost_authenticator:
                connection.execute("BEGIN IMMEDIATE")
                if not second_factor().enabled():
                    raise click.ClickException("Two-factor authentication is off. Issue a normal setup link.")
                second_factor().disable()
                update_password(replacement_hash)
            connection.execute("""
                INSERT INTO studio_setup (id, token_hash, expires_at) VALUES (1, ?, ?)
                ON CONFLICT(id) DO UPDATE SET token_hash = excluded.token_hash, expires_at = excluded.expires_at
            """, (digest(token), int(time.time()) + SETUP_SECONDS))
            connection.execute("DELETE FROM studio_attempts WHERE bucket LIKE 'setup:%'")
        click.echo(f"{site_url.rstrip('/')}/studio/setup#{token}")

    return owner_only
