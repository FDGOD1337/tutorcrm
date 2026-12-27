"""Local HTTP interface. No external services or accounts."""
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import storage as store

STATIC = Path(__file__).parent / "static"


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Student(Input):
    name: str = Field(min_length=1, max_length=60)
    subject: str = Field(min_length=1, max_length=60)
    fee: int = Field(strict=True, gt=0, le=1_000_000)


class Lesson(Input):
    student_id: int = Field(strict=True, gt=0, le=2**63 - 1)
    day: date = Field(ge=date(2000, 1, 1), le=date(2100, 12, 31))
    start: int = Field(strict=True, ge=0, lt=1440)
    duration: int = Field(strict=True, ge=15, le=240)
    fee: int | None = Field(None, strict=True, gt=0, le=1_000_000)


class Status(Input):
    status: Literal["done", "cancelled"]


class Payment(Input):
    amount: int = Field(strict=True, gt=0, le=1_000_000)


class PaymentReceipt(BaseModel):
    id: int


PaymentKey = Annotated[str | None, Header(
    alias="Idempotency-Key", min_length=1, max_length=128,
    pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$",
    description="Один ключ на платёж. При повторной отправке используйте прежний ключ.",
)]


def create_app(path, *, demo=False):
    store.initialize(path)
    if demo:
        store.seed(path)
    app = FastAPI(title="TutorCRM", docs_url=None, redoc_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        origin = request.headers.get("origin")
        if request.method not in {"GET", "HEAD"}:
            if origin and origin != str(request.base_url).rstrip("/"):
                return JSONResponse({"detail": "Другой источник запроса"}, status_code=403)
            if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
                return JSONResponse({"detail": "Нужен JSON"}, status_code=415)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    @app.exception_handler(store.Conflict)
    async def conflict(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(store.Missing)
    async def missing(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/api/state")
    def state():
        with store.connection(path) as db:
            return {**store.snapshot(db), "demo": demo}

    @app.post("/api/students", status_code=201)
    def student(data: Student):
        with store.connection(path, write=True) as db:
            return {"id": store.add_student(db, **data.model_dump())}

    @app.post("/api/lessons", status_code=201)
    def lesson(data: Lesson):
        with store.connection(path, write=True) as db:
            return {"id": store.schedule(db, **data.model_dump(mode="json"))}

    @app.patch("/api/lessons/{lesson_id}")
    def status(lesson_id: int, data: Status):
        if not 0 < lesson_id < 2**63:
            raise store.Missing("Занятие не найдено")
        with store.connection(path, write=True) as db:
            store.finish(db, lesson_id, data.status)
        return {"status": data.status}

    @app.post("/api/lessons/{lesson_id}/payments", status_code=201, responses={
        200: {"model": PaymentReceipt, "description": "Повтор ранее учтённого платежа"},
        404: {"description": "Занятие не найдено"},
        409: {"description": "Конфликт ключа, статуса занятия или остатка долга"},
    })
    def payment(lesson_id: int, data: Payment, request: Request, response: Response,
                key: PaymentKey = None) -> PaymentReceipt:
        """Записать оплату. Без ключа каждый запрос считается отдельным платежом."""
        if len(request.headers.getlist("Idempotency-Key")) > 1:
            raise HTTPException(422, "Укажите Idempotency-Key только один раз.")
        if not 0 < lesson_id < 2**63:
            raise store.Missing("Занятие не найдено")
        with store.connection(path, write=True) as db:
            payment_id, created = store.record_payment(db, lesson_id, data.amount, key)
        response.status_code = 201 if created else 200
        return PaymentReceipt(id=payment_id)

    return app
