from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictBool, StrictInt

import config
import workqueue

router = APIRouter()


def err(msg, code=400):
    return JSONResponse({"error": msg}, status_code=code)


def safe(fn, *a):
    try:
        return fn(*a)
    except ValueError as e:
        return err(str(e))


class NewJob(BaseModel):
    prompt: str
    run_when: str = "idle"


class MoveJob(BaseModel):
    dir: str


class QueueSettings(BaseModel):
    workqueue_on: StrictBool | None = None
    workqueue_idle_min: StrictInt | None = None


def _settings():
    cfg = config.load()
    return {"workqueue_on": cfg["workqueue_on"], "workqueue_idle_min": cfg["workqueue_idle_min"]}


@router.get("/api/workqueue")
def queue_list():
    return {"jobs": workqueue.list_(), "summary": workqueue.summary(), "settings": _settings()}


@router.post("/api/workqueue")
def queue_add(body: NewJob):
    return safe(workqueue.add, body.prompt, body.run_when)


@router.post("/api/workqueue/clear")
def queue_clear():
    return {"removed": workqueue.clear_finished()}


@router.post("/api/workqueue/settings")
def queue_settings(body: QueueSettings):
    minutes = body.workqueue_idle_min
    if minutes is not None and not 1 <= minutes <= 240:
        return err("Idle minutes must be from 1 to 240.")
    config.update(lambda cfg: cfg.update(body.model_dump(exclude_none=True)))
    return _settings()


@router.post("/api/workqueue/{job_id}/cancel")
def queue_cancel(job_id: int):
    return safe(workqueue.cancel, job_id)


@router.post("/api/workqueue/{job_id}/retry")
def queue_retry(job_id: int):
    return safe(workqueue.retry, job_id)


@router.post("/api/workqueue/{job_id}/move")
def queue_move(job_id: int, body: MoveJob):
    return safe(workqueue.move, job_id, body.dir)
