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

from journal_db import connect, migrate


def create_app():
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        CONTACT_EMAIL=os.getenv("DAYANA_CONTACT_EMAIL", "").strip(),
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
    with closing(connect(database)) as connection, connection:
        migrate(connection)

    def db():
        if "db" not in g:
            g.db = connect(database)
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

    def collections(kind):
        return db().execute(
            "SELECT id, name FROM collections WHERE kind = ? ORDER BY name", (kind,)
        ).fetchall()

    def post_topics(post_id):
        return db().execute("""
            SELECT c.id, c.name FROM collections c
            JOIN post_topics t ON t.topic_id = c.id
            WHERE t.post_id = ? ORDER BY c.name
        """, (post_id,)).fetchall()

    @app.template_filter("duration")
    def duration(seconds):
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"

    def list_posts(media="", query="", category=None, topic=None, limit=None):
        clauses = []
        parameters = []
        if media == "video":
            clauses.append("p.video_id IS NOT NULL")
        elif media == "writing":
            clauses.append("p.video_id IS NULL")
        if category is not None:
            clauses.append("p.category_id = ?")
            parameters.append(category)
        if topic is not None:
            clauses.append("EXISTS (SELECT 1 FROM post_topics t WHERE t.post_id = p.id AND t.topic_id = ?)")
            parameters.append(topic)
        if query:
            clauses.append("""
                (instr(casefold(p.title), casefold(?)) > 0 OR instr(casefold(p.body), casefold(?)) > 0
                 OR instr(casefold(COALESCE(p.video_description, '')), casefold(?)) > 0
                 OR EXISTS (
                     SELECT 1 FROM post_topics t JOIN collections c ON c.id = t.topic_id
                     WHERE t.post_id = p.id AND instr(casefold(c.name), casefold(?)) > 0
                 ))
            """)
            parameters.extend([query] * 4)
        sql = "SELECT p.*, c.name AS category FROM posts p LEFT JOIN collections c ON c.id = p.category_id"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY p.id DESC"
        if limit is not None:
            sql += " LIMIT ?"
            parameters.append(limit)
        return db().execute(sql, parameters).fetchall()

    @app.get("/")
    def home():
        topics = db().execute("""
            SELECT c.id, c.name FROM collections c
            WHERE c.kind = 'topic' AND EXISTS (SELECT 1 FROM post_topics t WHERE t.topic_id = c.id)
            ORDER BY c.name
        """).fetchall()
        return render_template("home.html", posts=list_posts(limit=3),
                               latest_videos=list_posts("video", limit=2), topics=topics,
                               has_series=db().execute("SELECT 1 FROM posts WHERE series_id IS NOT NULL LIMIT 1").fetchone())

    @app.get("/journal", endpoint="journal")
    @app.get("/videos", endpoint="videos")
    @app.get("/search", endpoint="search")
    def archive():
        is_search = request.endpoint == "search"
        videos_only = request.endpoint == "videos"
        heading = "Search" if is_search else "Videos" if videos_only else "Journal"
        media = request.args.get("format", "") if is_search else "video" if videos_only else ""
        query = request.args.get("q", "").strip()[:200]
        category = request.args.get("category", type=int)
        topic = request.args.get("topic", type=int)
        filtered = bool(query or media and is_search or category is not None or topic is not None)
        return render_template(
            "journal.html", heading=heading, videos_only=videos_only, is_search=is_search,
            posts=list_posts(media, query, category, topic) if filtered or not is_search else [],
            query=query, media=media, category=category, topic=topic, filtered=filtered,
            categories=collections("category"), topics=collections("topic"),
        )

    @app.get("/about", endpoint="about")
    @app.get("/contact", endpoint="contact")
    def information():
        return render_template("information.html", about=request.endpoint == "about")

    @app.get("/series")
    def series_index():
        series = db().execute("""
            SELECT c.id, c.name FROM collections c JOIN posts p ON p.series_id = c.id
            WHERE c.kind = 'series' GROUP BY c.id ORDER BY c.name
        """).fetchall()
        return render_template("series.html", series=series)

    @app.get("/series/<int:series_id>")
    def series_detail(series_id):
        posts = db().execute("""
            SELECT p.*, c.name AS series_name FROM posts p JOIN collections c ON c.id = p.series_id
            WHERE c.id = ? AND c.kind = 'series'
            ORDER BY p.series_order IS NULL, p.series_order, p.id
        """, (series_id,)).fetchall()
        if not posts:
            abort(404)
        return render_template("series.html", posts=posts, name=posts[0]["series_name"])

    @app.get("/journal/<int:post_id>")
    def entry(post_id):
        post = get_post(post_id)
        series = db().execute("SELECT id, name FROM collections WHERE id = ?", (post["series_id"],)).fetchone()
        return render_template("entry.html", post=post, topics=post_topics(post_id), series=series)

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

    @app.route("/studio/collections", methods=["GET", "POST"])
    @owner_only
    def manage_collections():
        groups = {kind: collections(kind) for kind in ("category", "topic", "series")}
        error = None
        if request.method == "POST":
            kind = request.form.get("kind")
            item_id = request.form.get("id", type=int)
            name = request.form.get("name", "").strip()
            action = request.form.get("action")
            if kind not in groups or action not in {"create", "rename", "remove"}:
                abort(400)
            if action != "create" and item_id not in {item["id"] for item in groups[kind]}:
                abort(404)
            if action != "remove" and not 1 <= len(name) <= 80:
                error = "Enter a name of 1–80 characters."
            else:
                connection = db()
                try:
                    with connection:
                        if action == "create":
                            connection.execute("INSERT INTO collections (kind, name) VALUES (?, ?)", (kind, name))
                        elif action == "rename":
                            connection.execute("UPDATE collections SET name = ? WHERE id = ?", (name, item_id))
                        else:
                            connection.execute("DELETE FROM collections WHERE id = ?", (item_id,))
                except sqlite3.IntegrityError:
                    error = "That name is already in use for this type."
                else:
                    return redirect(url_for("manage_collections"), code=303)
        return render_template("collections.html", groups=groups, error=error), 422 if error else 200

    @app.route("/studio/new", defaults={"post_id": None}, methods=["GET", "POST"])
    @app.route("/studio/<int:post_id>/edit", methods=["GET", "POST"])
    @owner_only
    def edit(post_id):
        post = get_post(post_id) if post_id is not None else None
        groups = {kind: collections(kind) for kind in ("category", "topic", "series")}
        fields = {
            "title": post["title"] if post else "",
            "body": post["body"] if post else "",
            "video_url": f"https://youtu.be/{post['video_id']}" if post and post["video_id"] else "",
            "video_description": (post["video_description"] or "") if post else "",
            "video_duration": str(post["video_duration"] or "") if post else "",
            "series_order": str(post["series_order"] or "") if post and post["series_id"] else "",
        }
        category_id = post["category_id"] if post else None
        series_id = post["series_id"] if post else None
        topic_ids = {topic["id"] for topic in post_topics(post_id)} if post else set()
        error = None
        if request.method == "POST":
            fields = {name: request.form.get(name, "").strip() for name in fields}
            category_id = request.form.get("category_id", type=int)
            series_id = request.form.get("series_id", type=int)
            topic_ids = set(request.form.getlist("topic_id", type=int))
            video_id = youtube_id(fields["video_url"])
            duration_value = fields["video_duration"]
            order_value = fields["series_order"]
            if not 1 <= len(fields["title"]) <= 160:
                error = "Enter a title of 1–160 characters."
            elif fields["video_url"] and not video_id:
                error = "Enter a valid YouTube video URL."
            elif not fields["body"] and not video_id:
                error = "Write something or add a video."
            elif len(fields["body"]) > 40000:
                error = "Keep the text to 40,000 characters or fewer."
            elif video_id and (len(fields["video_description"]) > 500 or
                               duration_value and not re.fullmatch(r"[1-9][0-9]{0,5}", duration_value)):
                error = "Use up to 500 characters for the description and enter the duration in whole seconds."
            elif series_id and order_value and not re.fullmatch(r"[1-9][0-9]{0,5}", order_value):
                error = "Enter a positive whole number for the series position."
            elif (
                category_id is not None and category_id not in {item["id"] for item in groups["category"]}
                or series_id is not None and series_id not in {item["id"] for item in groups["series"]}
                or not topic_ids <= {item["id"] for item in groups["topic"]}
            ):
                error = "Choose categories, topics, and series from the available options."
            else:
                values = (
                    fields["title"], fields["body"], video_id,
                    (fields["video_description"] or None) if video_id else None,
                    int(duration_value) if video_id and duration_value else None,
                    category_id, series_id, int(order_value) if series_id and order_value else None,
                )
                connection = db()
                try:
                    with connection:
                        if post is None:
                            post_id = connection.execute("""
                                INSERT INTO posts (title, body, video_id, video_description, video_duration,
                                                   category_id, series_id, series_order)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """, values).lastrowid
                        else:
                            updated = connection.execute("""
                                UPDATE posts SET title = ?, body = ?, video_id = ?, video_description = ?,
                                    video_duration = ?, category_id = ?, series_id = ?, series_order = ?
                                WHERE id = ?
                            """, (*values, post_id))
                            if updated.rowcount == 0:
                                abort(404)
                        connection.execute("DELETE FROM post_topics WHERE post_id = ?", (post_id,))
                        connection.executemany(
                            "INSERT INTO post_topics (post_id, topic_id) VALUES (?, ?)",
                            [(post_id, topic_id) for topic_id in topic_ids],
                        )
                except sqlite3.IntegrityError:
                    error = "A category, topic, or series has changed. Choose from the available options."
                    groups = {kind: collections(kind) for kind in groups}
                else:
                    flash("Changes saved." if post else "Post published.")
                    return redirect(url_for("studio"), code=303)
        return render_template(
            "studio.html", page="edit", post=post, fields=fields, groups=groups,
            category_id=category_id, series_id=series_id, topic_ids=topic_ids, error=error,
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
