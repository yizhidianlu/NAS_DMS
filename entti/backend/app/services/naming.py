"""视频文件命名。

规则（2026-09-18 定稿，取代 ENT-TI v2.0 原规则）：

    {手术日期YYYYMMDD}{姓名全拼}{住院号}[_序号].{ext}

    单段：20260918zhangtianyu123456.mp4
    多段：20260918zhangtianyu123456_1.mp4 / _2.mp4

非纯数字住院号使用 {日期}{拼音}__id-{原文 UTF-8 的小写 Base32}[_序号]，
可无损反解空格与大小写，避免路径字符及大小写不敏感共享目录中的名称冲突。

插管工具、尝试次数、特殊情况、术式一律不进文件名——它们由表单和数据库承载，
这样表单改动（例如纠正尝试次数）不会触发文件重命名，文件名与病例永久一一对应。
"""

from typing import Iterable, List, Optional, Sequence
import base64
import binascii
import datetime as _dt
import re

from pypinyin import Style, lazy_pinyin

__all__ = [
    "to_pinyin",
    "pinyin_initials",
    "plain_pinyin",
    "clean_hospital_id",
    "build_filename",
    "plan_case_filenames",
    "export_filename",
    "parse_filename",
    "NamingError",
]


class NamingError(ValueError):
    """命名规则无法满足时抛出，调用方应提示人工处理而不是静默改名。"""


# --- 多音字姓氏 -------------------------------------------------------------
# pypinyin 依赖词组词典判断读音，单独的姓氏字常读错（"单"→dan、"查"→cha）。
# 这里只覆盖姓氏位置（首字/复姓），名字部分仍交给 pypinyin。
# 兜底始终是界面上的人工修正——本表只是把需要人工干预的比例压下去。
# 只收录"作姓氏时的读音与常用读音去掉声调后仍不同"的字——否则无意义
# （如 燕 yān/yàn、纪 jǐ/jì 去调后都是 yan/ji，不需要覆盖）。
_SURNAME_OVERRIDES = {
    "单": "shan",   # shàn / dān
    "解": "xie",    # xiè / jiě
    "查": "zha",    # zhā / chá
    "曾": "zeng",   # zēng / céng
    "仇": "qiu",    # qiú / chóu
    "区": "ou",     # ōu / qū
    "朴": "piao",   # piáo / pǔ
    "翟": "zhai",   # zhái / dí
    "盖": "ge",     # gě / gài
    "乐": "yue",    # yuè / lè
    "重": "chong",  # chóng / zhòng
    "覃": "qin",    # qín / tán
    "秘": "bi",     # bì / mì
    "折": "she",    # shé / zhé
    "员": "yun",    # yùn / yuán
    "缪": "miao",   # miào / móu
    "繁": "po",     # pó / fán
    "郗": "xi",     # xī / chī
}

# 复姓优先匹配（按长度降序尝试）
_COMPOUND_SURNAMES = {
    "欧阳": "ouyang", "司马": "sima", "诸葛": "zhuge", "上官": "shangguan",
    "皇甫": "huangfu", "尉迟": "yuchi", "长孙": "zhangsun", "慕容": "murong",
    "澹台": "tantai", "单于": "chanyu", "万俟": "moqi", "呼延": "huyan",
    "轩辕": "xuanyuan", "令狐": "linghu", "宇文": "yuwen", "东方": "dongfang",
    "独孤": "dugu", "南宫": "nangong", "夏侯": "xiahou", "公孙": "gongsun",
    "赫连": "helian", "闻人": "wenren", "端木": "duanmu", "第五": "diwu",
}

_HAN = re.compile(r"[一-鿿]")
_NON_ALPHA = re.compile(r"[^a-z]")
_FILENAME_RE = re.compile(r"^(?P<date>\d{8})(?P<pinyin>[a-z]+)(?P<hid>\d+)(?:_(?P<seq>\d+))?$")
_TEXT_FILENAME_RE = re.compile(r"^(?P<date>\d{8})(?P<pinyin>[a-z]+)__id-(?P<hid>[a-z2-7]+)(?:_(?P<seq>\d+))?$")


def to_pinyin(name: str) -> str:
    """中文姓名 → 小写全拼，姓在前，无分隔符。

    非汉字（已经是拼音/英文名）原样保留字母部分并转小写。
    结果始终只含 a-z；转不出任何字母时抛 NamingError，交由人工填写。
    """
    if not name or not name.strip():
        raise NamingError("姓名为空，无法生成拼音")

    name = name.strip()
    if not _HAN.search(name):
        # 已经是拉丁字母（外籍患者、或已人工填好的拼音）
        cleaned = _NON_ALPHA.sub("", name.lower())
        if not cleaned:
            raise NamingError("姓名 %r 中没有可用于拼音的字符，请人工填写" % name)
        return cleaned

    head, rest = "", name
    for compound, py in _COMPOUND_SURNAMES.items():
        if name.startswith(compound):
            head, rest = py, name[len(compound):]
            break
    else:
        first = name[0]
        if first in _SURNAME_OVERRIDES:
            head, rest = _SURNAME_OVERRIDES[first], name[1:]

    tail = "".join(lazy_pinyin(rest, style=Style.NORMAL, errors="ignore")) if rest else ""
    cleaned = _NON_ALPHA.sub("", (head + tail).lower())
    if not cleaned:
        raise NamingError("姓名 %r 无法转写为拼音，请人工填写" % name)
    return cleaned


def pinyin_initials(name: str) -> str:
    """逐字拼音首字母，给人员选择器按首字母检索和分组用：「韩园」→ hy，「仇方圆」→ qfy。

    姓用上面的多音字姓氏表（单→s、仇→q、区→o），与排班系统的分组口径一致。
    复姓按一个整体取首字母（欧阳→o）。转不出来返回空串。
    """
    name = (name or "").strip()
    if not name:
        return ""
    if not _HAN.search(name):
        cleaned = _NON_ALPHA.sub("", name.lower())
        return cleaned[:1]
    head, rest = "", name
    for compound, py in _COMPOUND_SURNAMES.items():
        if name.startswith(compound):
            head, rest = py[:1], name[len(compound):]
            break
    else:
        if name[0] in _SURNAME_OVERRIDES:
            head, rest = _SURNAME_OVERRIDES[name[0]][:1], name[1:]
    tail = "".join(p[:1] for p in lazy_pinyin(rest, style=Style.NORMAL, errors="ignore") if p)
    return _NON_ALPHA.sub("", (head + tail).lower())


_HAN_RUN = re.compile(r"[一-鿿]+")
_ASCII_CHUNK = re.compile(r"[a-z0-9]+")


def plain_pinyin(text: str) -> tuple:
    """普通文字（手术名称等）→ (全拼, 首字母)，给快速检索用：「双侧扁桃体切除术」→
    ("shuangcebiantaotiqiechushu", "scbttqcs")。

    与姓名不同，这里**不套**多音字姓氏表——「单侧」读 dān 不读 shàn。
    汉字按连续的一段整体转（pypinyin 靠词组判断多音字）；夹在中间的字母数字
    （CO2、ICL、ESS）原样小写保留，在首字母串里也整段保留；标点忽略。
    """
    full, initials = [], []
    text = text or ""
    pos = 0
    for m in _HAN_RUN.finditer(text):
        for chunk in _ASCII_CHUNK.findall(text[pos:m.start()].lower()):
            full.append(chunk)
            initials.append(chunk)
        for syl in lazy_pinyin(m.group(0), style=Style.NORMAL, errors="ignore"):
            syl = _NON_ALPHA.sub("", syl.lower())
            if syl:
                full.append(syl)
                initials.append(syl[0])
        pos = m.end()
    for chunk in _ASCII_CHUNK.findall(text[pos:].lower()):
        full.append(chunk)
        initials.append(chunk)
    return "".join(full), "".join(initials)


def _fmt_date(surgery_date) -> str:
    if isinstance(surgery_date, (_dt.date, _dt.datetime)):
        return surgery_date.strftime("%Y%m%d")
    s = str(surgery_date).strip()
    digits = re.sub(r"\D", "", s)
    if len(digits) != 8:
        raise NamingError("手术日期 %r 无法解析为 YYYYMMDD" % surgery_date)
    return digits


def clean_hospital_id(value) -> Optional[str]:
    """住院号作为文本保留原文；仅 None 和空字符串表示未提供。"""
    if value is None:
        return None
    return str(value) or None


def _check_hospital_id(hospital_id) -> str:
    hid = clean_hospital_id(hospital_id)
    if not hid or not hid.strip():
        raise NamingError(
            "该病例还没有住院号，无法生成文件名。"
            "请先在病例表单里补填住院号并保存，再入库视频。")
    return hid


def _encode_hospital_id(hid: str) -> str:
    # Lowercase Base32 is reversible and injective even on case-insensitive shares.
    # It contains no separators, trailing spaces, dots or sequence delimiters.
    return base64.b32encode(hid.encode("utf-8")).decode("ascii").rstrip("=").lower()


def _ext(ext: str) -> str:
    e = (ext or "").strip().lower().lstrip(".")
    if not e or not e.isalnum():
        raise NamingError("非法的扩展名 %r" % ext)
    return e


def build_filename(surgery_date, name_pinyin: str, hospital_id, ext: str,
                   seq: Optional[int] = None) -> str:
    """生成单个文件名。seq 为 None 时不带序号后缀。"""
    py = _NON_ALPHA.sub("", (name_pinyin or "").lower())
    if not py:
        raise NamingError("姓名拼音为空，无法生成文件名")
    hid = _check_hospital_id(hospital_id)
    token = hid if re.fullmatch(r"[0-9]+", hid) else "__id-" + _encode_hospital_id(hid)
    stem = "%s%s%s" % (_fmt_date(surgery_date), py, token)
    if seq is not None:
        if seq < 1:
            raise NamingError("序号必须从 1 开始，收到 %r" % seq)
        stem = "%s_%d" % (stem, seq)
    filename = "%s.%s" % (stem, _ext(ext))
    if len(filename.encode("utf-8")) > 255:
        raise NamingError("住院号已原样保留，但生成的文件名超过 255 字节，无法归档。请联系管理员处理，不要截断或改写原始住院号。")
    return filename


def plan_case_filenames(surgery_date, name_pinyin: str, hospital_id,
                        exts: Sequence[str], start_seq: int = 1) -> List[str]:
    """给一条病例的 N 段视频（按录制时间排好序）规划文件名。

    单段不带后缀；两段及以上全部带 `_1 _2 ...`。
    因此一条病例从 1 段变 2 段时，第一段需要**回改**为 `_1`——调用方比较
    新旧列表即可得到重命名计划。

    start_seq 用于"同一患者同一天两次插管"：第二条病例从上一组的末尾接着编号，
    序号在整组 (日期+拼音+住院号) 内连续分配，归属关系由数据库记录。
    """
    exts = list(exts)
    if not exts:
        return []
    if len(exts) == 1 and start_seq == 1:
        return [build_filename(surgery_date, name_pinyin, hospital_id, exts[0])]
    return [
        build_filename(surgery_date, name_pinyin, hospital_id, e, seq=start_seq + i)
        for i, e in enumerate(exts)
    ]


def export_filename(subject_code: str, ext: str, seq: Optional[int] = None) -> str:
    """脱敏导出名：ENTTI-2026-0001[_1].mp4

    不含手术日期——日期加机构足以反推身份，导出件一律不带。
    """
    code = (subject_code or "").strip()
    if not re.match(r"^ENTTI-\d{4}-\d{4}$", code):
        raise NamingError("脱敏编码 %r 不符合 ENTTI-YYYY-NNNN 格式" % subject_code)
    stem = code if seq is None else "%s_%d" % (code, seq)
    return "%s.%s" % (stem, _ext(ext))


def parse_filename(filename: str) -> dict:
    """反解归档文件名，用于校验与巡检（对不上说明有人手工改过名）。"""
    stem = filename.rsplit(".", 1)[0]
    m = _FILENAME_RE.fullmatch(stem)
    encoded = False
    if m is None:
        m = _TEXT_FILENAME_RE.fullmatch(stem)
        encoded = True
    if not m:
        raise NamingError("文件名 %r 不符合归档命名规则" % filename)
    hid = m.group("hid")
    if encoded:
        try:
            hid = base64.b32decode(hid.upper() + "=" * (-len(hid) % 8)).decode("utf-8")
            if _encode_hospital_id(hid) != m.group("hid") or re.fullmatch(r"[0-9]+", hid):
                raise ValueError("noncanonical identifier")
            _check_hospital_id(hid)
        except (ValueError, UnicodeError, binascii.Error) as exc:
            raise NamingError("文件名 %r 中的住院号编码无效" % filename) from exc
    d = m.group("date")
    try:
        surgery_date = _dt.datetime.strptime(d, "%Y%m%d").date()
    except ValueError:
        raise NamingError("文件名 %r 中的日期 %s 不是合法日期" % (filename, d))
    return {
        "surgery_date": surgery_date,
        "name_pinyin": m.group("pinyin"),
        "hospital_id": hid,
        "seq": int(m.group("seq")) if m.group("seq") else None,
    }
