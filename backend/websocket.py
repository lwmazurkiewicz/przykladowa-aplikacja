"""Demonstracyjny backend czasu rzeczywistego: FastAPI + WebSocket.

Uruchomienie:
    python -m venv .venv
    source .venv/bin/activate
    pip install "fastapi[standard]"
    fastapi dev realtime_fastapi.py

REST:      http://127.0.0.1:8000/tasks
WebSocket: ws://127.0.0.1:8000/ws/tasks
Dokumentacja: http://127.0.0.1:8000/docs
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

app = FastAPI(title="Realtime Tasks Demo", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:4200"],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class Task(BaseModel):
    id: str
    title: str
    completed: bool = False
    created_at: datetime


class TaskEvent(BaseModel):
    type: Literal["task.created", "task.updated", "snapshot", "pong"]
    data: Task | list[Task] | None = None
    event_id: str = Field(default_factory=lambda: str(uuid4()))
    sent_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ConnectionManager:
    """Rejestr połączeń w jednym procesie demonstracyjnym."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._connections.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self._connections.discard(websocket)

    async def send(self, websocket: WebSocket, event: TaskEvent) -> None:
        await websocket.send_json(event.model_dump(mode="json"))

    async def broadcast(self, event: TaskEvent) -> None:
        stale: list[WebSocket] = []
        payload = event.model_dump(mode="json")
        for websocket in tuple(self._connections):
            try:
                await websocket.send_json(payload)
            except Exception:
                stale.append(websocket)
        for websocket in stale:
            self.disconnect(websocket)


manager = ConnectionManager()
tasks: dict[str, Task] = {}


@app.get("/tasks", response_model=list[Task])
def list_tasks() -> list[Task]:
    return list(tasks.values())


@app.post("/tasks", response_model=Task, status_code=status.HTTP_201_CREATED)
async def create_task(command: TaskCreate) -> Task:
    task = Task(
        id=str(uuid4()),
        title=command.title,
        created_at=datetime.now(timezone.utc),
    )
    tasks[task.id] = task

    await manager.broadcast(TaskEvent(type="task.created", data=task))
    return task


@app.post("/tasks/{task_id}/toggle", response_model=Task)
async def toggle_task(task_id: str) -> Task:
    task = tasks[task_id]
    updated = task.model_copy(update={"completed": not task.completed})
    tasks[task_id] = updated

    await manager.broadcast(TaskEvent(type="task.updated", data=updated))
    return updated


@app.websocket("/ws/tasks")
async def task_events(websocket: WebSocket) -> None:
    await manager.connect(websocket)
    try:
        # Snapshot usuwa lukę między wejściem na stronę a pierwszym zdarzeniem.
        await manager.send(
            websocket,
            TaskEvent(type="snapshot", data=list(tasks.values())),
        )

        while True:
            message = await websocket.receive_json()
            if message.get("type") == "ping":
                await manager.send(websocket, TaskEvent(type="pong"))
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception:
        manager.disconnect(websocket)
        await websocket.close(code=1011)
