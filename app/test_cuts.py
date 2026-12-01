"""수식·한글 경계 자르기, 조건 줄머리, 윗줄 얹힌 영문 시험 (모델 없이)"""
import numpy as np
from PIL import Image, ImageDraw

from passage import _ink_runs, _snap_span, to_paragraphs, fix_condition_labels, PassageReader

CW, LH = 30, 40


def test_ink_runs():
    g = np.full((50, 200), 255, np.uint8)
    g[10:40, 20:40] = 0
    g[10:40, 45:60] = 0
    assert _ink_runs(g, [0, 0, 200, 50]) == [(20, 40), (45, 60)]


def test_snap_span_takes_whole_glyph_and_leaves_math():
    runs = [(100, 125), (130, 160), (165, 180)]   # 수식 글자, 한글 글자, 수식 글자
    # 짐작한 한글 자리가 글자 왼쪽으로 치우치고 옆 수식 글자에 걸침
    s0, s1, *_ = _snap_span((120, 150, 0, 40), runs, CW)
    assert (s0, s1) == (125, 160)
    s0, s1, *_ = _snap_span((135, 170, 0, 40), runs, CW)   # 오른쪽 수식 글자에 조금 걸침
    assert (s0, s1) == (130, 165)


def test_hangul_span_keeps_closing_paren():
    sp = PassageReader._hangul_spans({"val": "상수)", "box": [0, 0, 100, 30]}, 30, punct=True)
    assert sp and sp[0][1] >= 99   # ')' 까지 글


def test_misread_condition_label_starts_new_paragraph():
    lines = [[("text", "(가) "), ("math", "a=1")], [("text", "(4) "), ("math", "b=2")]]
    paras = fix_condition_labels(to_paragraphs(lines))
    assert len(paras) == 2 and paras[1][0][1].startswith("(나)")


def test_paren_line_without_condition_label_still_joins():
    lines = [[("text", "함수 "), ("math", "f")], [("text", "(k) 를 정의한다")]]
    assert len(to_paragraphs(lines)) == 1


def _reader(gray):
    r = PassageReader.__new__(PassageReader)
    r._gray = gray
    r._rec_one = lambda img, box: ("의", 0.99)
    return r


def test_overbar_word_becomes_math():
    im = Image.new("L", (300, 80), 255); d = ImageDraw.Draw(im)
    d.line([20, 15, 80, 15], fill=0, width=2)          # 떠 있는 화살표 획
    d.text((25, 30), "AX", fill=0)
    d.rectangle([25, 30, 75, 55], outline=0)            # 글자 대신 굵은 잉크
    d.rectangle([110, 25, 135, 55], fill=0)            # 뒤의 한글 '의'
    g = np.asarray(im)
    items = [{"box": [15, 10, 140, 60], "kind": "text", "val": "AX의"}]
    out = _reader(g)._overbar_words(im.convert("RGB"), items, 20, LH)
    assert len(out) == 1 and out[0][0] <= 20 and out[0][2] < 110
    assert [it["val"] for it in items] == ["의"]


def test_hangul_word_without_floating_stroke_untouched():
    im = Image.new("L", (300, 80), 255); d = ImageDraw.Draw(im)
    d.rectangle([20, 15, 80, 55], fill=0)               # 위에서 아래까지 이어진 잉크 (떠 있는 획 아님)
    items = [{"box": [15, 10, 90, 60], "kind": "text", "val": "AB"}]
    assert _reader(np.asarray(im))._overbar_words(im.convert("RGB"), items, 20, LH) == []
    assert len(items) == 1


def test_hangul_span_whole_word_has_edge_flags():
    sp = PassageReader._hangul_spans({"val": "이고", "box": [0, 0, 60, 30]}, 30, punct=True)
    assert len(sp) == 1 and sp[0][4] and sp[0][5]
    assert _snap_span(sp[0], [(2, 28), (31, 58)], 30)[:2] == (0, 60)
