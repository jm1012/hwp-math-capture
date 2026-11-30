"""읽지 않은 곳 점검(passage.unread_ink)과 선지 모양 점검(pdf_work._choices_mixed) 시험 (모델 없이)"""
import numpy as np
from PIL import Image, ImageDraw

from passage import unread_ink
from pdf_work import _choices_mixed

LH = 30


def canvas():
    im = Image.new("L", (600, 300), 255)
    return im, ImageDraw.Draw(im)


def test_minus_outside_formula_box():
    im, d = canvas()
    d.rectangle([100, 100, 115, 102], fill=0)        # 상자 밖 마이너스
    d.text((130, 90), "1/4", fill=0)                 # 수식 (상자 안)
    out = unread_ink(np.asarray(im), [[125, 85, 170, 115]], LH)
    assert len(out) == 1 and out[0][0] <= 100 <= out[0][2]


def test_ignored_shapes():
    im, d = canvas()
    d.ellipse([20, 20, 46, 46], outline=0, width=2)   # 동그라미 (선지 번호)
    d.line([32, 26, 32, 40], fill=0, width=2)        # 안의 숫자
    d.rectangle([60, 60, 500, 140], outline=0, width=2)  # 조건 상자 테두리
    d.line([60, 200, 400, 200], fill=0, width=1)     # 밑줄
    d.point([(300, 250), (301, 250), (300, 251)], fill=0)  # 점
    assert unread_ink(np.asarray(im), [], LH) == []


def test_glyph_pieces_merged():
    im, d = canvas()
    d.line([200, 100, 200, 112], fill=0, width=2)    # 'ㄴ'
    d.line([200, 112, 215, 112], fill=0, width=2)
    d.line([196, 120, 220, 120], fill=0, width=2)    # 'ㅡ'
    out = unread_ink(np.asarray(im), [], LH)
    assert len(out) == 1


def test_choices_mixed():
    segs = [("text", "① "), ("math", "-\\frac{1}{2}"), ("text", " ② "), ("math", "\\frac{1}{4}"),
            ("text", " ③ 1|4 ④ "), ("math", "\\frac{3}{4}"), ("text", " ⑤ "), ("math", "1")]
    assert _choices_mixed(segs)
    ok = [("text", "① "), ("math", "1"), ("text", " ② "), ("math", "2"), ("text", " ③ "), ("math", "3")]
    assert not _choices_mixed(ok)
    words = [("text", "① 참 ② 거짓 ③ "), ("math", "x"), ("text", " ④ "), ("math", "y")]
    assert not _choices_mixed(words)


def _reader(rec_text="", mfr_out=""):
    """모델 없이 _fix_unread 만 시험: 글자 인식·수식 인식을 정해진 답으로"""
    from passage import PassageReader
    r = PassageReader.__new__(PassageReader)
    r.notes = []
    r._rec_one = lambda img, box: (rec_text, 0.99)
    r.mfr = lambda crops: [mfr_out for _ in crops]
    return r


def test_fix_unread_reads_missed_hangul():
    im, d = canvas()
    d.text((100, 90), "f(x)", fill=0)              # 수식 (상자 안)
    d.line([150, 95, 150, 115], fill=0, width=3)   # 수식 뒤 아무도 안 읽은 글자 (ㄴ 모양)
    d.line([150, 115, 166, 115], fill=0, width=3)
    items = [{"box": [95, 85, 140, 118], "kind": "math", "val": "f(x)", "src": (95, 85, 140, 118)}]
    n = _reader("는")._fix_unread(im.convert("RGB"), items, [], 20, LH, [])
    assert n == 1 and any(it["kind"] == "text" and it["val"] == "는" for it in items)


def test_fix_unread_widens_formula_for_leading_minus():
    im, d = canvas()
    d.rectangle([100, 100, 115, 102], fill=0)       # 상자 밖 마이너스
    d.text((125, 90), "1/4", fill=0)
    items = [{"box": [120, 85, 170, 115], "kind": "math", "val": "\\frac{1}{4}", "src": (120, 85, 170, 115)}]
    n = _reader("-", "- \\frac{1}{4}")._fix_unread(im.convert("RGB"), items, [], 20, LH, [])
    assert n == 1 and [it["val"] for it in items if it["kind"] == "math"] == ["- \\frac{1}{4}"]
    assert items[0]["box"][0] < 100


def test_fix_unread_keeps_formula_when_reread_is_not_longer():
    im, d = canvas()
    d.rectangle([100, 100, 115, 102], fill=0)
    d.text((125, 90), "1/4", fill=0)
    items = [{"box": [120, 85, 170, 115], "kind": "math", "val": "\\frac{1}{4}", "src": (120, 85, 170, 115)}]
    n = _reader("-", "\\ \\frac{1}{4}")._fix_unread(im.convert("RGB"), items, [], 20, LH, [])
    assert n == 0 and items[0]["val"] == "\\frac{1}{4}"
