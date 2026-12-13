import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import main


class TaskApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)

        database_path = Path(self.temp_dir.name) / "tasks.db"
        database_patcher = patch.object(main, "DB_PATH", database_path)
        database_patcher.start()
        self.addCleanup(database_patcher.stop)

        postgres_patcher = patch.object(
            main.task_repository, "initialize_database"
        )
        postgres_patcher.start()
        self.addCleanup(postgres_patcher.stop)

        list_patcher = patch.object(
            main.task_repository,
            "list_tasks",
            side_effect=self._read_legacy_tasks,
        )
        list_patcher.start()
        self.addCleanup(list_patcher.stop)

        get_patcher = patch.object(
            main.task_repository,
            "get_task",
            side_effect=self._read_legacy_task,
        )
        get_patcher.start()
        self.addCleanup(get_patcher.stop)

        self.client = TestClient(main.app)
        self.client.__enter__()
        self.addCleanup(self._close_client)

    def _close_client(self):
        self.client.__exit__(None, None, None)

    def _read_legacy_tasks(self):
        with closing(sqlite3.connect(main.DB_PATH)) as connection, connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute("SELECT * FROM tasks").fetchall()
        return [
            {"id": row["id"], "title": row["title"], "done": bool(row["done"])}
            for row in rows
        ]

    def _read_legacy_task(self, task_id):
        return next(
            (task for task in self._read_legacy_tasks() if task["id"] == task_id),
            None,
        )

    def _restart_client(self):
        self.client.__exit__(None, None, None)
        self.client = TestClient(main.app)
        self.client.__enter__()

    def test_seed_runs_once_and_data_survives_restart(self):
        initial_tasks = self.client.get("/tasks").json()
        self.assertEqual(len(initial_tasks), 3)

        created = self.client.post("/tasks", json={"title": "Keep this task"})
        task_id = created.json()["id"]
        self._restart_client()

        tasks = self.client.get("/tasks").json()
        self.assertEqual(len(tasks), 4)
        self.assertEqual(
            self.client.get(f"/tasks/{task_id}").json()["title"],
            "Keep this task",
        )

    def test_crud_status_codes_and_validation(self):
        self.assertEqual(
            self.client.post("/tasks", json={"title": ""}).status_code,
            400,
        )

        created = self.client.post("/tasks", json={"title": "Test CRUD"})
        self.assertEqual(created.status_code, 201)
        task_id = created.json()["id"]
        self.assertFalse(created.json()["done"])

        updated = self.client.put(
            f"/tasks/{task_id}",
            json={"title": "Test CRUD complete", "done": True},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertTrue(updated.json()["done"])
        self.assertEqual(
            self.client.put(
                f"/tasks/{task_id}",
                json={"title": "Invalid done", "done": "yes"},
            ).status_code,
            400,
        )

        self.assertEqual(self.client.get("/tasks/999").status_code, 404)
        deleted = self.client.delete(f"/tasks/{task_id}")
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(deleted.content, b"")
        self.assertEqual(self.client.delete(f"/tasks/{task_id}").status_code, 404)

    def test_direct_sql_changes_are_visible_through_api(self):
        with closing(sqlite3.connect(main.DB_PATH)) as connection, connection:
            connection.execute("UPDATE tasks SET done = 1 WHERE id = ?", (1,))

        response = self.client.get("/tasks/1")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["done"])


if __name__ == "__main__":
    unittest.main()
