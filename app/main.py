from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router
from app.db.engine import ping_db

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI()
app.include_router(router)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/health")
async def health():
    try:
        await ping_db()
    except Exception:
        return JSONResponse(status_code=503, content={"status": "error", "db": "error"})
    return {"status": "ok", "db": "ok"}


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")
