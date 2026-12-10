"""排班系统的术间目录与人员名单（静态快照）。

ENT-TI 部署在不通外网的 NAS 上，不能在线调排班系统，只能把名单做成随包发布的 JSON
（app/data/roster.json，来源见文件里的 source 字段）。名单有变动时两种更新办法：
  · 发新版本；
  · 把新的 roster.json 放进 NAS 的 data 目录——它优先于随包的那份，改完刷新页面即生效。

人员只保留选择器用得到的字段：姓名、类别（决定颜色）、一线/二线能力、常驻院区。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..config import settings
from . import naming

BUILTIN = Path(__file__).resolve().parent.parent / "data" / "roster.json"

_cache: Dict[Tuple[str, float], Dict[str, Any]] = {}


def roster_path() -> Path:
    override = settings.data_dir / "roster.json"
    return override if override.is_file() else BUILTIN


def load() -> Dict[str, Any]:
    p = roster_path()
    key = (str(p), p.stat().st_mtime)
    if key not in _cache:
        _cache.clear()
        with p.open(encoding="utf-8") as fh:
            _cache[key] = _build(json.load(fh), p)
    return _cache[key]


def _build(raw: Dict[str, Any], path: Path) -> Dict[str, Any]:
    people: List[Dict[str, Any]] = []
    for item in raw.get("people", []):
        if isinstance(item, str):
            item = {"name": item, "first_line": True, "second_line": True}
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        try:
            pinyin = item.get("pinyin") or naming.to_pinyin(name)
        except naming.NamingError:
            pinyin = ""
        initials = item.get("initials") or naming.pinyin_initials(name)
        letter = (initials[:1] or "#").upper()
        people.append({
            "name": name, "tier": item.get("tier") or "doctor",
            "first_line": bool(item.get("first_line")),
            "second_line": bool(item.get("second_line")),
            "site": item.get("site"), "pinyin": pinyin, "initials": initials,
            "letter": letter if "A" <= letter <= "Z" else "#",
        })
    # 字母 A–Z、「#」最后；组内按拼音（排班系统按出现先后排组是个小毛病，这里不照搬）
    people.sort(key=lambda p: (p["letter"] == "#", p["letter"], p["pinyin"], p["name"]))
    counts: Dict[str, int] = {}
    for p in people:
        counts[p["name"]] = counts.get(p["name"], 0) + 1
    for p in people:
        p["duplicate"] = counts[p["name"]] > 1        # 重名的在选择器里带上院区以示区分

    return {
        "version": raw.get("version"),
        "source": raw.get("source"),
        "from_data_dir": path != BUILTIN,
        "tiers": raw.get("tiers") or {},
        "sites": raw.get("sites") or [],
        "people": people,
    }


def room_codes() -> List[str]:
    return [r for s in load()["sites"] for a in s["areas"] for r in a["rooms"]]


_ROOM_RE = re.compile(r"^([A-Z]+)0*(\d+)$")


def normalize_room(text: Optional[str]) -> Optional[str]:
    """手工录入、Excel 粘贴来的术间写法归一：去空白、转大写，「J1」「j01」→「J01」。
    只有归一后能在目录里找到时才改写（PDE3 这类本来就不补零的保持原样）；
    目录里没有的新术间照原样（大写）保留，不拦。"""
    if text is None:
        return None
    t = re.sub(r"\s+", "", str(text)).upper()
    if not t:
        return None
    codes = room_codes()
    if t in codes:
        return t
    m = _ROOM_RE.match(t)
    if m:
        for cand in ("%s%02d" % (m.group(1), int(m.group(2))), "%s%d" % (m.group(1), int(m.group(2)))):
            if cand in codes:
                return cand
    return t


# --- 手术名称 -----------------------------------------------------------------
#
# 排班系统里出现过的手术名称（随包快照 app/data/surgeries.json，由 PB01 从术后麻醉库的
# 插管病例和术前原始表导出，口径见文件里的 source；NAS 上放 data/surgeries.json 可覆盖），
# 加上 ENT-TI 自己登记过的名称——新敲的名称下次就能检索到。
# 快照有近两万条，不整份发给浏览器，每次按输入检索、只回前几十条。

SURGERY_BUILTIN = Path(__file__).resolve().parent.parent / "data" / "surgeries.json"
_surgery_cache: Dict[Tuple[str, float], Dict[str, Any]] = {}
_pinyin_cache: Dict[str, Tuple[str, str]] = {}


def _norm(name: Optional[str]) -> str:
    return re.sub(r"\s+", " ", str(name or "")).strip()


def _py(name: str) -> Tuple[str, str]:
    if name not in _pinyin_cache:
        if len(_pinyin_cache) > 5000:
            _pinyin_cache.clear()
        _pinyin_cache[name] = naming.plain_pinyin(name)
    return _pinyin_cache[name]


def surgery_snapshot() -> Dict[str, Any]:
    override = settings.data_dir / "surgeries.json"
    p = override if override.is_file() else SURGERY_BUILTIN
    key = (str(p), p.stat().st_mtime)
    if key not in _surgery_cache:
        _surgery_cache.clear()
        with p.open(encoding="utf-8") as fh:
            raw = json.load(fh)
        items: Dict[str, Dict[str, Any]] = {}
        for it in raw.get("surgeries", []):
            if isinstance(it, str):
                it = {"name": it}
            name = _norm(it.get("name"))
            if not name:
                continue
            cur = items.get(name)
            if cur is None:
                full, initials = ((it["pinyin"], it["initials"]) if it.get("pinyin") is not None
                                  else naming.plain_pinyin(name))
                cur = items[name] = {"name": name, "post_op": 0, "pre_op": 0,
                                     "pinyin": full, "initials": initials}
            cur["post_op"] += int(it.get("post_op") or 0)
            cur["pre_op"] += int(it.get("pre_op") or it.get("count") or 0)
        _surgery_cache[key] = {"version": raw.get("version"), "source": raw.get("source"),
                               "from_data_dir": p != SURGERY_BUILTIN,
                               "items": list(items.values())}
    return _surgery_cache[key]


def search_surgeries(query: str, used: Dict[str, int], limit: int = 50) -> Dict[str, Any]:
    """手术名称检索。空格分开的每个词都要命中名称、全拼或首字母（子串即可）。

    排序：ENT-TI 自己登记过的排前面（按用过的次数），其余按历史插管病例数 + 术前出现次数
    从多到少。不按「以输入开头」优先——术式名大多以「双侧/左侧/右侧」起头，那样反而把常用的
    排到后面。used = {名称: ENT-TI 里用过的次数}。
    """
    snap = surgery_snapshot()
    words = [w for w in _norm(query).lower().split(" ") if w]

    def hit(name: str, full: str, initials: str) -> bool:
        low = name.lower()
        return all(w in low or w in full or w in initials for w in words)

    found: Dict[str, Dict[str, Any]] = {}
    for it in snap["items"]:
        if not words or hit(it["name"], it["pinyin"], it["initials"]):
            found[it["name"]] = dict(it, ours=0)
    for name, n in used.items():
        name = _norm(name)
        if not name:
            continue
        if name in found:
            found[name]["ours"] += n
            continue
        full, initials = _py(name)
        if not words or hit(name, full, initials):
            found[name] = {"name": name, "post_op": 0, "pre_op": 0, "ours": n,
                           "pinyin": full, "initials": initials}

    ranked = sorted(found.values(), key=lambda it: (
        -it["ours"], -(it["post_op"] + it["pre_op"]), it["name"]))
    return {"version": snap["version"], "total": len(ranked),
            "items": [{k: it[k] for k in ("name", "post_op", "pre_op", "ours")}
                      for it in ranked[:limit]]}
