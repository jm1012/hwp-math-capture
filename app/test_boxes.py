"""조건 상자(네모 테두리) 찾기와 한글 파일 문단 테두리 시험 (모델 없이)"""
import os
import tempfile
import zipfile

import numpy as np
from PIL import Image, ImageDraw

from passage import find_boxes, is_box, strip_boxes, to_paragraphs

LH = 30


def canvas():
    im = Image.new("L", (1000, 600), 255)
    return im, ImageDraw.Draw(im)


def test_condition_box():
    im, d = canvas()
    d.rectangle([40, 100, 960, 300], outline=0, width=2)
    d.text((80, 150), "(ga) f(x) = x + 1", fill=0)
    out = find_boxes(np.asarray(im), LH)
    assert len(out) == 1
    x0, y0, x1, y1, label = out[0]
    assert abs(x0 - 40) <= 2 and abs(y0 - 100) <= 2 and abs(x1 - 960) <= 3 and abs(y1 - 300) <= 3 and not label


def test_bogi_box_top_line_broken_by_label():
    im, d = canvas()
    d.rectangle([40, 100, 960, 400], outline=0, width=2)
    d.rectangle([440, 90, 560, 110], fill=255)        # 위 줄 가운데를 '<보기>' 자리만큼 비움
    d.text((470, 95), "<bogi>", fill=0)
    out = find_boxes(np.asarray(im), LH)
    assert len(out) == 1 and out[0][4]


def test_tables_and_short_frames_are_not_boxes():
    im, d = canvas()
    d.rectangle([40, 50, 960, 250], outline=0, width=2)
    d.line([300, 50, 300, 250], fill=0, width=2)      # 칸 나누는 세로줄: 표
    for y in (300, 340, 380):                          # 줄줄이 붙은 칸: 표의 줄
        d.rectangle([40, y, 960, y + 40], outline=0, width=2)
    d.rectangle([40, 500, 960, 515], outline=0, width=2)  # 글 한 줄도 안 되는 높이
    assert find_boxes(np.asarray(im), LH) == []


def test_paragraph_markers():
    lines = [[("text", "다음 조건을 만족시킨다.")], [("box", "begin")], [("text", "(가) 모든 실수 ")], [("text", "에 대하여")],
             [("box", "end")], [("box", "begin")], [("box", "end")], [("text", "의 값은?")]]
    paras = to_paragraphs(lines)
    assert [p[0][1] for p in paras if is_box(p)] == ["begin", "end"]  # 빈 상자는 빠짐
    assert len(strip_boxes(paras)) == len(paras) - 2
    assert paras[1] == [("box", "begin")] and paras[3] == [("box", "end")]


def test_hwpx_paragraph_border():
    from hwpx_writer import write_hwpx
    from pdf_convert import _put_number
    hwp = _put_number([[("box", "begin")], [("text", "(가) "), ("eq", "a=1")], [("box", "end")], [("text", "일 때")]], 3, True)
    assert hwp[0] == [("text", "3. ")]
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "t.hwpx")
        rep = write_hwpx(path, [{"paras": hwp}], page_w_pt=595, page_h_pt=842)
        assert rep["boxes"] == 1 and rep["paragraphs"] == 5
        with zipfile.ZipFile(path) as z:
            header = z.read("Contents/header.xml").decode()
        assert 'connect="1"' in header and 'value="-2000"' in header


def test_preview_text():
    from pdf_work import preview_text
    t = preview_text([[("box", "begin")], [("text", "(가) 조건")], [("box", "end")]], 7).splitlines()
    assert t[0].startswith("┌") and t[1] == "7. (가) 조건" and t[2].startswith("└")


def test_clipboard_paragraph_border():
    import json
    from hwp_clipboard import build_passage_json
    d = json.loads(build_passage_json([[("text", "조건")], [("box", "begin")], [("text", "(가) "), ("eq", "a=1")],
                                       [("text", "<보기>")], [("box", "end")], [("text", "일 때")]]))
    box_bf = [k for k, b in d["bf"].items() if b["lt"] == 1 and b["bbt"] == 1]
    assert len(box_bf) == 1
    order, k = [], d["ro"]["hp"]
    while k:
        order.append(d["pp"][d["ro"][k]["pp"]]); k = d["ro"][k]["np"]
    assert len(order) == 6  # 조건, 빈 문단, (가), <보기>, 빈 문단, 일 때
    assert [p["bf"] == box_bf[0] and p["bc"] for p in order] == [False, True, True, True, True, False]
    assert order[1]["lv"] == 75 and order[2]["mi"] == -4000 and order[3]["ah"] == 3 and order[5]["mp"] == 1000
