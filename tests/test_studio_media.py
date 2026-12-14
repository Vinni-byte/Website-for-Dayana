import io
import json
import os
import re
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from werkzeug.security import generate_password_hash

from app import create_app
from studio_media import HEIF_AVAILABLE


class StudioMediaTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        env = patch.dict(os.environ, {
            "DAYANA_DATABASE": str(root / "test.sqlite3"), "DAYANA_SECRET_KEY": "test-key",
            "DAYANA_OWNER_PASSWORD_HASH": generate_password_hash("test-only-password"),
            "DAYANA_TOTP_KEY": "", "DAYANA_LOCAL_HTTP": "1", "DAYANA_MEDIA_ROOT": str(root / "storage"),
        })
        env.start()
        self.addCleanup(env.stop)
        self.app = create_app()
        self.media = self.app.config["MEDIA_PATH"]
        self.owner = self.app.test_client()
        self.public = self.app.test_client()
        response = self.owner.post("/studio/sign-in", data={
            "csrf_token": self.hidden(self.owner.get("/studio/sign-in"), "csrf_token"),
            "password": "test-only-password",
        })
        self.assertEqual(response.status_code, 303)

    def hidden(self, page, name):
        return re.search(rb'name="' + name.encode() + rb'" value="([^"]*)"', page.data).group(1).decode()

    def photo(self, kind="JPEG"):
        buffer = io.BytesIO()
        with Image.new("RGB", (4000, 3000), (180, 95, 70)) as image:
            if kind == "JPEG":
                exif = Image.Exif()
                exif[274] = 6
                exif[270] = "Private metadata"
                image.save(buffer, kind, exif=exif)
            else:
                image.save(buffer, kind)
        buffer.seek(0)
        return buffer

    def upload(self, buffer=None, filename="phone.jpg"):
        token = self.hidden(self.owner.get("/studio/media"), "csrf_token")
        return self.owner.post("/studio/media/upload", data={
            "csrf_token": token, "image": (buffer if buffer is not None else self.photo(), filename),
        })

    def submit(self, url, title="Private image", **fields):
        page = self.owner.get(url)
        hidden = {name: self.hidden(page, name) for name in ("csrf_token", "draft_id", "version")}
        return self.owner.post(url, data={
            **hidden, "title": title, "journal_code": "en", "document": '{"type":"doc","content":[{"type":"paragraph"}]}',
            "action": "save", **fields,
        })

    def delete(self, asset_id):
        token = self.hidden(self.owner.get(f"/studio/media/{asset_id}/details"), "csrf_token")
        return self.owner.post(f"/studio/media/{asset_id}/delete", data={"csrf_token": token})

    def test_asset_privacy_and_usage_across_revisions(self):
        result = self.upload()
        self.assertEqual(result.status_code, 201)
        asset = result.json
        asset_id = asset["id"]
        public_image = f"/media/{asset_id}/web"
        self.assertIn(b"1 image", self.owner.get("/studio/media").data)
        self.assertEqual(self.public.get(asset["thumb"]).status_code, 302)
        private = self.owner.get(asset["web"])
        self.assertIn("no-store", private.headers["Cache-Control"])
        with Image.open(io.BytesIO(private.data)) as optimized:
            self.assertEqual(optimized.size, (1500, 2000))
            self.assertFalse(optimized.getexif())
        private.close()
        self.assertEqual(self.public.get(public_image).status_code, 404)
        document = json.dumps({"type": "doc", "content": [{"type": "mediaImage", "attrs": {
            "mediaId": asset_id, "alt": "A phone photo", "caption": "<script>caption</script>",
            "src": "https://discarded.example/img.png",
        }}]})
        fields = {"cover_id": asset_id, "cover_alt": "Cover", "document": document}
        preview = self.submit("/studio/new", action="preview", **fields)
        self.assertEqual(preview.status_code, 303)
        rendered = self.owner.get(preview.location)
        self.assertIn(asset["web"].encode(), rendered.data)
        self.assertIn(b"&lt;script&gt;caption&lt;/script&gt;", rendered.data)
        self.assertNotIn(b"discarded.example", rendered.data)
        self.assertEqual(self.public.get(preview.location).status_code, 302)
        self.assertTrue(self.delete(asset_id).location.endswith("/details"))

        draft = preview.location.removesuffix("/preview") + "/edit"
        result = self.submit(draft, action="publish", **fields)
        self.assertEqual(result.status_code, 303)
        self.assertIn(public_image.encode(), self.public.get("/journal/1").data)
        self.assertIn(f"/media/{asset_id}/thumb".encode(), self.public.get("/").data)
        accessible = self.public.get(public_image)
        self.assertEqual(accessible.status_code, 200)
        self.assertIn("no-store", accessible.headers["Cache-Control"])
        accessible.close()
        second = self.submit("/studio/new", action="publish", title="Reused image", **fields)
        self.assertEqual(second.status_code, 303)

        plain = '{"type":"doc","content":[{"type":"paragraph","content":[{"type":"text","text":"No image"}]}]}'
        self.assertEqual(self.submit(result.location, document=plain).status_code, 303)
        response = self.public.get(public_image)
        self.assertEqual(response.status_code, 200)
        response.close()
        self.assertEqual(self.submit(result.location, action="publish", document=plain).status_code, 303)
        response = self.public.get(public_image)
        self.assertEqual(response.status_code, 200)
        response.close()
        self.assertEqual(self.submit(second.location, action="publish", document=plain).status_code, 303)
        removed = self.public.get(public_image, headers={"If-None-Match": "*"})
        self.assertEqual(removed.status_code, 404)
        self.assertIn("no-store", removed.headers["Cache-Control"])
        self.assertTrue(self.delete(asset_id).location.endswith("/studio/media"))
        self.assertFalse(list(self.media.iterdir()))

    def test_cover_visibility_and_archive_cards(self):
        image = self.upload()
        self.assertEqual(image.status_code, 201)
        asset_id = image.json["id"]
        thumb = f"/media/{asset_id}/thumb".encode()
        with sqlite3.connect(os.environ["DAYANA_DATABASE"]) as connection:
            connection.execute("INSERT INTO collections (id, kind, name) VALUES (1, 'series', 'Stories')")
        article = '{"type":"doc","content":[{"type":"paragraph","content":[{"type":"text","text":"Story body"}]}]}'
        fields = {"cover_id": asset_id, "series_id": 1, "document": article}
        written = self.submit("/studio/new", action="publish", title="Written story", **fields)
        self.assertEqual(written.status_code, 303)
        self.assertNotIn(b"article-cover", self.public.get("/journal/1").data)
        for page in ("/", "/journal", "/search?q=Written", "/series/1"):
            self.assertIn(thumb, self.public.get(page).data)
        preview = self.submit(written.location, action="preview", show_cover_in_article="1", **fields)
        self.assertEqual(preview.status_code, 303)
        self.assertIn(b"article-cover", self.owner.get(preview.location).data)
        self.assertNotIn(b"article-cover", self.public.get("/journal/1").data)
        self.assertEqual(self.submit(written.location, action="publish", show_cover_in_article="1", **fields).status_code, 303)
        self.assertIn(b"article-cover", self.public.get("/journal/1").data)
        video = self.submit("/studio/new?kind=video", action="publish", video_url="https://youtu.be/dQw4w9WgXcQ",
                            show_cover_in_article="1", **fields)
        self.assertEqual(video.status_code, 303)
        public = self.public.get("/journal/2").data
        self.assertIn(b"<iframe", public)
        self.assertNotIn(b"article-cover", public)
        self.assertIn(thumb, self.public.get("/videos").data)

    def test_migration_preserves_existing_written_cover(self):
        image = self.upload()
        self.assertEqual(image.status_code, 201)
        asset_id = image.json["id"]
        with sqlite3.connect(os.environ["DAYANA_DATABASE"]) as connection:
            connection.execute("INSERT INTO posts (title, body, cover_id) VALUES ('Old writing', 'Body', ?)", (asset_id,))
            connection.execute(
                "INSERT INTO posts (title, body, cover_id, video_id) VALUES ('Old video', 'Body', ?, 'dQw4w9WgXcQ')",
                (asset_id,),
            )
            connection.execute("DROP INDEX posts_journal_recent")
            for table in ("posts", "post_drafts"):
                connection.execute(f"ALTER TABLE {table} DROP COLUMN journal_code")
                connection.execute(f"ALTER TABLE {table} DROP COLUMN show_cover_in_article")
            connection.execute("PRAGMA user_version = 5")
        migrated = create_app().test_client()
        self.assertIn(b"article-cover", migrated.get("/journal/1").data)
        self.assertNotIn(b"article-cover", migrated.get("/journal/2").data)

    def test_validation_storage_failure_and_reconciliation(self):
        self.assertEqual(self.upload(io.BytesIO(b"<svg/>")).status_code, 422)
        self.assertEqual(self.public.post("/studio/media/upload").status_code, 400)
        orphan = self.media / ("a" * 32 + ".thumb.webp.tmp")
        with patch.object(Path, "replace", side_effect=OSError("test write failure")):
            with self.assertLogs(self.app.logger, level="ERROR"):
                self.assertEqual(self.upload().status_code, 500)
        self.assertFalse(list(self.media.iterdir()))
        orphan.write_bytes(b"staged")
        create_app()
        self.assertFalse(orphan.exists())
        self.assertIn(b"0 images", self.owner.get("/studio/media").data)
        self.assertEqual(self.submit("/studio/new", cover_id="a" * 32).status_code, 422)

    def test_backup_restore_to_another_media_root(self):
        image = self.upload()
        self.assertEqual(image.status_code, 201)
        asset_id = image.json["id"]
        self.assertEqual(self.submit(
            "/studio/new", action="publish", cover_id=asset_id,
            document='{"type":"doc","content":[{"type":"paragraph","content":[{"type":"text","text":"Restored"}]}]}',
        ).status_code, 303)
        backup_dir = self.media.parents[1] / "backup"
        backup_dir.mkdir()
        target_db = backup_dir / "copied.sqlite3"
        with sqlite3.connect(os.environ["DAYANA_DATABASE"]) as source, sqlite3.connect(target_db) as target:
            source.backup(target)
        destination = backup_dir / "media"
        shutil.copytree(self.media, destination / self.media.name)
        with patch.dict(os.environ, {"DAYANA_DATABASE": str(target_db), "DAYANA_MEDIA_ROOT": str(destination)}):
            restored = create_app().test_client()
            self.assertIn(asset_id.encode(), restored.get("/journal").data)
            response = restored.get(f"/media/{asset_id}/web")
            self.assertEqual(response.status_code, 200)
            response.close()

    @unittest.skipUnless(HEIF_AVAILABLE, "install the optional pillow-heif plugin")
    def test_optional_heif_decoder(self):
        photo = self.photo("HEIF")
        with patch("studio_media.HEIF_AVAILABLE", False):
            fallback = self.upload(io.BytesIO(photo.getvalue()), "iphone.heic")
            self.assertEqual(fallback.status_code, 422)
            self.assertIn("export it as JPEG", fallback.json["error"])
        result = self.upload(photo, "iphone.heic")
        self.assertEqual(result.status_code, 201)
        response = self.owner.get(result.json["web"])
        with Image.open(io.BytesIO(response.data)) as optimized:
            self.assertEqual(optimized.format, "WEBP")
            self.assertEqual(optimized.size, (2000, 1500))
        response.close()
