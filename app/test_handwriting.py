"""학생 필기 지우기(handwriting.py, pdf_layout.render) 시험 (모델 없이)"""
import ctypes

import numpy as np
from PIL import Image, ImageDraw

import handwriting as HW


def page():
    """인쇄 흉내: 검은 글자 줄 + 회색 칠 + 가는 회색 선, 노르스름한 종이"""
    im = Image.new("RGB", (700, 500), (246, 242, 228))
    d = ImageDraw.Draw(im)
    for y in range(30, 230, 40):
        for x in range(40, 640, 26):
            d.rectangle([x, y, x + 14, y + 20], outline=(20, 20, 20), width=3)   # 글자 대신 굵은 네모
    d.rectangle([60, 300, 260, 420], fill=(210, 210, 210))                     # 그래프 음영
    d.line([300, 300, 650, 300], fill=(150, 150, 150), width=1)                # 가는 보조선
    d.ellipse([300, 320, 330, 350], outline=(140, 140, 140), width=1)          # 원문자 테두리
    return im


def test_clean_page_unchanged():
    im = page()
    out, removed = HW.erase(im, return_mask=True)
    assert not removed.any()
    assert np.array_equal(np.asarray(out), np.asarray(im))


def test_blue_pen_removed_print_kept():
    im = page()
    d = ImageDraw.Draw(im)
    d.line([(40, 260), (660, 280)], fill=(40, 60, 200), width=3)    # 빈 곳의 파란 펜
    d.line([(40, 40), (660, 60)], fill=(40, 60, 200), width=3)      # 글자 줄을 가로지르는 파란 펜
    out = np.asarray(HW.erase(im)).astype(int)
    base = np.asarray(page()).astype(int)
    pen = np.abs(np.asarray(im).astype(int) - base).max(2) > 40
    left = np.abs(out - base).max(2) > 40
    assert left[pen].mean() < 0.1                                    # 펜은 거의 다 지움
    dark = base.mean(2) < 80
    assert (out.mean(2)[dark] < 120).mean() > 0.97                   # 겹친 곳의 인쇄 글자는 남음


def test_printed_color_fill_kept():
    im = page()
    ImageDraw.Draw(im).rectangle([400, 330, 640, 460], fill=(70, 120, 230))   # 인쇄된 색 상자 (굵은 칠)
    out = np.asarray(HW.erase(im)).astype(int)
    assert np.abs(out[340:450, 410:630] - np.asarray(im)[340:450, 410:630].astype(int)).max() == 0


def test_pencil_and_thin_curves_kept():
    """연필(무채색)은 지우지 않음: 인쇄된 가는 곡선(중괄호·그래프)과 가를 수 없어서 (v2.1.0 모델 몫)"""
    im = page()
    d = ImageDraw.Draw(im)
    pts = [(80 + 6 * t, 450 + 25 * np.sin(t / 4)) for t in range(80)]
    d.line(pts, fill=(160, 160, 160), width=3)
    out, removed = HW.erase(im, return_mask=True)
    assert not removed.any() and np.array_equal(np.asarray(out), np.asarray(im))


def test_render_drops_ink_annotation(tmp_path):
    import pypdfium2 as pdfium
    import pypdfium2.raw as R

    import pdf_layout as L
    doc = pdfium.PdfDocument.new()
    pg = doc.new_page(400, 300)
    annot = R.FPDFPage_CreateAnnot(pg.raw, R.FPDF_ANNOT_INK)
    R.FPDFAnnot_SetColor(annot, R.FPDFANNOT_COLORTYPE_Color, 20, 20, 20, 255)
    R.FPDFAnnot_SetBorder(annot, 0, 0, 3)
    pts = (R.FS_POINTF * 20)()
    for j in range(20):
        pts[j].x, pts[j].y = 50 + j * 10, 150 + 20 * np.sin(j / 2)
    R.FPDFAnnot_AddInkStroke(annot, pts, 20)
    r = R.FS_RECTF(40, 100, 300, 200)
    R.FPDFAnnot_SetRect(annot, ctypes.byref(r))
    R.FPDFPage_CloseAnnot(annot)
    pg.gen_content()
    p = str(tmp_path / "ink.pdf")
    doc.save(p)
    d = L.open_pdf(p)
    with_ink = np.asarray(L.render(d, 0, 72))
    without = np.asarray(L.render(d, 0, 72, handwriting=True))
    assert with_ink.min() < 100          # 필기 주석이 그려짐
    assert without.min() > 240           # 지우기를 켜면 주석 없이 빈 쪽


def test_array_regex_no_backtracking_hang():
    """필기를 잘못 읽은 긴 결과에서 배열→분수 정규식이 멈추지 않아야 함 (예전에는 몇 시간)"""
    import time

    import passage
    s = "\\begin{array}{c} " + "\\alpha b " * 400 + " x"
    t = time.time()
    assert passage._ARRAY2.search(s) is None
    assert time.time() - t < 1
    m = passage._ARRAY2.search("\\begin{matrix}\\alpha+1 \\\\ x^{2}\\end{matrix}")
    assert m.group(1) == "\\alpha+1" and m.group(2) == "x^{2}"


def test_printed_color_rules_kept():
    """인쇄된 색 줄(단 사이 세로줄, 머리말 가로줄)은 펜이 아님: 지우면 단 나누기가 중앙선을 못 찾음"""
    im = page()
    d = ImageDraw.Draw(im)
    d.line([(350, 10), (350, 490)], fill=(60, 90, 200), width=2)    # 단 사이 세로줄 (쪽 높이 거의 전체)
    d.line([(10, 8), (690, 8)], fill=(60, 90, 200), width=2)        # 머리말 가로줄
    d.line([(40, 262), (260, 285)], fill=(40, 60, 200), width=3)    # 펜 (비스듬한 짧은 획)
    out = np.asarray(HW.erase(im)).astype(int)
    src = np.asarray(im).astype(int)
    assert np.abs(out[20:480, 349:352] - src[20:480, 349:352]).max() < 10
    assert np.abs(out[7:10, 20:680] - src[7:10, 20:680]).max() < 10
    assert np.abs(out[268:280, 100:200] - np.asarray(page()).astype(int)[268:280, 100:200]).max(2).mean() < 20
