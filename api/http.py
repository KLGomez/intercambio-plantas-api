from collections.abc import Callable
from typing import Annotated

from fastapi import FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware

from .access import Access, router
from .album import router as album_router
from .calendar import router as calendar_router
from .meetings import MeetingReader, PublicMeeting
from .photos import Photos
from .transfers import router as delivery_router


def create_app(
    reader: Callable[[Request], MeetingReader],
    origin: str | None = None,
    access: Callable[[Request], Access] | None = None,
    photos: Photos | None = None,
) -> FastAPI:
    app = FastAPI(title="Intercambio de Plantas", version="0.1.0")
    app.state.access = access
    app.state.photos = photos
    app.include_router(album_router)
    app.include_router(delivery_router)
    app.include_router(router)
    app.include_router(calendar_router)

    @app.middleware("http")
    async def private_cache(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/v1/") and request.url.path != "/v1/meetings":
            response.headers["Cache-Control"] = "private, no-store"
        return response

    if origin:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[origin],
            allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
            allow_headers=["Authorization", "Content-Type"],
        )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/v1/meetings", summary="Próximos encuentros públicos")
    async def meetings(
        request: Request,
        zone: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    ) -> list[PublicMeeting]:
        """Hasta tres encuentros por fecha. Horarios en segundos Unix UTC."""
        return await reader(request).upcoming(zone)

    return app
