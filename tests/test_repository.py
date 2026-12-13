import unittest
from unittest.mock import MagicMock, patch

import task_repository


class TaskRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.connection = MagicMock()
        self.connection.__enter__.return_value = self.connection
        self.cursor_context = MagicMock()
        self.cursor_context.__enter__.return_value = self.cursor_context
        self.connection.cursor.return_value = self.cursor_context
        self.cursor = MagicMock()
        self.connection.execute.return_value = self.cursor

    def test_initialization_seeds_only_an_empty_table(self):
        self.cursor.fetchone.return_value = {"count": 0}
        with patch.object(task_repository, "_connect", return_value=self.connection):
            task_repository.initialize_database()

        self.assertEqual(self.connection.execute.call_count, 3)
        self.assertEqual(self.cursor_context.executemany.call_count, 1)
        self.assertEqual(
            len(self.cursor_context.executemany.call_args.args[1]), 3
        )

    def test_initialization_does_not_duplicate_existing_rows(self):
        self.cursor.fetchone.return_value = {"count": 3}
        with patch.object(task_repository, "_connect", return_value=self.connection):
            task_repository.initialize_database()

        self.cursor_context.executemany.assert_not_called()

    def test_get_task_binds_id_as_a_query_parameter(self):
        row = {"id": 7, "title": "Parameterized", "done": False}
        self.cursor.fetchone.return_value = row
        with patch.object(task_repository, "_connect", return_value=self.connection):
            result = task_repository.get_task(7)

        sql, parameters = self.connection.execute.call_args.args
        self.assertIn("WHERE id = %s", sql)
        self.assertEqual(parameters, (7,))
        self.assertEqual(result, row)

    def test_create_and_update_bind_values_as_query_parameters(self):
        row = {"id": 7, "title": "Updated", "done": True}
        self.cursor.fetchone.return_value = row
        with patch.object(task_repository, "_connect", return_value=self.connection):
            created = task_repository.create_task("New task", False)
            create_sql, create_params = self.connection.execute.call_args.args
            updated = task_repository.update_task(7, "Updated", True)
            update_sql, update_params = self.connection.execute.call_args.args

        self.assertIn("RETURNING id, title, done", create_sql)
        self.assertEqual(create_params, ("New task", False))
        self.assertIn("WHERE id = %s", update_sql)
        self.assertEqual(update_params, ("Updated", True, 7))
        self.assertEqual(created, row)
        self.assertEqual(updated, row)

    def test_delete_reports_if_a_row_was_removed(self):
        self.cursor.fetchone.return_value = {"id": 7}
        with patch.object(task_repository, "_connect", return_value=self.connection):
            deleted = task_repository.delete_task(7)

        sql, parameters = self.connection.execute.call_args.args
        self.assertIn("DELETE FROM tasks WHERE id = %s", sql)
        self.assertEqual(parameters, (7,))
        self.assertTrue(deleted)

        self.cursor.fetchone.return_value = None
        with patch.object(task_repository, "_connect", return_value=self.connection):
            deleted = task_repository.delete_task(999)
        self.assertFalse(deleted)


if __name__ == "__main__":
    unittest.main()
