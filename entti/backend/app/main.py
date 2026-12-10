"""ENT-TI 数据管理平台 · 后端入口。"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import __version__
from .api import api_router
from .config import settings
from .db import init_db

log = logging.getLogger("entti")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    log.info("ENT-TI started | data=%s inbox=%s videos=%s",
             settings.data_dir, settings.inbox_dir, settings.videos_dir)
    yield


app = FastAPI(
    title="ENT-TI 气管插管数据管理平台",
    description="五官科医院麻醉科 · 内网部署 · 一期不做登录",
    version=__version__,
    lifespan=lifespan,
)

app.include_router(api_router, prefix="/api")


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    # 不把栈回显给录入员，但完整记进服务端日志
    log.exception("unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500,
                        content={"detail": "服务器内部错误，请联系管理员并说明操作步骤"})
