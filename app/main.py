import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.db.connection import get_pool, close_pool
from app.api import commands, queries, projections


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: warm up pool
    await get_pool()
    yield
    # Shutdown: close pool
    await close_pool()


app = FastAPI(
    title="Bank Account Management System",
    description="Event Sourcing + CQRS Bank API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register routers
app.include_router(commands.router)
app.include_router(queries.router)
app.include_router(projections.router)


@app.get("/health")
async def health():
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
        return {"status": "healthy"}
    except Exception as e:
        return JSONResponse(status_code=503, content={"status": "unhealthy", "error": str(e)})


@app.get("/")
async def root():
    return {"message": "Bank Account Management System - Event Sourcing & CQRS"}
