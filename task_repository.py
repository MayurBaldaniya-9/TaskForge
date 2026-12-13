import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row


PROJECT_ROOT = Path(__file__).resolve().parent
load_dotenv(PROJECT_ROOT / ".env")


def _connect():
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError(
            "DATABASE_URL is not set. Copy .env.example to .env and configure it."
        )
    return psycopg.connect(database_url, row_factory=dict_row)


def initialize_database():
    schema = (PROJECT_ROOT / "schema.sql").read_text(encoding="utf-8")
    with _connect() as connection:
        connection.execute(schema)
        connection.execute("LOCK TABLE tasks IN EXCLUSIVE MODE")
        task_count = connection.execute(
            "SELECT COUNT(*) AS count FROM tasks"
        ).fetchone()["count"]
        if task_count == 0:
            with connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO tasks (title, done) VALUES (%s, %s)",
                    [
                        ("Learn PostgreSQL", False),
                        ("Containerize the API", False),
                        ("Verify database persistence", False),
                    ],
                )


def list_tasks():
    with _connect() as connection:
        return connection.execute(
            "SELECT id, title, done FROM tasks ORDER BY id"
        ).fetchall()


def get_task(task_id: int):
    with _connect() as connection:
        return connection.execute(
            "SELECT id, title, done FROM tasks WHERE id = %s",
            (task_id,),
        ).fetchone()


def create_task(title: str, done: bool):
    with _connect() as connection:
        return connection.execute(
            """
            INSERT INTO tasks (title, done)
            VALUES (%s, %s)
            RETURNING id, title, done
            """,
            (title, done),
        ).fetchone()


def update_task(task_id: int, title: str, done: bool):
    with _connect() as connection:
        return connection.execute(
            """
            UPDATE tasks
            SET title = %s, done = %s
            WHERE id = %s
            RETURNING id, title, done
            """,
            (title, done, task_id),
        ).fetchone()


def delete_task(task_id: int) -> bool:
    with _connect() as connection:
        deleted = connection.execute(
            "DELETE FROM tasks WHERE id = %s RETURNING id",
            (task_id,),
        ).fetchone()
    return deleted is not None
