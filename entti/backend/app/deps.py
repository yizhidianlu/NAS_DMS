"""公共依赖：操作人识别、危险操作口令、审计写入。

一期不做登录。操作人由前端在页面顶部选定后随每个请求带上 X-Operator 头，
连同客户端 IP 一起写进审计日志——登录二期再开，届时把这里的姓名映射成账号即可。
"""

from __future__ import annotations

from typing import Any, Dict, Optional
from urllib.parse import unquote

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from .config import settings
from .db import get_session
from .models import AuditLog


def get_operator(x_operator: Optional[str] = Header(default=None)) -> str:
    """当前操作人。缺失时不拒绝请求，记为「未署名」——挡住临床录入的代价
    比一条署名不全的日志大得多。

    姓名是中文，而 HTTP 头只能承载 ASCII（Starlette 按 latin-1 解码）。
    约定前端用 encodeURIComponent 百分号编码后再放进头里；
    同时兼容少数直接塞原始 UTF-8 字节的客户端（此时 Starlette 会给出
    latin-1 误解码的乱码，按原字节重新解一次 UTF-8 即可还原）。
    """
    raw = (x_operator or "").strip()
    if not raw:
        return "未署名"

    name = raw
    if any(ord(ch) > 127 for ch in name):          # 原始 UTF-8 字节被 latin-1 解错
        try:
            name = name.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    if "%" in name:                                # 百分号编码（前端的标准做法）
        try:
            name = unquote(name)
        except Exception:                          # noqa: BLE001 - 解不出就用原值
            pass
    return name.strip() or "未署名"


def require_admin_token(x_admin_token: Optional[str] = Header(default=None)) -> None:
    """删除、批量导出、改字典与命名模板等危险操作的口令闸门。"""
    if not settings.admin_token:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "系统尚未设置科室管理口令，危险操作已禁用。请在系统管理中设置。")
    if (x_admin_token or "") != settings.admin_token:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "管理口令不正确")


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "-"


def audit(session: Session, request: Request, operator: str, action: str,
          target_type: Optional[str] = None, target_id: Optional[Any] = None,
          detail: Optional[Dict[str, Any]] = None) -> None:
    session.add(AuditLog(
        operator=operator,
        client_ip=client_ip(request),
        action=action,
        target_type=target_type,
        target_id=None if target_id is None else str(target_id),
        detail=detail,
    ))


__all__ = ["get_operator", "require_admin_token", "audit", "client_ip",
           "get_session", "Depends", "Session"]
