import datetime as dt

import pytest

from app.services.naming import (
    NamingError,
    build_filename,
    clean_hospital_id,
    export_filename,
    parse_filename,
    plan_case_filenames,
    to_pinyin,
)


# --- 用户给定的基准例子 ------------------------------------------------------

def test_reference_example_from_spec():
    """需求方给的例子：20260918tianyu123456"""
    assert build_filename("20260918", to_pinyin("田宇"), "123456", "mp4") == \
        "20260918tianyu123456.mp4"


def test_three_character_name():
    assert build_filename(dt.date(2026, 9, 18), to_pinyin("张天宇"), "123456", "mp4") == \
        "20260918zhangtianyu123456.mp4"


# --- 拼音转写 ---------------------------------------------------------------

@pytest.mark.parametrize("name,expected", [
    ("张天宇", "zhangtianyu"),
    ("王芳", "wangfang"),
    ("李四", "lisi"),
])
def test_to_pinyin_common(name, expected):
    assert to_pinyin(name) == expected


@pytest.mark.parametrize("name,expected", [
    ("单田芳", "shantianfang"),   # 单 shàn，非 dān
    ("解晓东", "xiexiaodong"),    # 解 xiè，非 jiě
    ("查良镛", "zhaliangyong"),   # 查 zhā，非 chá
    ("区楚良", "ouchuliang"),     # 区 ōu，非 qū
    ("仇英", "qiuying"),          # 仇 qiú，非 chóu
])
def test_to_pinyin_polyphonic_surname(name, expected):
    assert to_pinyin(name) == expected


@pytest.mark.parametrize("name,expected", [
    ("欧阳修", "ouyangxiu"),
    ("司马光", "simaguang"),
    ("诸葛亮", "zhugeliang"),
])
def test_to_pinyin_compound_surname(name, expected):
    assert to_pinyin(name) == expected


def test_to_pinyin_latin_name_passthrough():
    assert to_pinyin("John Smith") == "johnsmith"
    assert to_pinyin("zhangtianyu") == "zhangtianyu"


def test_to_pinyin_rejects_empty():
    with pytest.raises(NamingError):
        to_pinyin("   ")
    with pytest.raises(NamingError):
        to_pinyin("123")


# --- 多段视频 ---------------------------------------------------------------

def test_single_segment_has_no_suffix():
    assert plan_case_filenames("20260918", "zhangtianyu", "123456", ["mp4"]) == \
        ["20260918zhangtianyu123456.mp4"]


def test_multi_segment_numbers_all_including_the_first():
    """关键行为：从 1 段变 2 段时，第一段要回改为 _1，不能留着不带后缀。"""
    assert plan_case_filenames("20260918", "zhangtianyu", "123456", ["mp4", "mp4"]) == [
        "20260918zhangtianyu123456_1.mp4",
        "20260918zhangtianyu123456_2.mp4",
    ]


def test_rename_plan_is_derivable_by_comparing_old_and_new():
    old = plan_case_filenames("20260918", "zhangtianyu", "123456", ["mp4"])
    new = plan_case_filenames("20260918", "zhangtianyu", "123456", ["mp4", "mp4"])
    assert old[0] != new[0], "第一段必须被重命名"
    assert old[0] == "20260918zhangtianyu123456.mp4"
    assert new[0] == "20260918zhangtianyu123456_1.mp4"


def test_same_patient_same_day_second_case_continues_numbering():
    """同一患者同一天二次插管：序号在整组内连续，不与第一条病例冲突。"""
    first = plan_case_filenames("20260918", "zhangtianyu", "123456", ["mp4", "mp4"])
    second = plan_case_filenames("20260918", "zhangtianyu", "123456", ["mp4"],
                                 start_seq=len(first) + 1)
    assert second == ["20260918zhangtianyu123456_3.mp4"]
    assert not set(first) & set(second)


# --- 住院号 / 日期 / 扩展名校验 ---------------------------------------------

def test_text_hospital_id_has_unambiguous_reversible_filename():
    filename = build_filename("20260918", "zhangtianyu", "A123456", "mp4")
    assert '__id-' in filename
    assert parse_filename(filename)['hospital_id'] == 'A123456'


@pytest.mark.parametrize("missing", [None, "", "   "])
def test_missing_hospital_id_says_what_to_do(missing):
    """日间病人登记时可以没有住院号，但到了生成文件名这一步必须明确告诉人去补。"""
    with pytest.raises(NamingError) as e:
        build_filename("20260918", "zhangtianyu", missing, "mp4")
    assert "还没有住院号" in str(e.value) and "补填" in str(e.value)


@pytest.mark.parametrize("raw, expected", [
    (None, None), ("", None), ("  ", "  "),
    ("123456", "123456"), (" 123456 ", " 123456 "), (123456, "123456"),
])
def test_clean_hospital_id_treats_blank_as_missing(raw, expected):
    assert clean_hospital_id(raw) == expected


@pytest.mark.parametrize("raw", ["A123", "12 34", "12-34", "１２３"])
def test_clean_hospital_id_preserves_text(raw):
    assert clean_hospital_id(raw) == raw


def test_bad_date_rejected():
    with pytest.raises(NamingError):
        build_filename("2026-9-18x", "zhangtianyu", "123456", "mp4")


def test_extension_normalised():
    assert build_filename("20260918", "zhangtianyu", "123456", ".MP4") == \
        "20260918zhangtianyu123456.mp4"


# --- 脱敏导出名 -------------------------------------------------------------

def test_export_filename_drops_all_identifiers():
    out = export_filename("ENTTI-2026-0001", "mp4")
    assert out == "ENTTI-2026-0001.mp4"
    for leak in ("2026091", "zhangtianyu", "123456"):
        assert leak not in out


def test_export_filename_with_sequence():
    assert export_filename("ENTTI-2026-0001", "mp4", seq=2) == "ENTTI-2026-0001_2.mp4"


def test_export_filename_rejects_bad_code():
    with pytest.raises(NamingError):
        export_filename("zhangtianyu", "mp4")


# --- 反解 -------------------------------------------------------------------

def test_parse_roundtrip():
    name = build_filename("20260918", "zhangtianyu", "123456", "mp4", seq=2)
    parsed = parse_filename(name)
    assert parsed == {
        "surgery_date": dt.date(2026, 9, 18),
        "name_pinyin": "zhangtianyu",
        "hospital_id": "123456",
        "seq": 2,
    }


def test_parse_single_segment():
    assert parse_filename("20260918tianyu123456.mp4")["seq"] is None


def test_parse_rejects_hand_edited_name():
    with pytest.raises(NamingError):
        parse_filename("张三-30180001-20240101.mp4")


# --- 手术名称的检索拼音 -------------------------------------------------------

from app.services.naming import plain_pinyin


@pytest.mark.parametrize("text, full, initials", [
    ("双侧扁桃体切除术", "shuangcebiantaotiqiechushu", "scbttqcs"),
    ("单侧声带息肉摘除", "danceshengdaixirouzhaichu", "dcsdxrzc"),   # 单 读 dān，不套姓氏表
    ("CO2激光声带切除", "co2jiguangshengdaiqiechu", "co2jgsdqc"),
    ("鼻内镜下鼻窦开放术（ESS）", "bineijingxiabidoukaifangshuess", "bnjxbdkfsess"),
    ("", "", ""),
])
def test_plain_pinyin_for_surgery_names(text, full, initials):
    assert plain_pinyin(text) == (full, initials)
