import json
import os
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from werkzeug.security import generate_password_hash

from app import create_app
from journal_db import CONTENT_SCHEMA, STUDIO_SCHEMA, TOTP_SCHEMA


def doc(text):
    return json.dumps({"type": "doc", "content": [
        {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": text}]},
        {"type": "paragraph", "content": [
            {"type": "text", "text": "<script>literal text</script>", "marks": [{"type": "bold"}]},
        ]},
    ]})


class StudioEditorTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "legacy.sqlite3"
        self.password_hash = generate_password_hash("test-only-password")
        with sqlite3.connect(self.database) as connection:
            for statement in CONTENT_SCHEMA + STUDIO_SCHEMA + TOTP_SCHEMA:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 3")
            connection.execute("INSERT INTO studio_account VALUES (1, ?)", (self.password_hash,))
            connection.execute("""
                INSERT INTO posts (id, title, body, published_at)
                VALUES (9, 'Original post', 'Original content', '2020-03-01 05:00:00')
            """)
            connection.executemany("INSERT INTO collections (id, kind, name) VALUES (?, ?, ?)", [
                (1, "category", "Writing"), (2, "topic", "Life"), (3, "series", "Earlier Days"),
            ])
        environment = patch.dict(os.environ, {
            "DAYANA_DATABASE": str(self.database), "DAYANA_SECRET_KEY": "test-key",
            "DAYANA_TOTP_KEY": "", "DAYANA_LOCAL_HTTP": "1",
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.app = create_app()
        create_app()
        self.owner = self.app.test_client()
        self.public = self.app.test_client()
        response = self.owner.post("/studio/sign-in", data={
            "csrf_token": self.hidden(self.owner.get("/studio/sign-in"), "csrf_token"),
            "password": "test-only-password",
        })
        self.assertEqual(response.location, "/studio")

    def hidden(self, page, name):
        return re.search(rb'name="' + name.encode() + rb'" value="([^"]*)"', page.data).group(1).decode()

    def submit(self, url, page=None, **fields):
        page = page if page is not None else self.owner.get(url)
        hidden = {name: self.hidden(page, name) for name in ("csrf_token", "draft_id", "version")}
        return self.owner.post(url, data={**hidden, "journal_code": "en", "title": "New title", "document": doc("Private writing"), **fields})

    def remove(self, url):
        confirmation = self.owner.get(url)
        return self.owner.post(url, data={
            name: self.hidden(confirmation, name) for name in ("csrf_token", "revision")
        })

    def test_existing_edit_stays_private_and_publishes_to_same_url(self):
        self.assertIn(b"Welcome, Dayana.", self.owner.get("/studio").data)
        self.assertIn(b"Original content", self.public.get("/journal/9").data)
        edit = "/studio/9/edit"
        before = self.owner.get(edit)
        preview = self.submit(edit, before, action="preview", title="Changed", category_id="1", topic_id="2", series_id="3")
        self.assertEqual(preview.status_code, 303)
        browser_preview = self.owner.get(preview.location)
        self.assertIn(b"Private preview", browser_preview.data)
        self.assertIn(b"<h2>Private writing</h2>", browser_preview.data)
        self.assertIn(b"&lt;script&gt;literal text&lt;/script&gt;", browser_preview.data)
        self.assertIn("no-store", browser_preview.headers["Cache-Control"])
        self.assertEqual(self.public.get(preview.location).status_code, 302)
        self.assertIn(b"Original post", self.public.get("/").data)
        self.assertNotIn(b"Changed", self.public.get("/").data)
        self.assertNotIn(b"Private writing", self.public.get("/search?q=Private").data)
        self.assertEqual(self.public.get("/series/3").status_code, 404)
        self.assertEqual(self.submit(edit, before, action="save").status_code, 409)

        result = self.submit(edit, action="publish", title="Changed", category_id="1", topic_id="2", series_id="3")
        self.assertEqual(result.status_code, 303)
        self.assertIn(b"Changes published.", self.owner.get(result.location).data)
        self.assertIn(b"<h2>Private writing</h2>", self.public.get("/journal/9").data)
        self.assertIn(b"Changed", self.public.get("/series/3").data)
        self.assertIn(b"Changed", self.public.get("/search?q=Private").data)
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 7)
            self.assertEqual(connection.execute("SELECT id, published_at FROM posts").fetchone(), (9, "2020-03-01 05:00:00"))
            self.assertEqual(connection.execute("SELECT password_hash FROM studio_account").fetchone(), (self.password_hash,))
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM post_drafts").fetchone(), (0,))

    def test_journal_feeds_assignment_and_draft_reassignment(self):
        for code in ("en", "sv", "ar"):
            self.assertEqual(self.public.get(f"/journal/{code}").status_code, 200)
        self.assertIn(b"Original post", self.public.get("/journal/en").data)
        self.assertNotIn(b"Original post", self.public.get("/journal/sv").data)
        self.assertIn("لا توجد فيديوهات منشورة بعد.".encode(), self.public.get("/").data)
        self.assertEqual(self.submit("/studio/new", action="save", journal_code="").status_code, 422)
        self.assertEqual(self.submit("/studio/new", action="publish", journal_code="xx").status_code, 422)

        arabic = self.submit("/studio/new", action="publish", journal_code="ar", title="حكاية عربية",
                             video_url="https://youtu.be/dQw4w9WgXcQ")
        self.assertEqual(arabic.status_code, 303)
        title = "حكاية عربية".encode()
        self.assertIn(title, self.public.get("/journal/ar?format=video").data)
        writing_only = self.public.get("/journal/ar?format=writing").data
        self.assertNotIn(title, writing_only)
        self.assertIn("لا توجد مقالات مكتوبة منشورة بعد.".encode(), writing_only)
        self.assertIn(b'name="format" value="writing"', writing_only)
        self.assertNotIn(b"Original post", self.public.get("/journal/en?format=video").data)
        filtered = self.public.get("/journal/ar?format=video&q=missing").data
        self.assertIn(b'href="/journal/ar?format=video"', filtered)
        self.assertIn(title, self.public.get("/videos").data)
        self.assertIn(title, self.public.get("/search?q=حكاية").data)
        self.assertNotIn(title, self.public.get("/journal/sv").data)
        self.assertNotIn(title, self.public.get("/journal/en").data)
        self.assertIn(b'lang="ar" dir="rtl"', self.public.get("/journal/10").data)

        home_before = self.public.get("/").data
        preview = self.submit("/studio/9/edit", action="preview", journal_code="sv", title="Svensk text")
        self.assertEqual(preview.status_code, 303)
        self.assertIn(b'lang="sv" dir="ltr"', self.owner.get(preview.location).data)
        self.assertEqual(self.public.get(preview.location).status_code, 302)
        self.assertEqual(self.public.get("/").data, home_before)
        self.assertIn(b"Svensk text", self.owner.get("/studio/content/drafts?journal=sv").data)
        self.assertNotIn(b"Svensk text", self.owner.get("/studio/content/drafts?journal=en").data)
        move = self.submit("/studio/9/edit", action="publish", journal_code="sv", title="Svensk text")
        self.assertEqual(move.status_code, 303)
        self.assertIn(b"Svensk text", self.public.get("/journal/9").data)
        self.assertIn(b"Svensk text", self.public.get("/journal/sv").data)
        self.assertIn(b"Svensk text", self.public.get("/journal").data)
        self.assertNotIn(b"Svensk text", self.public.get("/journal/en").data)
        home_after = self.public.get("/").data
        arabic_group = re.compile(rb'id="journal-ar".*?</section>\s*</div>\s*</section>', re.S)
        self.assertEqual(arabic_group.search(home_before).group(), arabic_group.search(home_after).group())
        self.assertIn(b"Svensk text", self.owner.get("/studio/content/journal?journal=sv").data)
        self.assertNotIn(b"Svensk text", self.owner.get("/studio/content/journal?journal=ar").data)

    def test_video_draft_publish_and_confirm_delete(self):
        self.assertIn(b"no drafts yet", self.owner.get("/studio/content/drafts").data)
        new = "/studio/new?kind=video"
        saved = self.submit(new, action="save", title="")
        self.assertEqual(saved.status_code, 303)
        self.assertIn(b"Untitled draft", self.owner.get("/studio/content/drafts").data)
        draft = saved.location
        self.assertEqual(self.submit(draft, action="publish").status_code, 422)
        self.assertNotIn(b"New title", self.public.get("/videos").data)
        before = self.owner.get(draft)
        publish = self.submit(draft, before, action="publish", video_url="https://youtu.be/dQw4w9WgXcQ")
        self.assertEqual(publish.status_code, 303)
        self.assertIn(b"New title", self.public.get("/videos").data)
        self.assertEqual(self.submit(draft, before, action="publish").status_code, 404)
        self.assertEqual(self.owner.get("/studio/10/delete").status_code, 200)
        self.assertIn(b"New title", self.public.get("/journal/10").data)
        self.assertEqual(self.remove("/studio/10/delete").status_code, 303)
        self.assertEqual(self.public.get("/journal/10").status_code, 404)

    def test_discard_and_validation(self):
        route = "/studio/9/edit"
        invalid = json.dumps({"type": "doc", "content": [{"type": "paragraph", "content": [
            {"type": "text", "text": "Click", "marks": [
                {"type": "link", "attrs": {"href": "javascript:alert(1)"}}
            ]}
        ]}]})
        self.assertEqual(self.submit(route, action="save", document=invalid).status_code, 422)
        self.assertEqual(self.owner.post(route, data={"action": "save"}).status_code, 400)
        saved = self.submit(route, action="save")
        discard = saved.location.removesuffix("/edit") + "/discard"
        self.assertEqual(self.owner.get(discard).status_code, 200)
        self.assertEqual(self.public.get(discard).status_code, 302)
        self.assertEqual(self.remove(discard).status_code, 303)
        self.assertIn(b"Original content", self.public.get("/journal/9").data)
