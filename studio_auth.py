import hashlib
import hmac
import secrets
import time
from functools import wraps
from urllib.parse import urlsplit

import click
from flask import abort, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash


IDLE_SECONDS = 30 * 60
SESSION_SECONDS = 12 * 60 * 60
ATTEMPT_SECONDS = 15 * 60
SETUP_SECONDS = 30 * 60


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

    def throttled(page, retry):
        return (
            render_template("studio_account.html", page=page, error="Too many attempts. Try again later."),
            429,
            {"Retry-After": str(retry)},
        )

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
                        token = start_session()
                    else:
                        token = None
                if token:
                    set_cookie_session(token)
                    return redirect(url_for("studio"), code=303)
            error = "That password didn’t match."
        return render_template("studio_account.html", page="login", error=error), 401 if error else 200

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
                new_hash = generate_password_hash(password)
                connection = db()
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    if password_hash() != saved_hash:
                        abort(409)
                    token = update_password(new_hash)
                set_cookie_session(token)
                return redirect(url_for("studio_settings", updated=1), code=303)
        return render_template("studio_account.html", page="settings", error=error), 422 if error else 200

    def update_password(new_hash):
        connection = db()
        connection.execute("""
            INSERT INTO studio_account (id, password_hash) VALUES (1, ?)
            ON CONFLICT(id) DO UPDATE SET password_hash = excluded.password_hash
        """, (new_hash,))
        connection.execute("DELETE FROM studio_sessions")
        connection.execute("DELETE FROM studio_setup")
        connection.execute("DELETE FROM studio_attempts")
        return start_session()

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
                    new_hash = generate_password_hash(password)
                    with connection:
                        consumed = connection.execute("""
                            DELETE FROM studio_setup WHERE id = 1 AND token_hash = ? AND expires_at > ?
                        """, (code_hash, int(time.time())))
                        token = update_password(new_hash) if consumed.rowcount else None
                    if token:
                        set_cookie_session(token)
                        return redirect(url_for("studio"), code=303)
                error = "This setup code is invalid, expired, or already used."
        return render_template("studio_account.html", page="setup", error=error), 422 if error else 200

    @app.cli.command("studio-setup")
    @click.option("--site-url", required=True, help="Public HTTPS origin of the site.")
    def provision_studio(site_url):
        """Generate a one-time Studio setup or recovery link."""
        origin = urlsplit(site_url)
        if origin.scheme != "https" or not origin.hostname or origin.username or origin.password or (
            origin.path not in ("", "/") or origin.query or origin.fragment
        ):
            raise click.ClickException("Provide the HTTPS site origin without a path.")
        if not app.secret_key:
            raise click.ClickException("Configure DAYANA_SECRET_KEY first.")
        token = secrets.token_urlsafe(32)
        connection = db()
        with connection:
            connection.execute("""
                INSERT INTO studio_setup (id, token_hash, expires_at) VALUES (1, ?, ?)
                ON CONFLICT(id) DO UPDATE SET token_hash = excluded.token_hash, expires_at = excluded.expires_at
            """, (digest(token), int(time.time()) + SETUP_SECONDS))
            connection.execute("DELETE FROM studio_attempts WHERE bucket LIKE 'setup:%'")
        click.echo(f"{site_url.rstrip('/')}/studio/setup#{token}")

    return owner_only
