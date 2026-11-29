import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.agents.routes import router as memory_router
from app.agents.scheduler import INTERVAL_MINUTES, build_scheduler
from app.assistant.debug import router as search_debug_router
from app.assistant.routes import router as assistant_router
from app.auth import require_user
from app.checkpoint import close_checkpointer, get_checkpointer
from app.config import settings
from app.comms.routes import router as comms_router
from app.conversations.routes import router as conversations_router
from app.emails.routes import router as emails_router
from app.intake.routes import router as intake_router
from app.notifications.routes import router as notifications_router
from app.orders.routes import router as orders_router
from app.po.routes import router as po_router
from app.shipments.routes import router as shipments_router
from app.tasks.routes import router as tasks_router
from app.updates.routes import router as updates_router

logger = logging.getLogger(__name__)


# Open the checkpointer before taking traffic and release its pool on shutdown. Its setup() builds
# indexes CONCURRENTLY, which waits for every older open transaction; at startup there are none.
# The memory agent's scheduler starts after it and stops first.
@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    get_checkpointer()
    scheduler = build_scheduler() if settings.scheduler_enabled else None
    if scheduler:
        scheduler.start()
        logger.info("memory_scheduler_started every_minutes=%d", INTERVAL_MINUTES)
    try:
        yield
    finally:
        if scheduler:
            scheduler.shutdown(wait=False)
        close_checkpointer()


app = FastAPI(title="Inbound API", lifespan=lifespan)
app.include_router(po_router)
app.include_router(conversations_router)
app.include_router(orders_router)
app.include_router(intake_router)
app.include_router(notifications_router)
app.include_router(updates_router)
app.include_router(emails_router)
app.include_router(shipments_router)
app.include_router(tasks_router)
app.include_router(comms_router)
app.include_router(memory_router)
app.include_router(assistant_router)
app.include_router(search_debug_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Report that the API process is up (used by Railway health checks).
@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


# Return the signed-in user's Clerk id; a cheap way to check that a session token is accepted.
@app.get("/api/me")
def me(user_id: str = Depends(require_user)) -> dict[str, str]:
    return {"user_id": user_id}
