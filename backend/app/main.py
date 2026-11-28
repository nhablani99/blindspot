from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.conversations.routes import router as conversations_router
from app.intake.routes import router as intake_router
from app.notifications.routes import router as notifications_router
from app.orders.routes import router as orders_router
from app.po.routes import router as po_router

app = FastAPI(title="Inbound API")
app.include_router(po_router)
app.include_router(conversations_router)
app.include_router(orders_router)
app.include_router(intake_router)
app.include_router(notifications_router)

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
