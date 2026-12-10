"""Local image processing, storage, and reference-based access."""

import io
import os
import re
import secrets
import sqlite3
from pathlib import Path

from flask import abort, flash, jsonify, redirect, render_template, request, send_file, url_for
from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener
except ImportError:
    HEIF_AVAILABLE = False
else:
    register_heif_opener()
    HEIF_AVAILABLE = True


ASSET_ID = re.compile(r"[a-f0-9]{32}")
MANAGED_FILE = re.compile(r"([a-f0-9]{32})\.(?:web|thumb)\.webp(?:\.tmp)?")
VARIANTS = {"web": 2000, "thumb": 480}
UPLOAD_LIMIT = 25 * 1024 * 1024
PIXEL_LIMIT = 60_000_000


def image_variants(file):
    file.stream.seek(0, os.SEEK_END)
    size = file.stream.tell()
    file.stream.seek(0)
    if size > UPLOAD_LIMIT:
        raise ValueError("Choose an image smaller than 25 MB.")
    formats = ["JPEG", "PNG", "WEBP"] + (["HEIF"] if HEIF_AVAILABLE else [])
    try:
        with Image.open(file.stream, formats=formats) as source:
            width, height = source.size
            if max(width, height) > 16000 or width * height > PIXEL_LIMIT:
                raise ValueError("This image exceeds 60 megapixels or 16,000 pixels on one side.")
            if getattr(source, "is_animated", False) or getattr(source, "n_frames", 1) != 1:
                raise ValueError("Choose a still image.")
            rotated = ImageOps.exif_transpose(source)
            working = rotated.convert("RGBA" if "A" in rotated.getbands() or
                                      "transparency" in rotated.info else "RGB")
            working.info.clear()
    except (OSError, SyntaxError, EOFError, Image.DecompressionBombError) as error:
        raise ValueError(
            "Choose a readable JPEG, PNG, or WebP photo. If HEIC/HEIF won't open, export it as JPEG and try again."
        ) from error

    variants = {}
    for name, size in VARIANTS.items():
        working.thumbnail((size, size), Image.Resampling.LANCZOS)
        if name == "web":
            dimensions = working.size
        with io.BytesIO() as buffer:
            working.save(buffer, "WEBP", quality=86 if name == "web" else 80, method=4)
            variants[name] = buffer.getvalue()
    return dimensions, variants


def media_usage(connection, asset_id):
    return connection.execute("""
        SELECT (SELECT count(*) FROM post_media WHERE media_id = ?) AS published,
               (SELECT count(*) FROM draft_media WHERE media_id = ?) AS drafts
    """, (asset_id, asset_id)).fetchone()


def cleanup_media(app, connection):
    root = app.config["MEDIA_PATH"]
    if not root.is_dir():
        return
    try:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            for path in root.iterdir():
                match = MANAGED_FILE.fullmatch(path.name)
                if match and (path.name.endswith(".tmp") or not connection.execute(
                    "SELECT 1 FROM media_assets WHERE id = ?", (match[1],)
                ).fetchone()):
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        app.logger.warning("Could not remove a staged or unreferenced media file.")
    except (OSError, sqlite3.Error):
        app.logger.warning("Could not reconcile media storage. Cleanup will retry on app startup.")


def register_media(app, db, owner_only):
    def get_asset(asset_id):
        row = db().execute("SELECT * FROM media_assets WHERE id = ?", (asset_id,)).fetchone()
        if row is None:
            abort(404)
        return row

    def search():
        query = request.args.get("q", "").strip()[:160]
        assets = db().execute("""
            SELECT * FROM media_assets WHERE
            instr(casefold(name), casefold(?)) > 0 OR instr(casefold(alt), casefold(?)) > 0
            OR instr(casefold(caption), casefold(?)) > 0
            ORDER BY created_at DESC, id DESC
        """, (query, query, query)).fetchall() if query else db().execute(
            "SELECT * FROM media_assets ORDER BY created_at DESC, id DESC"
        ).fetchall()
        return query, assets

    def payload(row):
        return {key: row[key] for key in ("id", "name", "alt", "caption")} | {
            "thumb": url_for("private_media", asset_id=row["id"], variant="thumb"),
            "web": url_for("private_media", asset_id=row["id"], variant="web"),
        }

    @app.after_request
    def media_cache_policy(response):
        if request.endpoint in {"private_media", "public_media"}:
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.errorhandler(413)
    def media_too_large(error):
        if request.endpoint == "upload_media":
            return jsonify(error="Choose an image smaller than 25 MB."), 413
        return error

    @app.get("/studio/media")
    @owner_only
    def media_library():
        query, assets = search()
        totals = db().execute("SELECT count(*) AS count, COALESCE(sum(stored_bytes), 0) AS size FROM media_assets").fetchone()
        return render_template("media_library.html", q=query, assets=assets, totals=totals, heif=HEIF_AVAILABLE)

    @app.get("/studio/media/search")
    @owner_only
    def media_search():
        _, assets = search()
        return jsonify([payload(row) for row in assets])

    @app.post("/studio/media/upload")
    @owner_only
    def upload_media():
        file = request.files.get("image")
        if not file or not file.filename:
            return jsonify(error="Choose an image to upload."), 422
        try:
            (width, height), variants = image_variants(file)
        except ValueError as error:
            return jsonify(error=str(error)), 422
        except OSError:
            app.logger.exception("Could not process an image upload.")
            return jsonify(error="Studio couldn’t process this image. Try another photo."), 500

        asset_id = secrets.token_hex(16)
        name = Path(file.filename.replace("\\", "/")).name[:200] or "Image"
        root = app.config["MEDIA_PATH"]
        connection = db()
        try:
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute("INSERT INTO media_assets (id, name, width, height, stored_bytes) VALUES (?, ?, ?, ?, ?)",
                                   (asset_id, name, width, height, sum(map(len, variants.values()))))
                for variant, data in variants.items():
                    path = root / f"{asset_id}.{variant}.webp"
                    temp = path.with_suffix(".webp.tmp")
                    with temp.open("xb") as output:
                        output.write(data)
                        output.flush()
                        os.fsync(output.fileno())
                    temp.replace(path)
                if os.name == "posix":
                    # Commit SQLite only after the variant directory entries are durable.
                    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        os.fsync(descriptor)
                    finally:
                        os.close(descriptor)
        except (OSError, sqlite3.Error):
            app.logger.exception("Could not save an image upload.")
            cleanup_media(app, connection)
            return jsonify(error="Studio couldn’t save this image. Try again."), 500
        return jsonify(payload(get_asset(asset_id))), 201

    @app.route("/studio/media/<asset_id>/details", methods=["GET", "POST"])
    @owner_only
    def media_details(asset_id):
        asset = get_asset(asset_id)
        error = None
        alt = asset["alt"]
        caption = asset["caption"]
        if request.method == "POST":
            alt = request.form.get("alt", "").strip()
            caption = request.form.get("caption", "").strip()
            if len(alt) <= 300 and len(caption) <= 500:
                with db() as connection:
                    connection.execute("UPDATE media_assets SET alt = ?, caption = ? WHERE id = ?", (alt, caption, asset_id))
                flash("Image details saved.")
                return redirect(url_for("media_details", asset_id=asset_id), code=303)
            error = "Keep alternative text to 300 characters and the caption to 500."
        return render_template("media_details.html", asset=asset, alt=alt, caption=caption,
                               usage=media_usage(db(), asset_id), error=error), 422 if error else 200

    @app.post("/studio/media/<asset_id>/delete")
    @owner_only
    def delete_media(asset_id):
        get_asset(asset_id)
        connection = db()
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            if any(media_usage(connection, asset_id)):
                flash("This image is still used by a draft or published post.")
                return redirect(url_for("media_details", asset_id=asset_id), code=303)
            connection.execute("DELETE FROM media_assets WHERE id = ?", (asset_id,))
        cleanup_media(app, connection)
        flash("Image deleted.")
        return redirect(url_for("media_library"), code=303)

    def serve(asset_id, variant):
        if variant not in VARIANTS or not ASSET_ID.fullmatch(asset_id):
            abort(404)
        path = app.config["MEDIA_PATH"] / f"{asset_id}.{variant}.webp"
        try:
            response = send_file(path, mimetype="image/webp", conditional=False, etag=False)
        except FileNotFoundError:
            abort(404)
        return response

    @app.get("/studio/media/<asset_id>/image/<variant>")
    @owner_only
    def private_media(asset_id, variant):
        get_asset(asset_id)
        return serve(asset_id, variant)

    @app.get("/media/<asset_id>/<variant>")
    def public_media(asset_id, variant):
        if not db().execute("SELECT 1 FROM post_media WHERE media_id = ? LIMIT 1", (asset_id,)).fetchone():
            abort(404)
        return serve(asset_id, variant)
