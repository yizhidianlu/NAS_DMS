"""读排班系统导出的「术前录入表」，生成术前登记的录入草稿。

排班系统里有调房后的术间、每间的二线和一线，也有术前原始表，由它导出这份表最准；
ENT-TI 只负责读，不再自己去对调房、拆「二线/一线」。

只用已有的 openpyxl，文件只在内存里解析，不落盘。表头按列名认、不按列序：
  必需列：手术间、姓名、手术名称
  可选列：手术日期、住院号、二线、一线、院区、备注
列名留了几个别名（术间、患者姓名、病案号……），排班系统那边改了叫法也能接得住。

认不出的表要把原因说清楚：HIS 原始术前表、人员排班表、手术排班表各给一句具体的指引。
"""

from __future__ import annotations

import datetime as dt
import io
import re
from typing import Any, Dict, List, Optional, Tuple

from . import naming, roster
from .preop_basics import parse_basics

MAX_HEADER_SCAN = 10            # 表头在前 10 行里找
MAX_ROWS = 2000                 # 一天的手术不会超过这个数；防止误传一张巨表

# 规范列名 → 可接受的写法（去掉空白后比）
ALIASES: Dict[str, Tuple[str, ...]] = {
    "room": ("手术间", "术间", "术间号", "手术间号"),
    "name": ("姓名", "患者姓名", "病人姓名"),
    "surgery_name": ("手术名称", "手术"),
    "date": ("手术日期", "日期"),
    "hospital_id": ("住院号", "病案号"),
    "second_line": ("二线", "二线医生", "二线麻醉医生"),
    "first_line": ("一线", "一线医生", "一线麻醉医生"),
    "site": ("院区", "手术院区"),
    "note": ("备注",),
    "age": ("年龄", "年龄(岁)", "年龄（岁）"),
    "sex": ("性别",),
    "height_cm": ("身高", "身高(cm)", "身高（cm）", "身高(厘米)", "身高（厘米）"),
    "weight_kg": ("体重", "体重(kg)", "体重（kg）", "体重(千克)", "体重（千克）"),
    "diagnosis": ("诊断", "疾病诊断", "术前诊断"),
}
REQUIRED = ("room", "name", "surgery_name")
LABELS = {"room": "手术间", "name": "姓名", "surgery_name": "手术名称"}

_EMPTY_MARKS = {"", "-", "--", "—", "——", "/", "无"}
_BRACKET = re.compile(r"[（(][^）)]*[）)]")
_OLE_MAGIC = b"\xd0\xcf\x11\xe0"
_EXCEL_EPOCH = dt.datetime(1899, 12, 30)


class PreopImportError(ValueError):
    """文件本身没法用，message 直接给录入员看。"""


def _text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _squash(v: Any) -> str:
    return re.sub(r"\s+", "", _text(v))


# --- 打开文件 -----------------------------------------------------------------

def open_workbook(data: bytes):
    if not data:
        raise PreopImportError("文件是空的")
    if data[:4] == _OLE_MAGIC:
        raise PreopImportError(
            "这是旧格式的 .xls 文件，读不了。请在排班系统里重新导出术前录入表（xlsx），"
            "或用 Excel 打开后另存为「Excel 工作簿 (.xlsx)」再加载。")
    if data[:2] != b"PK":
        raise PreopImportError("这不是 Excel 文件（需要 .xlsx）。请使用排班系统导出的术前录入表")
    try:
        from openpyxl import load_workbook
        return load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:                                  # 损坏的 zip、缺部件等
        raise PreopImportError("Excel 文件打不开（%s）" % type(exc).__name__)


# --- 表头 ---------------------------------------------------------------------

def _match_headers(cells: List[Any]) -> Dict[str, int]:
    found: Dict[str, int] = {}
    for idx, cell in enumerate(cells):
        key = _squash(cell)
        if not key:
            continue
        for canon, names in ALIASES.items():
            if key in names and canon not in found:
                found[canon] = idx
    return found


def _classify_foreign(headers: List[str]) -> Optional[str]:
    """表头认不出时，看看是不是别的导出文件，给一句具体的指引。"""
    hs = set(headers)
    if {"手术医师", "麻醉", "学科组"} <= hs or {"手术医师", "手术名称", "房间"} <= hs:
        return ("这是 HIS 的原始术前表，没有二线、一线，术间也不是调房后的。"
                "请在排班系统「导出预览」里点下载，选「术前录入表」。")
    if "外科医生*台数" in hs or "麻醉医护" in hs:
        return "这是人员排班表。请在排班系统「导出预览」里点下载，选「术前录入表」。"
    if "全麻安排" in hs or "术间号" in hs:
        return "这是手术排班表。请在排班系统「导出预览」里点下载，选「术前录入表」。"
    return None


def find_header(ws) -> Tuple[Optional[int], Dict[str, int], List[str]]:
    """返回（表头行号，列映射，表头文字）；找不到时行号为 None，文字取第一行有内容的。"""
    first_seen: List[str] = []
    for r, row in enumerate(ws.iter_rows(min_row=1, max_row=MAX_HEADER_SCAN, values_only=True), 1):
        cells = list(row)
        found = _match_headers(cells)
        if all(k in found for k in REQUIRED):
            return r, found, []
        texts = [_squash(c) for c in cells if _squash(c)]
        if texts and not first_seen:
            first_seen = texts
        if len(texts) >= 3 and len(texts) > len(first_seen):
            first_seen = texts
    return None, {}, first_seen


# --- 单元格 -------------------------------------------------------------------

def date_of(v: Any) -> Optional[dt.date]:
    """datetime/date、Excel 序列号（20000–80000）、YYYY-MM-DD / YYYY/M/D / YYYY年M月D日 / YYYYMMDD 文本。"""
    if v is None or v == "":
        return None
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if 20000 <= v <= 80000:
            return (_EXCEL_EPOCH + dt.timedelta(days=float(v))).date()
        if isinstance(v, int) or float(v).is_integer():
            v = str(int(v))
        else:
            return None
    s = str(v).strip()
    m = re.search(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})", s)
    if not m:
        m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", s)
    if not m:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def date_from_filename(filename: str) -> Optional[dt.date]:
    m = re.search(r"(20\d{2})(\d{2})(\d{2})", filename or "")
    if not m:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _person(cell: Any, label: str, notes: List[str], names: set) -> str:
    """二线/一线的一格：去掉「(带教)」之类的括号、「--」留白；一格多人取第一个并提示。"""
    s = _BRACKET.sub("", _text(cell)).strip()
    if s in _EMPTY_MARKS:
        return ""
    parts = [p for p in re.split(r"[、,，/／\s]+", s) if p and p not in _EMPTY_MARKS]
    if not parts:
        return ""
    if len(parts) > 1:
        notes.append("%s格里有多个人（%s），先填了第一个，请核对" % (label, "、".join(parts)))
    who = parts[0]
    if names and who not in names:
        notes.append("%s「%s」不在人员名单里" % (label, who))
    return who


def _hospital_id(cell: Any, notes: List[str]) -> str:
    # Unlike other cells, text identifiers must keep every space and character.
    value = cell if isinstance(cell, str) else _text(cell)
    return naming.clean_hospital_id(value) or ""


# --- 解析 ---------------------------------------------------------------------

def parse_workbook(data: bytes, filename: str = "") -> Dict[str, Any]:
    """返回 {rows, dates_found, warnings, file_rows}。

    rows 里每行：date(ISO 或 None)、site、room、name、hospital_id、surgery_name、
    second_line、first_line、notes（给录入员看的提示列表）。
    不按日期筛，筛日期由调用方做（要先告诉用户文件里有哪几天）。
    """
    wb = open_workbook(data)
    try:
        sheet, hdr_row, cols = None, None, {}
        seen: List[str] = []
        for ws in wb.worksheets:
            r, found, texts = find_header(ws)
            if r is not None:
                sheet, hdr_row, cols = ws, r, found
                break
            if texts and not seen:
                seen = texts
        if sheet is None:
            foreign = _classify_foreign(seen)
            if foreign:
                raise PreopImportError(foreign)
            have = _match_headers(seen)
            missing = [LABELS[k] for k in REQUIRED if k not in have]
            msg = "没有找到术前录入表的表头，缺少：%s。" % "、".join(missing)
            if seen:
                msg += "这张表的表头是：%s" % "｜".join(seen[:12])
            raise PreopImportError(msg)
        return _read_rows(sheet, hdr_row, cols, filename)
    finally:
        wb.close()


def _read_rows(ws, hdr_row: int, cols: Dict[str, int], filename: str) -> Dict[str, Any]:
    names = {p["name"] for p in roster.load()["people"]}
    file_date = date_from_filename(filename)
    warnings: List[str] = []
    rows: List[Dict[str, Any]] = []
    seen_keys: Dict[Tuple, Dict[str, Any]] = {}
    conflicting_basics = {}
    dates: List[str] = []
    file_rows = 0

    def cell(row: Tuple, key: str) -> Any:
        i = cols.get(key)
        return row[i] if i is not None and i < len(row) else None

    for n, row in enumerate(ws.iter_rows(min_row=hdr_row + 1, values_only=True), hdr_row + 1):
        if n - hdr_row > MAX_ROWS:
            raise PreopImportError("表格超过 %d 行，不像是一天的术前录入表，请确认文件" % MAX_ROWS)
        row = tuple(row)
        if not any(_text(c) for c in row):
            continue
        file_rows += 1
        notes: List[str] = []
        name = _text(cell(row, "name"))
        room_raw = _text(cell(row, "room"))
        surgery = _text(cell(row, "surgery_name"))
        if not name:
            warnings.append("第 %d 行没有姓名（手术间 %s），已跳过" % (n, room_raw or "未填"))
            continue
        d = date_of(cell(row, "date")) if "date" in cols else None
        if d is None:
            d = file_date
        if d is not None and d.isoformat() not in dates:
            dates.append(d.isoformat())
        item = {
            "date": d.isoformat() if d else None,
            "site": _text(cell(row, "site")),
            "room": roster.normalize_room(room_raw) or "",
            "name": name,
            "hospital_id": _hospital_id(cell(row, "hospital_id"), notes),
            "surgery_name": surgery,
            "second_line": _person(cell(row, "second_line"), "二线", notes, names),
            "first_line": _person(cell(row, "first_line"), "一线", notes, names),
            "notes": notes,
        }
        extra = _text(cell(row, "note"))
        item['prefill'] = parse_basics({k:cell(row,k) for k in
            ('age','sex','height_cm','weight_kg','diagnosis')}, notes)
        if extra:
            notes.append("排班系统备注：" + extra)
        # 同一天、同一术间的同一位患者只留一行（联合手术等导出时可能出两行）
        key = (item["date"], item["room"], name, item["hospital_id"])
        if key in seen_keys:
            prev = seen_keys[key]
            if surgery and surgery not in (prev["surgery_name"] or ""):
                prev["surgery_name"] = "；".join(x for x in (prev["surgery_name"], surgery) if x)
            for k in ("second_line", "first_line"):
                prev[k] = prev[k] or item[k]
            for k, v in item['prefill'].items():
                if k in conflicting_basics.get(key, set()):
                    continue
                if k not in prev['prefill']:
                    prev['prefill'][k] = v
                elif prev['prefill'][k] != v:
                    prev['prefill'].pop(k)
                    conflicting_basics.setdefault(key, set()).add(k)
                    prev['notes'].append('重复行基础资料不一致，已留空，请在表单中核对：' + k)
            prev['notes'].extend(n for n in notes if n not in prev['notes'])
            continue
        seen_keys[key] = item
        rows.append(item)
    return {"rows": rows, "dates_found": sorted(dates), "warnings": warnings,
            "file_rows": file_rows}
