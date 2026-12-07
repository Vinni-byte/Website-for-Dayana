import hmac
import os
import re
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime
from functools import wraps
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from flask import (
    Flask, abort, flash, g, redirect, render_template, request, session, url_for,
)
from werkzeug.security import check_password_hash


def create_app():
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.getenv("DAYANA_SECRET_KEY"),
        OWNER_PASSWORD_HASH=os.getenv("DAYANA_OWNER_PASSWORD_HASH"),
        DATABASE=os.getenv("DAYANA_DATABASE", str(Path(app.instance_path) / "journal.sqlite3")),
        SESSION_COOKIE_SECURE=os.getenv("DAYANA_LOCAL_HTTP") != "1",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=512 * 1024,
    )

    database = Path(app.config["DATABASE"])
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                video_id TEXT,
                published_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

    def db():
        if "db" not in g:
            g.db = sqlite3.connect(database)
            g.db.row_factory = sqlite3.Row
        return g.db

    @app.teardown_appcontext
    def close_db(_error):
        connection = g.pop("db", None)
        if connection is not None:
            connection.close()

    @app.template_filter("journal_date")
    def journal_date(value):
        return datetime.fromisoformat(value).strftime("%B %d, %Y")

    @app.after_request
    def private_studio(response):
        if request.path == "/studio" or request.path.startswith("/studio/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def csrf_token():
        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_urlsafe(32)
        return session["csrf_token"]

    app.jinja_env.globals["csrf_token"] = csrf_token

    def verify_form():
        expected = session.get("csrf_token")
        supplied = request.form.get("csrf_token", "")
        if not expected or not hmac.compare_digest(expected.encode(), supplied.encode()):
            abort(400)

    def owner_configured():
        if not app.config["SECRET_KEY"] or not app.config["OWNER_PASSWORD_HASH"]:
            abort(503, description="Dayana’s studio is awaiting configuration.")

    def owner_only(view):
        @wraps(view)
        def protected(*args, **kwargs):
            owner_configured()
            if not session.get("owner"):
                return redirect(url_for("login"))
            if request.method == "POST":
                verify_form()
            return view(*args, **kwargs)

        return protected

    def get_post(post_id):
        post = db().execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
        if post is None:
            abort(404)
        return post

    def list_posts(videos_only=False):
        if videos_only:
            return db().execute(
                "SELECT * FROM posts WHERE video_id IS NOT NULL ORDER BY id DESC"
            ).fetchall()
        return db().execute("SELECT * FROM posts ORDER BY id DESC").fetchall()

    @app.get("/")
    def home():
        posts = db().execute("SELECT * FROM posts ORDER BY id DESC LIMIT 3").fetchall()
        return render_template("home.html", posts=posts)

    @app.get("/journal")
    def journal():
        return render_template("journal.html", posts=list_posts(), videos_only=False)

    @app.get("/videos")
    def videos():
        return render_template("journal.html", posts=list_posts(True), videos_only=True)

    @app.get("/journal/<int:post_id>")
    def entry(post_id):
        return render_template("entry.html", post=get_post(post_id))

    @app.route("/studio/sign-in", methods=["GET", "POST"])
    def login():
        owner_configured()
        error = None
        if request.method == "POST":
            verify_form()
            password = request.form.get("password", "")
            if len(password) <= 1024 and check_password_hash(app.config["OWNER_PASSWORD_HASH"], password):
                session.clear()
                session["owner"] = True
                return redirect(url_for("studio"), code=303)
            error = "That password didn’t match."
        return render_template("studio.html", page="login", error=error), 401 if error else 200

    @app.post("/studio/sign-out")
    @owner_only
    def logout():
        session.clear()
        return redirect(url_for("home"), code=303)

    @app.get("/studio")
    @owner_only
    def studio():
        return render_template("studio.html", page="index", posts=list_posts())

    @app.route("/studio/new", defaults={"post_id": None}, methods=["GET", "POST"])
    @app.route("/studio/<int:post_id>/edit", methods=["GET", "POST"])
    @owner_only
    def edit(post_id):
        post = get_post(post_id) if post_id is not None else None
        title = post["title"] if post else ""
        body = post["body"] if post else ""
        video_url = f"https://youtu.be/{post['video_id']}" if post and post["video_id"] else ""
        error = None
        if request.method == "POST":
            title = request.form.get("title", "").strip()
            body = request.form.get("body", "").strip()
            video_url = request.form.get("video_url", "").strip()
            video_id = youtube_id(video_url)
            if not title or len(title) > 160:
                error = "Enter a title of 1–160 characters."
            elif video_url and not video_id:
                error = "Enter a valid YouTube video URL."
            elif not body and not video_id:
                error = "Write something or add a video."
            elif len(body) > 40000:
                error = "Keep the text to 40,000 characters or fewer."
            else:
                connection = db()
                with connection:
                    if post is None:
                        connection.execute(
                            "INSERT INTO posts (title, body, video_id) VALUES (?, ?, ?)",
                            (title, body, video_id),
                        )
                    else:
                        updated = connection.execute(
                            "UPDATE posts SET title = ?, body = ?, video_id = ? WHERE id = ?",
                            (title, body, video_id, post_id),
                        )
                        if updated.rowcount == 0:
                            abort(404)
                flash("Changes saved." if post else "Post published.")
                return redirect(url_for("studio"), code=303)
        return render_template(
            "studio.html", page="edit", post=post, title=title, body=body,
            video_url=video_url, error=error,
        ), 422 if error else 200

    @app.route("/studio/<int:post_id>/delete", methods=["GET", "POST"])
    @owner_only
    def delete(post_id):
        post = get_post(post_id)
        if request.method == "GET":
            return render_template("studio.html", page="delete", post=post)
        connection = db()
        with connection:
            deleted = connection.execute("DELETE FROM posts WHERE id = ?", (post_id,))
            if deleted.rowcount == 0:
                abort(404)
        flash("Post deleted.")
        return redirect(url_for("studio"), code=303)

    return app


def youtube_id(value):
    try:
        url = urlsplit(value)
        host = url.hostname
    except ValueError:
        return None
    if url.scheme != "https" or url.netloc != host:
        return None

    parts = url.path.strip("/").split("/")
    candidate = ""
    if host == "youtu.be" and len(parts) == 1:
        candidate = parts[0]
    elif host in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
        if url.path == "/watch":
            candidate = parse_qs(url.query).get("v", [""])[0]
        elif len(parts) == 2 and parts[0] in {"shorts", "embed", "live"}:
            candidate = parts[1]
    return candidate if re.fullmatch(r"[A-Za-z0-9_-]{11}", candidate) else None
