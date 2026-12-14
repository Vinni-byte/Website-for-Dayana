"""Private editing and publication. Public pages continue reading only posts."""

import json
import re
import secrets
from datetime import datetime, timezone

from flask import abort, flash, redirect, render_template, request, url_for

from journals import JOURNALS
from rich_text import clean_media, from_plain, media_ids, parse_document, render_document


COLUMNS = (
    "title", "body", "rich_body", "video_id", "video_description", "video_duration",
    "category_id", "series_id", "series_order", "cover_id", "cover_alt", "cover_caption",
    "show_cover_in_article", "journal_code",
)
PLACEHOLDERS = ", ".join("?" for _ in COLUMNS)
ASSIGNMENTS = ", ".join(f"{name} = ?" for name in COLUMNS)
FIELDS = ", ".join(COLUMNS)


def register_editor(app, db, owner_only, get_post, collections, post_topics, youtube_id):
    @app.get("/studio", defaults={"view": "overview"})
    @app.get("/studio/content/<any(journal,videos,drafts):view>")
    @owner_only
    def studio(view):
        connection = db()
        posts = connection.execute("""
            SELECT p.*, d.id AS draft_id, COALESCE(p.updated_at, p.published_at) AS activity_at
            FROM posts p LEFT JOIN post_drafts d ON p.id = d.post_id ORDER BY p.id DESC
        """).fetchall()
        drafts = connection.execute("SELECT * FROM post_drafts ORDER BY updated_at DESC, id").fetchall()
        selected_journal = request.args.get("journal", "")
        if selected_journal not in JOURNALS:
            selected_journal = ""
        if selected_journal:
            posts = [post for post in posts if post["journal_code"] == selected_journal]
            drafts = [draft for draft in drafts if draft["journal_code"] == selected_journal]
        recent = sorted(
            [(row["activity_at"], False, row) for row in posts]
            + [(row["updated_at"], True, row) for row in drafts],
            key=lambda activity: (activity[0], activity[1]),
            reverse=True,
        )[:6] if view == "overview" else []
        return render_template("studio_dashboard.html", view=view, posts=posts, drafts=drafts,
                               video_count=sum(bool(post["video_id"]) for post in posts), recent=recent,
                               selected_journal=selected_journal)

    def draft_for(post_id):
        return db().execute("SELECT * FROM post_drafts WHERE post_id = ?", (post_id,)).fetchone()

    def get_draft(draft_id):
        draft = db().execute("SELECT * FROM post_drafts WHERE id = ?", (draft_id,)).fetchone()
        if draft is None:
            abort(404)
        return draft

    def draft_topics(draft_id):
        return db().execute("""
            SELECT c.id, c.name FROM draft_topics t JOIN collections c ON c.id = t.topic_id
            WHERE t.draft_id = ? ORDER BY c.name
        """, (draft_id,)).fetchall()

    @app.route("/studio/new", defaults={"post_id": None}, methods=["GET", "POST"])
    @app.route("/studio/<int:post_id>/edit", methods=["GET", "POST"])
    @owner_only
    def edit(post_id):
        post = get_post(post_id) if post_id is not None else None
        return editor(post, draft_for(post_id) if post else None)

    @app.route("/studio/drafts/<draft_id>/edit", methods=["GET", "POST"])
    @owner_only
    def edit_draft(draft_id):
        draft = get_draft(draft_id)
        return editor(get_post(draft["post_id"]) if draft["post_id"] else None, draft)

    def editor(post, draft):
        source = draft or post
        kind = draft["kind"] if draft else (
            "video" if (post and post["video_id"]) or request.args.get("kind") == "video" else "journal"
        )
        draft_id = draft["id"] if draft else secrets.token_hex(16)
        version = f'd:{draft_id}:{draft["revision"]}' if draft else (
            f'p:{post["revision"]}' if post else "new"
        )
        groups = {kind: collections(kind) for kind in ("category", "topic", "series")}
        fields = {
            "journal_code": source["journal_code"] if source else "",
            "title": source["title"] if source else "",
            "cover_id": (source["cover_id"] or "") if source else "",
            "cover_alt": source["cover_alt"] if source else "",
            "cover_caption": source["cover_caption"] if source else "",
            "show_cover_in_article": "1" if source and source["show_cover_in_article"] else "",
            "video_url": f"https://youtu.be/{source['video_id']}" if source and source["video_id"] else "",
            "video_description": (source["video_description"] or "") if source else "",
            "video_duration": str(source["video_duration"] or "") if source else "",
            "series_order": str(source["series_order"] or "") if source and source["series_id"] else "",
        }
        document = (source["rich_body"] or json.dumps(from_plain(source["body"]))) if source else json.dumps(from_plain(""))
        category_id = source["category_id"] if source else None
        series_id = source["series_id"] if source else None
        topics = draft_topics(draft_id) if draft else post_topics(post["id"]) if post else []
        topic_ids = {topic["id"] for topic in topics}
        def render(error=None, status=200):
            return render_template(
                "studio_editor.html", post=post, draft=draft, draft_id=draft_id, version=version,
                fields=fields, groups=groups, category_id=category_id, series_id=series_id,
                topic_ids=topic_ids, document=document, kind=kind, error=error, conflict=status == 409,
            ), status

        def conflict():
            return render("This entry changed in another tab. Copy your work below before opening the latest version.", 409)

        if request.method == "POST":
            action = request.form.get("action")
            supplied_id = request.form.get("draft_id", "")
            if action not in {"save", "preview", "publish"} or not re.fullmatch(r"[a-f0-9]{32}", supplied_id):
                abort(400)
            draft_id = supplied_id
            fields = {name: request.form.get(name, "").strip() for name in fields}
            document = request.form.get("document", "")
            category_id = request.form.get("category_id", type=int)
            series_id = request.form.get("series_id", type=int)
            topic_ids = set(request.form.getlist("topic_id", type=int))
            if (draft and supplied_id != draft["id"]) or request.form.get("version") != version:
                return conflict()
            try:
                values, images = validated_values(fields, document, category_id, series_id, topic_ids, groups,
                                          publishing=action == "publish", kind=kind)
            except ValueError as exc:
                return render(str(exc), 422)
            else:
                connection = db()
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    if post:
                        latest = get_post(post["id"])
                        current = draft_for(post["id"])
                        if latest["revision"] != post["revision"] or current != draft:
                            return conflict()
                    elif draft:
                        if get_draft(draft_id) != draft:
                            return conflict()
                    elif connection.execute(
                        "SELECT 1 FROM post_drafts WHERE id = ? UNION ALL SELECT 1 FROM posts WHERE origin_draft = ?",
                        (draft_id, draft_id),
                    ).fetchone():
                        return conflict()
                    if not selections_valid(category_id, series_id, topic_ids, {
                        kind: collections(kind) for kind in groups
                    }):
                        return conflict()

                    if images:
                        placeholders = ", ".join("?" for _ in images)
                        count = connection.execute(
                            f"SELECT count(*) FROM media_assets WHERE id IN ({placeholders})", tuple(images)
                        ).fetchone()[0]
                        if count != len(images):
                            return render("An image is no longer available. Remove it or choose another.", 422)
                    if action == "publish":
                        post_id = publish(connection, post, draft, draft_id, values, topic_ids, images)
                    else:
                        save_draft(connection, post, draft, draft_id, kind, values, topic_ids, images)
                if action == "publish":
                    flash("Changes published." if post else "Post published.")
                    return redirect(url_for("edit", post_id=post_id), code=303)
                if action == "preview":
                    flash("Draft saved. You’re viewing a private preview.")
                    return redirect(url_for("studio_preview", draft_id=draft_id), code=303)
                flash("Draft saved. Your live post is unchanged." if post else "Draft saved.")
                return redirect(url_for("edit_draft", draft_id=draft_id), code=303)
        return render()

    @app.get("/studio/drafts/<draft_id>/preview")
    @owner_only
    def studio_preview(draft_id):
        draft = get_draft(draft_id)
        post = dict(draft)
        post["title"] = post["title"] or "Untitled draft"
        post["published_at"] = get_post(draft["post_id"])["published_at"] if draft["post_id"] else (
            datetime.now(timezone.utc).isoformat()
        )
        series = db().execute("SELECT id, name FROM collections WHERE id = ?", (post["series_id"],)).fetchone()
        return render_template("entry.html", post=post, topics=draft_topics(draft_id), series=series,
                               rich_content=render_document(
                                   post["rich_body"], lambda media_id: url_for(
                                       "private_media", asset_id=media_id, variant="web"
                                   )
                               ), preview=draft)

    @app.route("/studio/<int:post_id>/delete", methods=["GET", "POST"])
    @owner_only
    def delete(post_id):
        post = get_post(post_id)
        if request.method == "POST":
            with db() as connection:
                removed = connection.execute("DELETE FROM posts WHERE id = ? AND revision = ?", (
                    post_id, request.form.get("revision", type=int),
                ))
                if removed.rowcount != 1:
                    return editor_conflict()
            flash("Published post deleted.")
            return redirect(url_for("studio"), code=303)
        return render_template("studio_delete.html", post=post, draft=None)

    @app.route("/studio/drafts/<draft_id>/discard", methods=["GET", "POST"])
    @owner_only
    def discard_draft(draft_id):
        draft = get_draft(draft_id)
        if request.method == "POST":
            with db() as connection:
                removed = connection.execute("DELETE FROM post_drafts WHERE id = ? AND revision = ?", (
                    draft_id, request.form.get("revision", type=int),
                ))
                if removed.rowcount != 1:
                    return editor_conflict()
            flash("Draft discarded. The published post is unchanged." if draft["post_id"] else "Draft discarded.")
            return redirect(url_for("studio", view="drafts"), code=303)
        return render_template("studio_delete.html", post=None, draft=draft)

    def validated_values(fields, document, category_id, series_id, topic_ids, groups, publishing, kind):
        if fields["journal_code"] not in JOURNALS:
            raise ValueError("Choose a journal before saving, previewing, or publishing.")
        video_id = youtube_id(fields["video_url"])
        duration = fields["video_duration"]
        order = fields["series_order"]
        rich_body, body = parse_document(document)
        if len(fields["title"]) > 160 or publishing and not fields["title"]:
            raise ValueError("Enter a title of 1–160 characters before publishing.")
        if fields["video_url"] and not video_id:
            raise ValueError("Enter a valid YouTube video URL.")
        if publishing and kind == "video" and not video_id:
            raise ValueError("Add a YouTube video before publishing.")
        images = media_ids(rich_body)
        if publishing and not body and not video_id and not images:
            raise ValueError("Write something or add an inline image or video before publishing.")
        if len(fields["video_description"]) > 500 or duration and not re.fullmatch(r"[1-9][0-9]{0,5}", duration):
            raise ValueError("Use up to 500 characters for the description and enter the duration in whole seconds.")
        if series_id and order and not re.fullmatch(r"[1-9][0-9]{0,5}", order):
            raise ValueError("Enter a positive whole number for the series position.")
        if not selections_valid(category_id, series_id, topic_ids, groups):
            raise ValueError("Choose categories, topics, and series from the available options.")
        cover = clean_media({
            "mediaId": fields["cover_id"], "alt": fields["cover_alt"], "caption": fields["cover_caption"],
        }) if fields["cover_id"] else {"mediaId": None, "alt": "", "caption": ""}
        if cover["mediaId"]:
            images.add(cover["mediaId"])
        if len(images) > 100:
            raise ValueError("Use up to 100 different images in one article.")
        return (
            fields["title"], body, json.dumps(rich_body, ensure_ascii=False, separators=(",", ":")),
            video_id, (fields["video_description"] or None) if video_id or not publishing else None,
            int(duration) if duration and (video_id or not publishing) else None,
            category_id, series_id, int(order) if series_id and order else None,
            cover["mediaId"], cover["alt"], cover["caption"], int(fields["show_cover_in_article"] == "1"),
            fields["journal_code"],
        ), images


def selections_valid(category_id, series_id, topic_ids, groups):
    return (
        (category_id is None or any(item["id"] == category_id for item in groups["category"]))
        and (series_id is None or any(item["id"] == series_id for item in groups["series"]))
        and topic_ids <= {item["id"] for item in groups["topic"]}
    )


def editor_conflict():
    return render_template("studio_conflict.html"), 409


def save_draft(connection, post, draft, draft_id, kind, values, topic_ids, images):
    if draft:
        connection.execute(
            f"UPDATE post_drafts SET {ASSIGNMENTS}, revision = revision + 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (*values, draft_id),
        )
        connection.execute("DELETE FROM draft_topics WHERE draft_id = ?", (draft_id,))
        connection.execute("DELETE FROM draft_media WHERE draft_id = ?", (draft_id,))
    else:
        connection.execute(
            f"INSERT INTO post_drafts (id, post_id, revision, kind, {FIELDS}) VALUES (?, ?, 1, ?, {PLACEHOLDERS})",
            (draft_id, post["id"] if post else None, kind, *values),
        )
    connection.executemany("INSERT INTO draft_topics VALUES (?, ?)", [(draft_id, topic) for topic in topic_ids])
    connection.executemany("INSERT INTO draft_media VALUES (?, ?)", [(draft_id, image) for image in images])


def publish(connection, post, draft, draft_id, values, topic_ids, images):
    if post:
        post_id = post["id"]
        connection.execute(
            f"UPDATE posts SET {ASSIGNMENTS}, revision = revision + 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (*values, post_id),
        )
        connection.execute("DELETE FROM post_topics WHERE post_id = ?", (post_id,))
        connection.execute("DELETE FROM post_media WHERE post_id = ?", (post_id,))
    else:
        post_id = connection.execute(
            f"INSERT INTO posts (origin_draft, {FIELDS}) VALUES (?, {PLACEHOLDERS})", (draft_id, *values),
        ).lastrowid
    connection.executemany("INSERT INTO post_topics VALUES (?, ?)", [(post_id, topic) for topic in topic_ids])
    connection.executemany("INSERT INTO post_media VALUES (?, ?)", [(post_id, image) for image in images])
    if draft:
        connection.execute("DELETE FROM post_drafts WHERE id = ?", (draft_id,))
    return post_id
