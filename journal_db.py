import sqlite3


def connect(database):
    connection = sqlite3.connect(database)
    connection.row_factory = sqlite3.Row
    connection.create_function("casefold", 1, str.casefold, deterministic=True)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def migrate(connection):
    connection.execute("BEGIN IMMEDIATE")
    if connection.execute("PRAGMA user_version").fetchone()[0] >= 1:
        return

    statements = (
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
        "PRAGMA user_version = 1",
    )
    for statement in statements:
        connection.execute(statement)
