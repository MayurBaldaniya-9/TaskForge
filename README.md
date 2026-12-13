# A3: Containerize your stack

The Python-lane continuation of the Task API. A3 moves the A2 FastAPI app from SQLite to PostgreSQL, then runs the API and database together with Docker Compose.

## Stage 0: PostgreSQL in Docker

Install Docker Desktop or Podman, then start a local PostgreSQL container with a persistent named volume:

```powershell
docker run --name taskdb `
  -e POSTGRES_USER=postgres `
  -e POSTGRES_PASSWORD=replace-with-a-local-password `
  -e POSTGRES_DB=tasks `
  -p 5432:5432 `
  -v taskdata:/var/lib/postgresql/data `
  -d postgres
```

Check it with `docker ps`. The `taskdata` volume keeps the database files when the container is stopped or removed. Local secrets and virtual environments are excluded by `.gitignore`.
