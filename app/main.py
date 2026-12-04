"""FastAPI application factory."""
from __future__ import annotations
import os

from fastapi import FastAPI

from app.api.routes import router

app = FastAPI(
    title="Aptos Pricing Engine",
    version="1.0.0",
    description="B&B-exact promotion optimizer with LRM discount spread and 30-day claim management.",
)
app.include_router(router, prefix="/api/v1")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        workers=int(os.getenv("API_WORKERS", "2")),
    )
