# A3: Containerize your stack

The Python-lane continuation of the Task API. The FastAPI routes keep the A2 request and response behavior while `task_repository.py` stores tasks in PostgreSQL. Docker Compose starts the API and database together.

## Run the whole stack

Install Docker Desktop (or Podman with Compose support), then copy the example settings and start the services:

```powershell
Copy-Item .env.example .env
docker compose up --build
```

`.env` provides `POSTGRES_USER`, `POSTGRES_PASSWORD`, and `POSTGRES_DB`; Compose uses them to configure Postgres and builds the API's `DATABASE_URL` with the internal database host `db`. For local development outside Compose, `DATABASE_URL` in `.env` uses `localhost`. Use a URL-safe password and keep `.env` private; it is ignored by Git.

The API is available at `http://localhost:8000`; interactive docs are at `http://localhost:8000/docs`. Stop the stack with Ctrl+C. To stop and remove the containers while preserving rows, run:

```powershell
docker compose down
docker compose up --build
```

Do not add `-v` to `docker compose down` when you want to keep the database. The named `taskdata` volume outlives the database container.

## Endpoints

| Method | Path | Behavior |
| --- | --- | --- |
| GET | `/tasks` | Return all tasks |
| GET | `/tasks/{id}` | Return one task or `404` |
| POST | `/tasks` | Create a task with a non-empty `title`; returns `201` |
| PUT | `/tasks/{id}` | Replace `title` and boolean `done`; invalid body returns `400` |
| DELETE | `/tasks/{id}` | Delete a task; returns an empty `204` response |

Task responses use `id`, `title`, and `done`. Unknown IDs return `404` with `{"error":"Task not found"}`. Database access and parameterized PostgreSQL statements live in `task_repository.py`; the routes do not contain SQL.

Example request and expected response for a newly initialized database:

```powershell
curl.exe -i http://localhost:8000/tasks
```

```text
HTTP/1.1 200 OK
content-type: application/json

[{"id":1,"title":"Learn PostgreSQL","done":false},{"id":2,"title":"Containerize the API","done":false},{"id":3,"title":"Verify database persistence","done":false}]
```

## Inspect Postgres and prove persistence

```powershell
docker compose exec db psql -U postgres -d tasks -c "\dt"
docker compose exec db psql -U postgres -d tasks -c "SELECT id, title, done FROM tasks ORDER BY id;"
```

Create a task through the API, run `docker compose down`, then `docker compose up --build` and request `/tasks` again. The created row should remain because Compose retains the `taskdata` volume. The app creates the `tasks` table from `schema.sql` if needed and seeds three examples only when the table is empty.

## Verify the API and repository

Run the unit tests (they use a test repository so no running PostgreSQL service is needed):

```powershell
python -m unittest discover -s tests -v
```

## Database screenshot

The Compose stack was verified locally: `GET /tasks` returned `200`, invalid task input returned `400`, unknown IDs returned `404`, and delete returned an empty `204`. A created and updated task remained in both the API and Postgres after `docker compose down` followed by `docker compose up -d`.

For the submission screenshot, run the `psql` commands above and capture the `tasks` table and rows. Save the image as `docs/postgres-tasks.png` and add it here once captured.
