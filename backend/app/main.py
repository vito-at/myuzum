import logging
import os

from fastapi import FastAPI

from app.routers import auth, costs, export, extension, reports, shops, slots, telegram

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="MyUzum — учёт продаж Uzum", docs_url="/api/docs", openapi_url="/api/openapi.json")
for r in (auth.router, shops.router, reports.router, export.router, costs.router, slots.router, extension.router,
          telegram.router):
    app.include_router(r)


@app.get("/api/health")
async def health():
    return {"ok": True, "version": os.environ.get("GIT_COMMIT", "dev")}
