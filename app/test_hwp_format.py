"""한글 서식(hwp_format) 시험: 값 정리, 원본 값 덮기, 왼쪽 단만 쓰기·문제마다 쪽 나누기가 hwpx 에 들어가는지"""
import os
import re
import tempfile
import zipfile

import hwp_format as F
from hwpx_writer import write_hwpx

AUTO = {"page_w_pt": 595.0, "page_h_pt": 842.0, "margins_pt": (40, 40, 50, 50), "cols": 2, "col_gap_pt": 20,
        "body_pt": 10.5}


def test_default_values():
    """빈 칸 없이 기본값: 용지·단은 원본, 여백 15mm, 단 간격 8mm, 글자 10pt, 문제 간격 3줄"""
    r = F.resolve(None, AUTO)
    assert all(abs(v - 15 * F.MM) < 0.01 for v in r["margins_pt"]) and r["cols"] == 2 and r["keep_col_breaks"]
    assert r["body_pt"] == 10 and abs(r["col_gap_pt"] - 8 * F.MM) < 0.01 and not r["left_only"]
    assert abs(r["problem_gap_pt"] - 3 * F.LINE * 10) < 0.01
    assert F.is_default({}) and "문제 간격 3줄" in F.summary(None)


def test_normalize_bad_values():
    f = F.normalize({"paper": "Letter", "cols": "3", "break_each": "x", "body_pt": "abc", "margins_mm": {"top": 500},
                     "problem_gap_lines": ""})
    assert f["paper"] == "orig" and f["cols"] == "orig" and f["break_each"] == "none" and f["body_pt"] == 10
    assert f["margins_mm"]["top"] == 80 and f["margins_mm"]["left"] == 15 and f["problem_gap_lines"] == 3


def test_overrides():
    r = F.resolve({"paper": "B4", "cols": 2, "left_only": True, "margins_mm": {"top": 20}, "body_pt": 11,
                   "break_each": "page", "problem_gap_lines": 5}, AUTO)
    assert abs(r["page_w_pt"] - 257 * F.MM) < 0.01 and r["left_only"] and r["body_pt"] == 11
    assert abs(r["margins_pt"][2] - 20 * F.MM) < 0.01 and abs(r["margins_pt"][0] - 15 * F.MM) < 0.01
    assert not r["keep_col_breaks"] and r["break_each"] == "page" and abs(r["problem_gap_pt"] - 5 * F.LINE * 11) < 0.01
    sh = F.preview_shapes(r)
    assert len(sh["text"]) == 1 and len(sh["empty"]) == 1 and len(sh["lines"]) == 1
    assert "왼쪽 단만" in F.summary({"left_only": True, "cols": 2})


def test_problem_kept_together():
    """문제 문단은 '다음 문단과 함께'·'문단 보호' → 쪽 끝에서 잘리면 통째로 다음 쪽"""
    items = [{"paras": [[("text", "1. 문제")], [("text", "둘째 줄")]], "keep": True}]
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "t.hwpx")
        write_hwpx(out, items, page_w_pt=595, page_h_pt=842)
        with zipfile.ZipFile(out) as z:
            head = z.read("Contents/header.xml").decode("utf-8")
            sec = z.read("Contents/section0.xml").decode("utf-8")
    ids = re.findall(r'<hp:p [^>]*paraPrIDRef="(\d+)"', sec)
    flag = {i: re.search(r'<hh:paraPr id="%s".*?keepWithNext="(\d)" keepLines="(\d)"' % i, head, re.S).groups() for i in ids}
    assert flag[ids[0]] == ("1", "1") and flag[ids[-1]] == ("0", "1")


def test_left_only_one_column_with_line_and_page_breaks():
    items = [{"paras": [[("text", "1. 문제")]]}, {"paras": [[("text", "2. 문제")]], "page_break": True}]
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "t.hwpx")
        write_hwpx(out, items, page_w_pt=595, page_h_pt=842, margins_pt=(40, 40, 50, 50), cols=2, col_gap_pt=20,
                   left_only=True)
        with zipfile.ZipFile(out) as z:
            sec = z.read("Contents/section0.xml").decode("utf-8")
            names = z.namelist()
    m = re.search(r'<hp:margin[^>]*right="(\d+)"', sec)
    assert m and int(m.group(1)) > 25000  # 오른쪽 단 자리가 여백
    assert 'colCount="2"' not in sec
    assert 'pageBreak="1"' in sec
    assert any("master" in n.lower() for n in names)  # 가운데 선 (바탕쪽)


def test_eq_size_default_11pt():
    """수식 크기는 본문(10pt)과 따로, 초기값 11pt"""
    assert F.DEFAULT["body_pt"] == 10.0 and F.DEFAULT["eq_pt"] == 11.0
    assert F.normalize({"eq_pt": ""})["eq_pt"] == 11.0
    items = [{"paras": [[("text", "식 "), ("eq", "x ^{2}")]]}]
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "t.hwpx")
        write_hwpx(out, items, page_w_pt=595, page_h_pt=842, body_pt=10, eq_pt=11)
        with zipfile.ZipFile(out) as z:
            sec = z.read("Contents/section0.xml").decode("utf-8")
    assert re.search(r'<hp:equation[^>]*baseUnit="1100"', sec), re.findall(r'<hp:equation[^>]*>', sec)
