import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from flask import (
    Flask, abort, g, redirect, render_template, request, url_for,
)
from werkzeug.middleware.proxy_fix import ProxyFix

from journal_db import connect, migrate
from journals import JOURNALS
from studio_auth import init_studio_auth
from rich_text import render_document
from studio_editor import register_editor
from studio_media import UPLOAD_LIMIT, cleanup_media, register_media


def create_app():
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        CONTACT_EMAIL=os.getenv("DAYANA_CONTACT_EMAIL", "").strip(),
        SECRET_KEY=os.getenv("DAYANA_SECRET_KEY"),
        TOTP_KEY=os.getenv("DAYANA_TOTP_KEY"),
        OWNER_PASSWORD_HASH=os.getenv("DAYANA_OWNER_PASSWORD_HASH"),
        DATABASE=os.getenv("DAYANA_DATABASE", str(Path(app.instance_path) / "journal.sqlite3")),
        SESSION_COOKIE_SECURE=os.getenv("DAYANA_LOCAL_HTTP") != "1",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=512 * 1024,
    )

    app.jinja_env.globals["journals"] = JOURNALS

    database = Path(app.config["DATABASE"])
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(database)) as connection, connection:
        migrate(connection)
        store_id = connection.execute("SELECT id FROM media_store").fetchone()["id"]
    root = Path(os.getenv("DAYANA_MEDIA_ROOT") or database.with_name(
        f"{database.stem}-media"
    )).resolve()
    if root.is_relative_to(Path(app.static_folder).resolve()):
        raise RuntimeError("The media root must be outside Flask’s static directory.")
    app.config["MEDIA_PATH"] = root / store_id
    with closing(connect(database)) as connection:
        cleanup_media(app, connection)

    @app.before_request
    def media_upload_limit():
        if request.endpoint == "upload_media":
            request.max_content_length = UPLOAD_LIMIT + 64 * 1024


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

    if os.getenv("DAYANA_TRUST_PROXY") == "1":
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1)

    owner_only = init_studio_auth(app, db)
    register_media(app, db, owner_only)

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

    def list_posts(media="", query="", category=None, topic=None, limit=None, journal_code=None):
        clauses = []
        parameters = []
        if journal_code:
            clauses.append("p.journal_code = ?")
            parameters.append(journal_code)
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
        feeds = {
            code: (list_posts(limit=3, journal_code=code), list_posts("video", limit=2, journal_code=code))
            for code in JOURNALS
        }
        return render_template("home.html", feeds=feeds, topics=topics,
                               has_series=db().execute("SELECT 1 FROM posts WHERE series_id IS NOT NULL LIMIT 1").fetchone())

    @app.get("/journal", endpoint="journal")
    @app.get("/journal/<any(en,sv,ar):journal_code>", endpoint="language_journal")
    @app.get("/videos", endpoint="videos")
    @app.get("/search", endpoint="search")
    def archive(journal_code=None):
        is_search = request.endpoint == "search"
        videos_only = request.endpoint == "videos" or (
            journal_code is not None and request.args.get("format") == "video"
        )
        journal = JOURNALS.get(journal_code)
        heading = (journal["all_videos"] if videos_only else journal["name"]) if journal else (
            "Search" if is_search else "Videos" if videos_only else "All journals"
        )
        media = request.args.get("format", "") if is_search else "video" if videos_only else ""
        query = request.args.get("q", "").strip()[:200]
        category = request.args.get("category", type=int)
        topic = request.args.get("topic", type=int)
        filtered = bool(query or media and is_search or category is not None or topic is not None)
        return render_template(
            "journal.html", heading=heading, videos_only=videos_only, is_search=is_search,
            posts=list_posts(media, query, category, topic, journal_code=journal_code) if filtered or not is_search else [],
            journal_code=journal_code, journal=journal,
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
            SELECT p.*, c.name AS series_name, category.name AS category
            FROM posts p JOIN collections c ON c.id = p.series_id
            LEFT JOIN collections category ON category.id = p.category_id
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
        return render_template("entry.html", post=post, topics=post_topics(post_id), series=series,
                               rich_content=render_document(
                                   post["rich_body"], lambda media_id: url_for(
                                       "public_media", asset_id=media_id, variant="web"
                                   )
                               ))

    register_editor(app, db, owner_only, get_post, collections, post_topics, youtube_id)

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
