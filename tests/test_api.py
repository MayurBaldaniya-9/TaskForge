import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import main


class TaskApiTests(unittest.TestCase):
    def setUp(self):
        self.tasks = [
            {"id": 1, "title": "Learn PostgreSQL", "done": False},
            {"id": 2, "title": "Containerize the API", "done": False},
            {"id": 3, "title": "Verify database persistence", "done": False},
        ]
        self.next_id = 4
        self.patches = [
            patch.object(main.task_repository, "initialize_database"),
            patch.object(
                main.task_repository,
                "list_tasks",
                side_effect=self._list_tasks,
            ),
            patch.object(
                main.task_repository,
                "get_task",
                side_effect=self._get_task,
            ),
            patch.object(
                main.task_repository,
                "create_task",
                side_effect=self._create_task,
            ),
            patch.object(
                main.task_repository,
                "update_task",
                side_effect=self._update_task,
            ),
            patch.object(
                main.task_repository,
                "delete_task",
                side_effect=self._delete_task,
            ),
        ]
        for patcher in self.patches:
            patcher.start()
            self.addCleanup(patcher.stop)

        self.client = TestClient(main.app)
        self.client.__enter__()
        self.addCleanup(self._close_client)

    def _close_client(self):
        self.client.__exit__(None, None, None)

    def _list_tasks(self):
        return list(self.tasks)

    def _get_task(self, task_id):
        return next((task for task in self.tasks if task["id"] == task_id), None)

    def _create_task(self, title, done):
        task = {"id": self.next_id, "title": title, "done": done}
        self.next_id += 1
        self.tasks.append(task)
        return task

    def _update_task(self, task_id, title, done):
        task = self._get_task(task_id)
        if task is None:
            return None
        task.update(title=title, done=done)
        return task

    def _delete_task(self, task_id):
        task = self._get_task(task_id)
        if task is None:
            return False
        self.tasks.remove(task)
        return True

    def test_list_and_get_keep_the_task_response_shape(self):
        response = self.client.get("/tasks")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), self.tasks)
        self.assertEqual(self.client.get("/tasks/1").json(), self.tasks[0])

    def test_crud_status_codes_and_validation(self):
        self.assertEqual(
            self.client.post("/tasks", json={"title": ""}).status_code,
            400,
        )
        self.assertEqual(
            self.client.post("/tasks", json={"title": "Missing"}).status_code,
            201,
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
        self.assertEqual(
            updated.json(),
            {"id": task_id, "title": "Test CRUD complete", "done": True},
        )
        self.assertEqual(
            self.client.put(
                f"/tasks/{task_id}",
                json={"title": "Invalid done", "done": "yes"},
            ).status_code,
            400,
        )

        self.assertEqual(self.client.get("/tasks/999").status_code, 404)
        self.assertEqual(
            self.client.put(
                "/tasks/999",
                json={"title": "Missing", "done": False},
            ).status_code,
            404,
        )
        deleted = self.client.delete(f"/tasks/{task_id}")
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(deleted.content, b"")
        self.assertEqual(self.client.delete(f"/tasks/{task_id}").status_code, 404)


if __name__ == "__main__":
    unittest.main()
