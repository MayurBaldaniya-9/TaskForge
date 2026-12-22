from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import ValidationError

import llm_service
import task_repository


@asynccontextmanager
async def lifespan(app: FastAPI):
    task_repository.initialize_database()
    yield


app = FastAPI(lifespan=lifespan)


@app.exception_handler(HTTPException)
async def handle_http_exception(request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": exc.detail},
        headers=exc.headers,
    )


@app.get("/")
def read_root():
    return {"message": "Hello, server!"}


@app.get("/tasks")
def list_tasks():
    return task_repository.list_tasks()


@app.get("/tasks/{task_id}")
def get_task(task_id: int):
    row = task_repository.get_task(task_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return row


async def parse_task_body(
    request: Request, include_done: bool = False
) -> tuple[str, bool]:
    try:
        payload = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid JSON body")

    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Request body must be an object")

    title = payload.get("title")
    if not isinstance(title, str) or not title.strip():
        raise HTTPException(status_code=400, detail="Title is required")

    if include_done:
        done = payload.get("done")
        if not isinstance(done, bool):
            raise HTTPException(status_code=400, detail="Done must be a boolean")
        return title, done

    return title, False


@app.post("/tasks", status_code=201)
async def create_task(request: Request):
    title, done = await parse_task_body(request)
    return task_repository.create_task(title, done)


@app.put("/tasks/{task_id}")
async def update_task(task_id: int, request: Request):
    title, done = await parse_task_body(request, include_done=True)
    row = task_repository.update_task(task_id, title, done)
    if row is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return row


@app.delete("/tasks/{task_id}", status_code=204)
def delete_task(task_id: int):
    if not task_repository.delete_task(task_id):
        raise HTTPException(status_code=404, detail="Task not found")
    return Response(status_code=204)


@app.post("/triage", response_model=llm_service.TriageResult)
async def triage_message(request: Request):
    try:
        payload = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="body: Invalid JSON body")

    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="body: Must be a JSON object")

    try:
        data = llm_service.TriageInput.model_validate(payload)
    except ValidationError as exc:
        error = exc.errors()[0]
        field = ".".join(str(part) for part in error["loc"]) or "body"
        raise HTTPException(
            status_code=400,
            detail=f"{field}: {error['msg']}",
        ) from exc

    try:
        return await llm_service.triage(data.text)
    except llm_service.LLMTimeoutError as exc:
        raise HTTPException(status_code=504, detail="LLM request timed out") from exc
    except llm_service.InvalidModelOutput as exc:
        raise HTTPException(
            status_code=422,
            detail="The model could not produce a valid triage response; output was quarantined.",
        ) from exc
    except llm_service.ProviderConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except llm_service.ProviderRequestError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc