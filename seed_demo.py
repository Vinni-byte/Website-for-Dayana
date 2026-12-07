"""Add the four sample journal posts to the configured Flask database."""

import sqlite3
from contextlib import closing

from app import create_app


DEMO_POSTS = (
    (
        "Sample: A slower Sunday",
        "I left my phone at home and walked to the bakery. By the time I got back, "
        "the coffee had gone cold, but the bread was still warm.",
    ),
    (
        "Sample: The things we keep",
        "There’s a shoebox full of ticket stubs in the closet. I rarely open it, "
        "but when I do, I can remember exactly who I was with on those nights.",
    ),
    (
        "Sample: Notes from a rainy afternoon",
        "The rain started halfway through a page I’d been trying to write all morning. "
        "I closed the notebook and sat by the window until the streetlights came on.",
    ),
    (
        "Sample: A walk before sunset",
        "I took the longer way home today. The light caught the tops of the buildings "
        "for a minute, and everyone at the crossing seemed to look up at once.",
    ),
)


def main():
    database = create_app().config["DATABASE"]
    with closing(sqlite3.connect(database)) as connection, connection:
        inserted = connection.executemany(
            """
            INSERT INTO posts (title, body)
            SELECT ?, ?
            WHERE NOT EXISTS (SELECT 1 FROM posts WHERE title = ?)
            """,
            [(title, body, title) for title, body in DEMO_POSTS],
        ).rowcount

    print(f"Added {inserted} sample post(s) to {database}.")


if __name__ == "__main__":
    main()
