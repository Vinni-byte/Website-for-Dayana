import sqlite3


def connect(database):
    connection = sqlite3.connect(database)
    connection.row_factory = sqlite3.Row
    connection.create_function("casefold", 1, str.casefold, deterministic=True)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def migrate(connection):
    connection.execute("BEGIN IMMEDIATE")
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version < 1:
        for statement in CONTENT_SCHEMA:
            connection.execute(statement)
    if version < 2:
        for statement in STUDIO_SCHEMA:
            connection.execute(statement)
    if version < 3:
        for statement in TOTP_SCHEMA:
            connection.execute(statement)
    if version < 4:
        for statement in EDITOR_SCHEMA:
            connection.execute(statement)
    if version < 5:
        for statement in MEDIA_SCHEMA:
            connection.execute(statement)
    if version < 6:
        for table in ("posts", "post_drafts"):
            connection.execute(
                f"ALTER TABLE {table} ADD COLUMN show_cover_in_article INTEGER NOT NULL DEFAULT 0"
                " CHECK (show_cover_in_article IN (0, 1))"
            )
            connection.execute(
                f"UPDATE {table} SET show_cover_in_article = 1"
                " WHERE cover_id IS NOT NULL AND video_id IS NULL"
            )
    if version < 7:
        for table in ("posts", "post_drafts"):
            connection.execute(
                f"ALTER TABLE {table} ADD COLUMN journal_code TEXT NOT NULL DEFAULT 'en'"
                " CHECK (journal_code IN ('en', 'sv', 'ar'))"
            )
        connection.execute("CREATE INDEX posts_journal_recent ON posts(journal_code, id DESC)")
        connection.execute("PRAGMA user_version = 7")


CONTENT_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS posts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        body TEXT NOT NULL,
        video_id TEXT,
        published_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE collections (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL CHECK (kind IN ('category', 'topic', 'series')),
        name TEXT NOT NULL COLLATE NOCASE,
        UNIQUE (kind, name)
    )""",
    "ALTER TABLE posts ADD COLUMN category_id INTEGER REFERENCES collections ON DELETE SET NULL",
    "ALTER TABLE posts ADD COLUMN series_id INTEGER REFERENCES collections ON DELETE SET NULL",
    "ALTER TABLE posts ADD COLUMN series_order INTEGER",
    "ALTER TABLE posts ADD COLUMN video_description TEXT",
    "ALTER TABLE posts ADD COLUMN video_duration INTEGER",
    """CREATE TABLE post_topics (
        post_id INTEGER NOT NULL REFERENCES posts ON DELETE CASCADE,
        topic_id INTEGER NOT NULL REFERENCES collections ON DELETE CASCADE,
        PRIMARY KEY (post_id, topic_id)
    )""",
    "CREATE INDEX posts_category ON posts(category_id)",
    "CREATE INDEX posts_series ON posts(series_id, series_order)",
    "CREATE INDEX post_topics_topic ON post_topics(topic_id)",
)


STUDIO_SCHEMA = (
    """CREATE TABLE studio_account (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        password_hash TEXT NOT NULL
    )""",
    """CREATE TABLE studio_sessions (
        token_hash TEXT PRIMARY KEY,
        expires_at INTEGER NOT NULL,
        last_seen INTEGER NOT NULL
    )""",
    """CREATE TABLE studio_setup (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        token_hash TEXT NOT NULL,
        expires_at INTEGER NOT NULL
    )""",
    """CREATE TABLE studio_attempts (
        bucket TEXT PRIMARY KEY,
        count INTEGER NOT NULL,
        expires_at INTEGER NOT NULL
    )""",
)


TOTP_SCHEMA = (
    """CREATE TABLE studio_totp (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        secret BLOB NOT NULL,
        last_step INTEGER NOT NULL
    )""",
    """CREATE TABLE studio_recovery_codes (
        code_hash TEXT PRIMARY KEY
    )""",
    """CREATE TABLE studio_challenges (
        token_hash TEXT PRIMARY KEY,
        expires_at INTEGER NOT NULL
    )""",
    """CREATE TABLE studio_enrollment (
        session_hash TEXT PRIMARY KEY REFERENCES studio_sessions(token_hash) ON DELETE CASCADE,
        secret BLOB NOT NULL,
        expires_at INTEGER NOT NULL
    )""",
)


EDITOR_SCHEMA = (
    "ALTER TABLE posts ADD COLUMN rich_body TEXT",
    "ALTER TABLE posts ADD COLUMN updated_at TEXT",
    "ALTER TABLE posts ADD COLUMN revision INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE posts ADD COLUMN origin_draft TEXT",
    "CREATE UNIQUE INDEX posts_origin_draft ON posts(origin_draft)",
    """CREATE TABLE post_drafts (
        id TEXT PRIMARY KEY NOT NULL,
        post_id INTEGER UNIQUE REFERENCES posts(id) ON DELETE CASCADE,
        revision INTEGER NOT NULL,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        title TEXT NOT NULL,
        body TEXT NOT NULL,
        rich_body TEXT,
        video_id TEXT,
        video_description TEXT,
        video_duration INTEGER,
        category_id INTEGER REFERENCES collections(id) ON DELETE SET NULL,
        series_id INTEGER REFERENCES collections(id) ON DELETE SET NULL,
        series_order INTEGER,
        kind TEXT NOT NULL CHECK (kind IN ('journal', 'video'))
    )""",
    """CREATE TABLE draft_topics (
        draft_id TEXT NOT NULL REFERENCES post_drafts(id) ON DELETE CASCADE,
        topic_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
        PRIMARY KEY (draft_id, topic_id)
    )""",
)


MEDIA_SCHEMA = (
    """CREATE TABLE media_store (id TEXT PRIMARY KEY NOT NULL)""",
    "INSERT INTO media_store VALUES (lower(hex(randomblob(16))))",
    """CREATE TABLE media_assets (
        id TEXT PRIMARY KEY NOT NULL,
        name TEXT NOT NULL,
        alt TEXT NOT NULL DEFAULT '',
        caption TEXT NOT NULL DEFAULT '',
        width INTEGER NOT NULL,
        height INTEGER NOT NULL,
        stored_bytes INTEGER NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    "ALTER TABLE posts ADD COLUMN cover_id TEXT REFERENCES media_assets(id)",
    "ALTER TABLE posts ADD COLUMN cover_alt TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE posts ADD COLUMN cover_caption TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE post_drafts ADD COLUMN cover_id TEXT REFERENCES media_assets(id)",
    "ALTER TABLE post_drafts ADD COLUMN cover_alt TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE post_drafts ADD COLUMN cover_caption TEXT NOT NULL DEFAULT ''",
    """CREATE TABLE post_media (
        post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
        media_id TEXT NOT NULL REFERENCES media_assets(id),
        PRIMARY KEY (post_id, media_id)
    )""",
    """CREATE TABLE draft_media (
        draft_id TEXT NOT NULL REFERENCES post_drafts(id) ON DELETE CASCADE,
        media_id TEXT NOT NULL REFERENCES media_assets(id),
        PRIMARY KEY (draft_id, media_id)
    )""",
    "CREATE INDEX post_media_asset ON post_media(media_id)",
    "CREATE INDEX draft_media_asset ON draft_media(media_id)",
)
