"""한글 서식(hwp_format) 시험: 값 정리, 원본 값 덮기, 왼쪽 단만 쓰기·문제마다 쪽 나누기가 hwpx 에 들어가는지"""
import os
import re
import tempfile
import zipfile

import hwp_format as F
from hwpx_writer import write_hwpx

AUTO = {"page_w_pt": 595.0, "page_h_pt": 842.0, "margins_pt": (40, 40, 50, 50), "cols": 2, "col_gap_pt": 20,
        "body_pt": 10.5}


def test_default_keeps_original():
    r = F.resolve(None, AUTO)
    assert r["margins_pt"] == (40, 40, 50, 50) and r["cols"] == 2 and r["keep_col_breaks"] and not r["left_only"]
    assert F.is_default({}) and F.summary(None) == "원본과 같게"


def test_normalize_bad_values():
    f = F.normalize({"paper": "Letter", "cols": "3", "break_each": "x", "body_pt": "abc", "margins_mm": {"top": 500}})
    assert f["paper"] == "orig" and f["cols"] == "orig" and f["break_each"] == "none" and f["body_pt"] is None
    assert f["margins_mm"]["top"] == 80 and f["margins_mm"]["left"] is None


def test_overrides():
    r = F.resolve({"paper": "B4", "cols": 2, "left_only": True, "margins_mm": {"top": 20}, "body_pt": 11,
                   "break_each": "page"}, AUTO)
    assert abs(r["page_w_pt"] - 257 * F.MM) < 0.01 and r["left_only"] and r["body_pt"] == 11
    assert abs(r["margins_pt"][2] - 20 * F.MM) < 0.01 and r["margins_pt"][0] == 40
    assert not r["keep_col_breaks"] and r["break_each"] == "page"
    sh = F.preview_shapes(r)
    assert len(sh["text"]) == 1 and len(sh["empty"]) == 1 and len(sh["lines"]) == 1
    assert "왼쪽 단만" in F.summary({"left_only": True, "cols": 2})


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
