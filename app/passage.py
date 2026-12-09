"""글자 + 수식이 섞인 지문 인식.

1. 수식 위치 검출 (MFD)
2. 수식 박스 가장자리에 붙은 한글 글자는 잘라냄 (OCR 글자 위치 + 끝부분 재인식)
3. 수식 부분을 흰색으로 가리고 한글 OCR (PaddleOCR 한국어)
4. 수식 조각은 MFR 로 LaTeX 인식
5. 위치로 줄을 묶고 왼쪽→오른쪽으로 이어 붙인 뒤, 줄바꿈된 문장은 한 문단으로 합침

결과: 문단 목록. 문단은 [("text", "함수 "), ("math", "f(x)=x^2"), ...]
"""
from __future__ import annotations

import re
import time

import numpy as np
from PIL import Image, ImageDraw

from latex_fix import (clean_latex, fix_choices, o_after_math, single_letters, split_i, split_tail, unify_choices,
                       zero_to_o)

_TAIL_O = re.compile(r"^(.*\S)\s+(?:O|o|\\mathrm\s*\{\s*O\s*\}|\\circ)\s*$", re.S)

HANGUL_RUN = re.compile(r"[가-힣ㄱ-ㅎ]+")
_FIT_TAIL = ").],?!·:;'\""


def _hangul_mid(sp) -> float:
    """한글 자리(punct=True 꼴)에서 끝 문장부호(0.4칸씩)를 뺀 한글 부분의 가운데"""
    t = sp[6]
    nh = len("".join(HANGUL_RUN.findall(t)))
    npun = len(t) - len(t.rstrip(_FIT_TAIL))
    end = sp[0] + (sp[1] - sp[0]) * nh / max(1e-6, nh + 0.4 * npun) if nh else sp[1]
    return (sp[0] + end) / 2


def _fit_text(t: str) -> str:
    """잘라 읽은 글에서 띄어쓰기와 끝 문장부호만 뗌 (앞에 붙은 ')' 나 숫자는 남겨 수식 조각이 든 것을 알아봄)"""
    return re.sub(r"\s", "", t).rstrip(_FIT_TAIL)


_HANGUL_TEXT = re.compile(r"[가-힣ㄱ-ㅎ]+[)\].,?!]*")


def _area(b):
    return max(0, b[2] - b[0]) * max(0, b[3] - b[1])


def _inter(a, b):
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


CHOICE_MARKS = "①②③④⑤"
JAMO_HEAD = re.compile(r"^[7ㄱ¬LㄴlICcEㄷㄹ=]\s*[.,·]")


_JAMO_VAL = re.compile(r"[ㄱ-ㅎ](, [ㄱ-ㅎ])*")


def _no_syllables(found, ws):
    """모양으로 읽은 <보기> 선지 값(ㄱ, ㄴ) 중 글자 인식이 완성된 한글 글자('1개' 의 '개')를 읽은 자리는 버림:
    ㄱ, ㄴ 선지에는 완성 글자가 없다 (<보기> 가 ㄱㄴㄷ 이 아닌 점(•) 목록인 '옳은 것의 개수' 문제)"""
    out = []
    for b, v in found:
        if any(re.search(r"[가-힣]", w["val"]) and _inter(w["box"], b) > 0.3 * min(_area(b), _area(w["box"])) for w in ws):
            continue
        out.append((b, v))
    return out


def _leftmost(w, ws):
    """같은 줄에서 가장 왼쪽 단어인지"""
    y0, y1 = w["box"][1], w["box"][3]
    for o in ws:
        if o is w or o["box"][0] >= w["box"][0]:
            continue
        ov = min(y1, o["box"][3]) - max(y0, o["box"][1])
        if ov > 0.5 * min(y1 - y0, o["box"][3] - o["box"][1]):
            return False
    return True


def _ink_box(gray, b, th=160, pad=2):
    """박스를 실제 글자(검은 점)가 있는 곳까지 줄인다. 비어 있으면 None"""
    x0, y0, x1, y1 = (int(round(v)) for v in b)
    a = gray[max(0, y0):y1, max(0, x0):x1] < th
    ys, xs = np.nonzero(a)
    if len(xs) < 6:
        return None
    return [max(0, x0) + xs.min() - pad, max(0, y0) + ys.min() - pad, max(0, x0) + xs.max() + pad + 1,
            max(0, y0) + ys.max() + pad + 1]


def _ink_runs(gray, b, th=160):
    """박스 안 잉크가 있는 세로 열 묶음 [(시작 x, 끝 x)] (끝은 포함 안 함). 빈 열이 글자 사이 경계"""
    H, W = gray.shape
    x0, x1 = max(0, int(b[0])), min(W, int(np.ceil(b[2])))
    y0, y1 = max(0, int(b[1])), min(H, int(np.ceil(b[3])))
    if x1 <= x0 or y1 <= y0:
        return []
    cols = (gray[y0:y1, x0:x1] < th).any(axis=0)
    runs, start = [], None
    for i, c in enumerate(list(cols) + [False]):
        if c and start is None:
            start = i
        elif not c and start is not None:
            runs.append((x0 + start, x0 + i)); start = None
    return runs


def _snap_span(sp, runs, cw):
    """OCR 낱말 상자에서 짐작한 한글 자리(sp)를 실제 잉크 경계에 맞춘다.
    자리에 대부분 든 잉크 묶음은 통째로 넣고, 걸치기만 한 묶음(옆 수식 글자)은 뺀다.
    (짐작한 경계가 글자 가운데를 지나가면 '고' 조각이 수식에 들어가 ω 가 되는 등)"""
    s0, s1 = sp[0], sp[1]
    word0, word1 = (sp[4], sp[5]) if len(sp) >= 6 else (False, False)
    if len(sp) >= 6 and not (word0 or word1):  # 낱말 가운데 한글: 두 끝 다 짐작이라 맞출 기준이 없음
        return tuple(sp[:4])
    n0, n1 = s0, s1
    for a, c in runs:
        if c <= s0 or a >= s1 or c - a > 1.5 * cw:  # 안 겹침, 또는 여러 글자가 붙은 큰 묶음(경계를 모름)
            continue
        # 낱말 상자가 글자보다 좁아 한 글자 잉크 묶음 안에 통째로 든 경우('은' 상자가 ㅡ 획 폭의 절반): 그 묶음이 글자
        inside = (a >= s0 and c <= s1) or (a <= s0 and c >= s1)
        # 글자 수로 짐작한 경계에 걸친 좁은 묶음(괄호, 1, |)은 수식 쪽. 낱말 상자 끝에 걸친 것은 그 낱말 글자('이' 의 ㅣ)
        narrow_ok = c - a >= 0.4 * cw or (a < s0 and word0) or (c > s1 and word1)
        if inside or (narrow_ok and min(c, s1) - max(a, s0) >= 0.5 * (c - a)):
            n0, n1 = min(n0, a), max(n1, c)
        elif a < s0:
            n0 = max(n0, c)
        else:
            n1 = min(n1, a)
    return (n0, n1) + tuple(sp[2:4]) if n1 > n0 else tuple(sp[:4])


def _split_at_rules(boxes, gray, lh):
    """수식 박스를 가로지르는 긴 가로줄(조건 상자 테두리 등: 박스 양옆 밖까지 이어짐)에서 위아래로 나눔.
    분수 막대는 박스 밖으로 나가지 않으므로 건드리지 않음"""
    H, W = gray.shape
    out = []
    for b in boxes:
        x0, y0, x1, y1 = (int(round(v)) for v in b)
        ext = max(4, int(0.6 * lh))
        if y1 - y0 < 1.5 * lh or x0 - ext < 0 or x1 + ext > W:
            out.append(b); continue
        rows = (gray[max(0, y0):min(H, y1), x0 - ext:x1 + ext] < 160).mean(axis=1)
        cut = [y0 + i for i, r in enumerate(rows) if r > 0.97 and 0.3 * lh < i < (y1 - y0) - 0.3 * lh]
        if not cut:
            out.append(b); continue
        a, c = min(cut), max(cut)
        for part in ([x0, y0, x1, a - 1], [x0, c + 2, x1, y1]):
            t = _ink_box(gray, part)
            if t and t[3] - t[1] > 0.3 * lh:
                out.append(t)
    return out


# 한 칸 조각: 일반 글자 | 명령(\\alpha) | 기호 명령(\\,) | 중괄호 묶음. 원자 묶음 (?>…) 으로 한 번 정한 조각은 다시 나누지 않음
# (예전 식은 '\\alpha' 를 '\\a'+'lpha' 등 여러 가지로 나눌 수 있어, 필기를 잘못 읽은 긴 결과에서 몇 시간씩 멈췄음)
_CELL = r"(?:(?>[^{}\\&]|\\[A-Za-z]+(?![A-Za-z])|\\[^A-Za-z\\]|\{(?:[^{}]|\{[^{}]*\})*\}))+?"
_ARRAY2 = re.compile(r"\\begin\{(?:array\}\s*\{\s*c\s*\}|matrix\}|smallmatrix\})\s*"
                     r"(" + _CELL + r")\s*\\\\\s*"
                     r"(" + _CELL + r")\s*(?:\\\\\s*)?\\end\{(?:array|matrix|smallmatrix)\}")


def _has_bar(gray, cw):
    """그림에 분수 막대(위아래가 빈 짧은 가로줄)가 있나"""
    ink = gray < 160
    H, W = ink.shape
    for y in range(2, H - 2):
        row = ink[y]
        d = np.diff(np.concatenate([[0], row.astype(np.int8), [0]]))
        for a, e in zip(np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]):
            if e - a >= 1.2 * cw and not ink[max(0, y - 3), a:e].all() and not ink[min(H - 1, y + 3), a:e].all() \
                    and ink[max(0, y - 2):y + 3, a:e].sum(axis=0).max() <= 4:
                return True
    return False


def _array_to_frac(latex, gray, cw):
    """한 칸짜리 두 줄 배열(array{c}, matrix)은 분수 막대를 놓친 분수인 경우가 많음: 그림에 분수 막대가 있으면 \\frac 로.
    (막대가 없으면 진짜 배열·이항계수일 수 있으므로 그대로)"""
    if "&" in latex or not _ARRAY2.search(latex):
        return latex
    try:
        if not _has_bar(gray, cw):
            return latex
    except Exception:  # noqa: BLE001
        return latex
    return _ARRAY2.sub(lambda m: "\\frac{" + m.group(1).strip() + "}{" + m.group(2).strip() + "}", latex, count=1)


# 수학 시험지에 자주 나오는 낱말을 OCR 이 비슷한 글자로 잘못 읽은 것 (받침·모음 하나 차이)
_WORD_FIX = [("수럼", "수렴"), ("최슷", "최솟"), ("최댄", "최댓"), ("슷자", "숫자")]


_NOT_MATH = re.compile(r"\\(?:newcommand|renewcommand|def|put|line|multiput|qbezier|begin\s*\{\s*picture|usepackage|documentclass|"
                       r"label|ref|cite|footnote|section|item|hline|includegraphics)\b")


def _hallucinated(latex, width, cw):
    """수식 인식 결과가 지어낸 것인가: 수식에 쓰지 않는 명령, 같은 조각의 반복('\\L \\L \\L …'),
    그림 폭에 비해 터무니없이 긴 결과"""
    if _NOT_MATH.search(latex):
        return True
    toks = [t for t in re.findall(r"\\[A-Za-z]+|\\.|[^\s{}]", latex) if t not in ("\\,", "\\;", "\\!", "\\ ", "\\:", "\\quad", "\\qquad")]
    for n in (1, 2, 3, 4, 5, 6, 8, 10, 12):  # n 개 토큰 묶음이 연달아 5번 이상
        for i in range(0, max(0, len(toks) - 5 * n + 1)):
            seg = toks[i:i + n]
            if all(toks[i + k * n:i + (k + 1) * n] == seg for k in range(1, 5)) and not all(re.fullmatch(r"[0-9.]", x) for x in seg):
                return True
    return len(toks) > 6 * max(1.0, width / max(cw, 1)) + 10


def _attach_scripts(segs):
    """위·아래 첨자로 시작하는 수식('^2 g(c)')은 바로 앞 글자 조각('(ln 2)', 한글 없음)의 첨자: 그 조각을 수식 앞으로 옮김"""
    out = []
    for k, v in segs:
        if k == "math" and re.match(r"\s*[\^_]", v) and out and out[-1][0] == "text":
            m = re.search(r"(\([^()가-힣]{1,12}\)|[A-Za-z0-9]{1,6})$", out[-1][1].rstrip())
            if m and out[-1][1].rstrip() == out[-1][1].rstrip()[:m.start()] + m.group(1):
                tok = m.group(1)
                rest = out[-1][1].rstrip()[:m.start()]
                tok = re.sub(r"\bln\b", r"\\ln", tok)
                out[-1] = ("text", rest)
                if not rest:
                    out.pop()
                v = tok + " " + v.lstrip()
        out.append((k, v))
    return out


def _fix_words(v):
    for a, b in _WORD_FIX:
        if a in v:
            v = v.replace(a, b)
    return v


def _rule_rows(gray, width, frac=0.4):
    """그림을 가로지르는 긴 가로줄(상자 테두리)의 y 들. 줄마다 가장 긴 잉크 줄기가 폭의 frac 이상"""
    ink = gray < 160
    cand = np.nonzero(ink.mean(axis=1) >= frac)[0]
    out = []
    for y in cand.tolist():
        row = ink[y]
        d = np.diff(np.concatenate([[0], row.astype(np.int8), [0]]))
        st, en = np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]
        if len(st) and (en - st).max() >= frac * width:
            if out and y - out[-1][1] <= 2:
                out[-1][1] = y
            else:
                out.append([y, y])
    return [(a + b) / 2 for a, b in out]


def find_boxes(gray, lh, th=160):
    """조건 상자(네모 테두리): 위·아래 긴 가로줄 + 양 끝 세로줄, 안에 칸 나누는 선 없음.
    〈보기〉 상자처럼 위 줄 가운데가 글자로 끊긴 것도 찾음. 결과: [(x0, y0, x1, y1, 위줄 끊김)]"""
    ink = gray < th
    H, W = ink.shape
    tol = max(6, round(0.012 * W))
    # 줄마다 긴 잉크 줄기 (위 줄이 '보기' 글자로 끊긴 상자도 잡으려고 짧은 조각을 이어 봄)
    segs = []
    for y in np.nonzero(ink.sum(axis=1) >= 0.15 * W)[0].tolist():
        d = np.diff(np.concatenate([[0], ink[y].astype(np.int8), [0]]))
        st, en = np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]
        rs = [(a, b) for a, b in zip(st.tolist(), en.tolist()) if b - a >= 0.08 * W]
        if not rs:
            continue
        cur = list(rs[0]) + [rs[0][1] - rs[0][0], 0]
        for a, b in rs[1:]:
            if a - cur[1] <= 0.35 * W:
                cur[3] = max(cur[3], a - cur[1]); cur[1] = b; cur[2] += b - a
            else:
                segs.append((y, *cur)); cur = [a, b, b - a, 0]
        segs.append((y, *cur))
    lines = []  # [y0, y1, x0, x1, 끊긴 폭]
    for y, a, b, ink_len, gap in segs:
        if b - a < 0.3 * W:
            continue
        for ln in lines:
            if y - ln[1] <= 3 and abs(a - ln[2]) <= tol and abs(b - ln[3]) <= tol:
                ln[1] = y; ln[4] = min(ln[4], gap); break
        else:
            lines.append([y, y, a, b, gap])
    out = []
    for i, (ty0, ty1, a, b, gap) in enumerate(lines):
        for j in range(i + 1, len(lines)):
            by0, by1, c, e, gap2 = lines[j]
            if abs(a - c) > tol or abs(b - e) > tol or by0 - ty1 < 1.2 * lh:
                continue
            if gap2 > 0:  # 아래 줄은 끊기지 않음
                break
            x0, x1 = min(a, c), max(b, e)
            col = lambda x: ink[ty1:by0 + 1, max(0, x - 2):x + 3].any(axis=1).mean()  # noqa: E731
            if col(x0 + 1) < 0.9 or col(x1 - 2) < 0.9:
                break
            # 안쪽에 세로줄·가로줄(표 칸)이 있으면 상자가 아님
            inner = ink[ty1 + 2:by0 - 1, x0 + 4:x1 - 4]
            if inner.size and (inner.mean(axis=0).max() >= 0.9 or inner.mean(axis=1).max() >= 0.9):
                break
            out.append([int(x0), int(ty0), int(x1), int(by1), gap > 0])
            break
    # 다른 상자 안에 든 상자(겹친 상자)는 바깥 것만
    out = [r for r in out if not any(o is not r and o[0] <= r[0] + 2 and o[1] <= r[1] + 2 and o[2] >= r[2] - 2
                                     and o[3] >= r[3] - 2 for o in out)]
    # 줄줄이 붙은 칸(표의 줄)은 상자가 아님
    out = [r for r in out if not any(o is not r and (abs(o[1] - r[3]) <= 3 or abs(o[3] - r[1]) <= 3)
                                     and abs(o[0] - r[0]) <= tol for o in out)]
    return out


def _mark_box(gray, b, lh, first_only=False):
    """글자 인식이 읽은 선지 번호 동그라미 자리를 잉크에 맞춤. 글자 상자는 동그라미보다 좁은 일이 많아
    (가장자리를 다음 값으로 읽게 됨) 좌우로 넓혀 상자와 겹치는 잉크 묶음(동그라미는 가로로 이어진 한 묶음)까지 넓히고,
    동그라미 찾기 상자처럼 둘레 바깥까지 둔다. 동그라미 꼴(가로세로 비슷)이 아니면 None.
    first_only: 번호와 값이 한 낱말('①ㄱ,ㄴ')이면 맨 앞 잉크 묶음만"""
    e = 0.5 * lh
    runs = [r for r in _ink_runs(gray, [b[0] - e, b[1], b[2] + e, b[3]], th=200) if r[1] > b[0] and r[0] < b[2]]
    if not runs:
        return None
    if first_only:
        runs = runs[:1]
    t = _ink_box(gray, [runs[0][0], b[1], runs[-1][1], b[3]], th=200, pad=4)  # 옅은 가장자리까지 (보기 ㄱㄴㄷ 읽기도 200 기준)
    if t is None or not 0.5 <= (t[2] - t[0]) / max(1, t[3] - t[1]) <= 1.6:
        return None
    return [float(x) for x in t]


def _drop_marks(words, marks):
    """따로 넣은 선지 번호 자리와 겹치는 글자 인식 낱말 정리: 번호만 읽은 낱말은 빼고,
    번호로 시작하는 낱말('①5')은 번호 뒤 부분만 남김"""
    if not marks:
        return words
    out = []
    for w in words:
        b, v = w["box"], str(w["val"]).strip()
        m = next((m for m in marks if _inter(b, m["box"]) > 0.3 * min(_area(m["box"]), _area(b))), None)
        if m is None:
            out.append(w)
        elif v and v[0] in CHOICE_MARKS and v[1:].strip() and b[2] > m["box"][2]:
            out.append(dict(w, box=[m["box"][2], b[1], b[2], b[3]], val=v[1:].strip()))
        elif not (v and (v in CHOICE_MARKS or _inter(b, m["box"]) > 0.6 * _area(b))):
            out.append(w)
    return out


def _cut_marks(b, marks):
    """수식 박스가 보기 번호 동그라미를 품고 있으면 동그라미 자리에서 잘라 여러 박스로 나눈다.
    (보기 줄 전체, 또는 두 줄짜리 보기를 수식 하나로 잡은 경우). 결과: 박스 목록"""
    inside = [m["box"] for m in marks if _inter(b, m["box"]) > 0.5 * _area(m["box"])]
    if not inside:
        return [list(b)]
    rows = []  # 동그라미를 줄별로 묶음
    for mb in sorted(inside, key=lambda m: (m[1] + m[3]) / 2):
        cy, h = (mb[1] + mb[3]) / 2, mb[3] - mb[1]
        if rows and abs(cy - rows[-1]["cy"]) < 0.5 * h:
            rows[-1]["ms"].append(mb)
        else:
            rows.append({"cy": cy, "h": h, "ms": [mb]})
    out = []
    for i, r in enumerate(rows):
        y0 = b[1] if i == 0 else (rows[i - 1]["cy"] + r["cy"]) / 2
        y1 = b[3] if i == len(rows) - 1 else (r["cy"] + rows[i + 1]["cy"]) / 2
        x = b[0]
        for mb in sorted(r["ms"]) + [[b[2], 0, b[2], 0]]:
            if mb[0] - x > 4:
                out.append([x, y0, mb[0], y1])
            x = max(x, mb[2])
    return out


class PassageReader:
    def __init__(self, mfd, mfr, ocr_det: str, ocr_rec: str, ocr_dict: str, scale_to: int = 1000, figures=None):
        from rapidocr import RapidOCR
        from rapidocr.ch_ppocr_rec import TextRecInput
        self.mfd, self.mfr, self.scale_to = mfd, mfr, scale_to
        self.figures = figures  # 그림·표 찾기 (없으면 그림 처리 안 함)
        base = {"Global.use_cls": False, "Global.log_level": "error",
                "Det.model_path": ocr_det, "Rec.model_path": ocr_rec, "Rec.rec_keys_path": ocr_dict}
        # 첫 번째 OCR (수식 박스 속 한글 위치 찾기): 기본값(짧은 변 736 이상으로 키움). 크게 볼수록 수식 박스를 정확히 자름
        self.ocr = RapidOCR(params=base)
        # 두 번째 OCR (수식을 가린 그림의 글자): 긴 변 960. 기본값은 가로 3000px 넘게 키워 느리고 한글도 더 틀림
        self.ocr_text = RapidOCR(params={**base, "Det.limit_type": "max", "Det.limit_side_len": 960})
        self._TextRecInput = TextRecInput
        try:
            from spacing import Spacer
            self.spacer = Spacer()
        except Exception:  # noqa: BLE001  띄어쓰기 모델이 없으면 OCR 띄어쓰기 그대로
            self.spacer = None
        self.timing = (0.0, 0.0, 0.0)

    # ------------------------------------------------------------ 부품
    def _words(self, img, text_pass=False):
        r = (self.ocr_text if text_pass else self.ocr)(np.asarray(img)[:, :, ::-1], return_word_box=True)
        out = []
        for line in (r.word_results or []):
            # 보통 줄 = [(글자, 점수, 네 꼭짓점), …]. 가끔 빈 항목이나, 단어 하나짜리 줄이 (글자, 점수, 꼭짓점)
            # 그대로 나옴 (예전엔 여기서 오류가 나 인식이 멈춤)
            if isinstance(line, (tuple, list)) and len(line) == 3 and isinstance(line[0], str):
                line = [line]
            for item in line:
                if not isinstance(item, (tuple, list)) or len(item) != 3 or not isinstance(item[0], str) \
                        or item[2] is None or len(item[2]) == 0:
                    continue
                txt, _sc, box = item
                xs = [p[0] for p in box]; ys = [p[1] for p in box]
                out.append({"box": [min(xs), min(ys), max(xs), max(ys)], "val": txt})
        return out

    def rec_image(self, crop):
        """작은 그림 한 줄을 글자 인식만 (검출 없이) → (글자, 점수)"""
        if self.ocr.text_rec is None:
            self.ocr._load_rec_model()
        r = self.ocr.text_rec(self._TextRecInput(img=[np.asarray(crop.convert("RGB"))[:, :, ::-1]]))
        return (r.txts[0].strip(), float(r.scores[0])) if r.txts else ("", 0.0)

    def _rec_one(self, img, box):
        crop = img.crop(tuple(int(v) for v in box))
        r = self.ocr.text_rec(self._TextRecInput(img=[np.asarray(crop)[:, :, ::-1]]))
        return (r.txts[0].strip(), float(r.scores[0])) if r.txts else ("", 0.0)

    def _formulas(self, img):
        fs = self.mfd(img)
        drop = set()
        for i, f in enumerate(fs):  # 겹친 박스: 작은 것 2개 이상을 품은 큰 박스는 버리고, 1개만 품으면 안쪽을 버림
            inner = [j for j, g in enumerate(fs) if j != i and _inter(g["box"], f["box"]) > 0.8 * _area(g["box"])]
            if len(inner) >= 2:
                drop.add(i)
            elif len(inner) == 1:
                drop.add(inner[0])
        return [f["box"] for i, f in enumerate(fs) if i not in drop]

    @staticmethod
    def _hangul_spans(w, cw, punct=False):
        v = w["val"]; x0, y0, x1, y1 = w["box"]
        if not HANGUL_RUN.search(v):
            return []
        if HANGUL_RUN.fullmatch(v) or re.fullmatch(r"[(\[<〈]\s*[가-힣]{1,2}\s*[)\]>〉]", v):
            # 한글 낱말, 조건 머리 "(가)" 는 괄호까지 글자
            return [(x0, x1, y0, y1, True, True, v) if punct else (x0, x1, y0, y1)]
        out = []
        for m in (_HANGUL_TEXT if punct else HANGUL_RUN).finditer(v):  # punct: 한글 뒤 닫는 괄호·문장 부호도 글 ("(k는 상수)" 의 ')')
            n = len(HANGUL_RUN.findall(m.group())[0]) if punct else m.end() - m.start()
            n += 0.4 * (m.end() - m.start() - n)  # 괄호·쉼표는 한글보다 좁음
            if m.end() == len(v):
                sp = (x1 - n * cw, x1, y0, y1)
            elif m.start() == 0:
                sp = (x0, x0 + n * cw, y0, y1)
            else:
                L = len(v); sp = (x0 + (x1 - x0) * m.start() / L, x0 + (x1 - x0) * m.end() / L, y0, y1)
            # punct: 끝이 낱말 상자 끝(믿을 만함)인지, 글자 수로 짐작한 곳인지도 붙임 (_snap_span 용)
            out.append(sp + (m.start() == 0, m.end() == len(v), m.group()) if punct else sp)
        return out

    def _fit_span(self, img, sp, runs, cw):
        """낱말 한쪽 끝에 붙은 한글 자리(sp)의 다른 쪽 끝은 글자 수 × 한 칸으로 짐작한 것이라 어긋나기 쉽다
        ('sinθ+cosθ의' 의 θ 까지 한글 자리로 잡음). 짐작한 곳 근처의 빈 열마다 잘라 그 한글로 읽히는지 보고,
        읽히는 것 중 가장 좁게 자른 곳을 쓴다. 마땅한 곳이 없으면 잉크 경계에 맞추기만 (_snap_span)."""
        snapped = _snap_span(sp, runs, cw)
        if len(sp) < 7 or sp[4] == sp[5]:
            return snapped, False
        want = "".join(HANGUL_RUN.findall(sp[6]))
        g = self._gray if getattr(self, "_gray", None) is not None else np.asarray(img.convert("L"))
        right = sp[5]  # 낱말 오른쪽 끝에 붙은 한글 → 왼쪽 끝을 찾음
        e = sp[0] if right else sp[1]
        if right:
            cands = sorted({a for a, _ in runs if abs(a - e) <= 0.7 * cw and a < sp[1] - 0.3 * cw})
        else:
            cands = sorted({c for _, c in runs if abs(c - e) <= 0.7 * cw and c > sp[0] + 0.3 * cw})
        best = None
        for x in cands:
            # 낱말 상자 끝이 글자 끝보다 조금 짧은 일이 있어 0.3칸 더 봄
            part = _ink_box(g, [x, sp[2], sp[1] + 0.3 * cw, sp[3]] if right else [sp[0] - 0.3 * cw, sp[2], x, sp[3]], pad=1)
            if part is None:
                continue
            # 가로는 잉크에 거의 붙여(옆 글자가 안 들게), 세로는 낱말 높이 그대로 (위아래를 딱 붙이면 '의' 를 'O' 로 읽음)
            t, sc = self._rec_one(img, [part[0] - 2, sp[2], part[2] + 2, sp[3]])
            w = part[2] - part[0]
            _dbg("fit_span", sp[:2], want, x, part, t, sc)
            # 한글 말고 다른 글자(숫자·영문)까지 읽히면 수식 일부가 들어간 것 ('b에' 를 '6에' 로) → 안 씀
            if sc > 0.7 and _fit_text(t) == want and (best is None or w < best[0]):
                best = (w, x)
        if best is None:
            return snapped, False
        x = best[1]
        if right:
            prev = max((c for _, c in runs if c <= x), default=x)
            return ((prev + x) / 2, snapped[1]) + tuple(sp[2:4]), True
        nxt = min((a for a, _ in runs if a >= x), default=x)
        return (snapped[0], (x + nxt) / 2) + tuple(sp[2:4]), True

    def _trim_edges(self, img, b, cw, sides=(1, -1), rows=None):
        """수식 박스 끝에 한글 글자(의, 이, 인 …)가 붙어 있거나 걸쳐 있으면 잘라낸다.
        박스 끝이 글자 중간에 걸친 경우를 위해 창을 조금씩 밖으로 밀어 가며 읽는다."""
        b = list(b)
        if b[3] - b[1] > 2.5 * cw:
            return b
        g = getattr(self, "_gray", None)
        W = img.width
        for side in sides:
            for _ in range(2):
                if b[2] - b[0] < 1.0 * cw:
                    break
                best = None
                for d in (0.0, 0.2, 0.4, 0.6, 0.8):
                    if side == 1:
                        x1 = min(W, b[2] + d * cw); seg = [x1 - 1.15 * cw, b[1], x1, b[3]]
                    else:
                        x0 = max(0, b[0] - d * cw); seg = [x0, b[1], x0 + 1.15 * cw, b[3]]
                    if d and g is not None:  # 밖으로 민 창: 박스 끝 바로 밖에 잉크가 이어져 있을 때만
                        e = int(b[2] if side == 1 else b[0])
                        band = g[int(b[1]):int(b[3]), max(0, e - 2):min(W, e + 3)] < 160
                        if not band.any():
                            break
                    t, sc = self._rec_one(img, seg)
                    if sc > (0.7 if d == 0 else 0.85) and t and HANGUL_RUN.fullmatch(t) and len(t) == 1:
                        if best is None or sc > best[0]:
                            best = (sc, seg, t)
                if best is None:
                    break
                seg = best[1]
                cut = self._glyph_cut(img, b, seg, side, cw, best[2], rows) if g is not None else None
                if side == 1:
                    b[2] = cut if cut is not None else seg[2] - cw
                    glyph = [b[2], b[1], seg[2], b[3]]
                else:
                    b[0] = cut if cut is not None else seg[0] + cw
                    glyph = [seg[0], b[1], b[0], b[3]]
                self._trimmed.append((glyph, best[2]))
        return b

    def _glyph_cut(self, img, b, seg, side, cw, ch, rows=None):
        """_trim_edges 가 끝에서 찾은 한글 글자(ch)와 수식 사이를 자를 곳: 글자 폭을 한 칸(cw)으로 짐작하면
        바로 옆 수식 글자(A^C 의 C 등)까지 잘리므로, 짐작한 곳 근처의 빈 열(잉크 묶음 경계)마다 잘라 보고
        잘라 낸 쪽이 그 글자 하나로 가장 잘 읽히는 곳을 고른다. 마땅한 곳이 없으면 None (예전처럼 한 칸)"""
        g = self._gray
        e = seg[2] - cw if side == 1 else seg[0] + cw
        # 빈 열은 수식 전체 높이에서 봄 (키 큰 수식의 띠만 볼 때 위첨자 '−3' 을 자르지 않게)
        r0, r1 = rows if rows else (b[1], b[3])
        runs = _ink_runs(g, [min(b[0], seg[0]), r0, max(b[2], seg[2]), r1])
        if side == 1:
            cands = [a for a, _ in runs if abs(a - e) <= 0.6 * cw and a > b[0] + 0.3 * cw]
        else:
            cands = [c for _, c in runs if abs(c - e) <= 0.6 * cw and c < b[2] - 0.3 * cw]
        best = None
        for x in cands:
            part = _ink_box(g, [x, b[1], seg[2], b[3]] if side == 1 else [seg[0], b[1], x, b[3]], pad=1)
            if part is None or not (0.5 * cw <= part[2] - part[0] <= 1.4 * cw):
                continue
            t, sc = self._rec_one(img, part)
            # 넓이는 수식 전체 높이로 잼 (띠 위의 위첨자까지 잘라 낸 쪽에 들면 더 넓음)
            full = _ink_box(g, [x, r0, seg[2], r1] if side == 1 else [seg[0], r0, x, r1], pad=1) or part
            w = full[2] - full[0]
            # 그 글자로 읽히는 것 중 가장 좁게 자른 것 (옆 괄호 '{' 등을 붙여도 같은 글자로 읽히므로)
            if t == ch and sc > 0.7 and (best is None or w < best[0]):
                best = (w, x)
        if best is None:
            return None
        # 경계 빈 열의 가운데에서 자름
        x = best[1]
        if side == 1:
            prev = max((c for _, c in runs if c <= x), default=x)
            return (prev + x) / 2
        nxt = min((a for a, _ in runs if a >= x), default=x)
        return (x + nxt) / 2

    def _overbar_words(self, img, items, cw, lh):
        """영문자가 든 글자 낱말 위에 빈 줄을 두고 떠 있는 가로획(벡터 화살표, 선분 윗줄)이 있으면
        그 획 아래 부분을 수식 상자로 돌려준다 (items 에서는 그 부분을 빼고, 남은 양옆은 다시 읽어 글로).
        한글 낱말에는 글자 둘 이상 폭으로 떠 있는 획이 없음."""
        g = self._gray; H, W = g.shape
        out = []
        for it in [it for it in items if it["kind"] == "text" and re.search(r"[A-Za-z]", str(it["val"]))]:
            x0, y0, x1, y1 = (int(round(v)) for v in it["box"])
            a = g[max(0, y0):min(H, y1), max(0, x0):min(W, x1)] < 160
            if a.shape[0] < 4:
                continue
            # 위쪽 40% 안에서 한 칸(cw) 넘게 이어진 가로획 찾기
            stroke = None
            for r in range(int(0.4 * a.shape[0])):
                row = np.concatenate([[False], a[r], [False]]).astype(np.int8)
                d = np.diff(row); st, en = np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]
                if len(st):
                    k = int(np.argmax(en - st))
                    if en[k] - st[k] >= 1.0 * cw:
                        stroke = (r, st[k], en[k]); break
            if stroke is None:
                continue
            r, sa, sb = stroke
            m = max(1, int(0.15 * (sb - sa)))
            inner = a[:, sa + m:sb - m]
            # 획 아래에 빈 줄(2줄 이상)이 있고 그 아래에 글자가 있어야 '떠 있는' 획
            filled = inner[r:].any(axis=1)
            k = 0
            while k < len(filled) and filled[k]:
                k += 1
            gap = 0
            while k + gap < len(filled) and not filled[k + gap]:
                gap += 1
            if k > 0.3 * lh or gap < 2 or k + gap >= len(filled):
                continue
            xs = np.array([sa, sb - 1])
            bx0, bx1 = x0 + xs[0], x0 + xs[-1] + 1
            # 획 양옆에 붙은 절댓값 세로줄 |…| 도 수식에 넣음
            for ra, rc in _ink_runs(g, [x0, y0, x1, y1]):
                tall = _ink_box(g, [ra, y0, rc, y1], pad=0)
                if tall and rc - ra < 0.25 * cw and tall[3] - tall[1] > 0.8 * lh and \
                        (0 <= bx0 - rc < 0.5 * cw or 0 <= ra - bx1 < 0.5 * cw):
                    bx0, bx1 = min(bx0, ra), max(bx1, rc)
            mb = _ink_box(g, [bx0 - 1, y0, bx1 + 1, y1])
            if mb is None:
                continue
            items.remove(it)
            out.append(mb)
            for side in ([x0, y0, bx0 - 1, y1], [bx1 + 1, y0, x1, y1]):
                t = _ink_box(g, side, pad=1)
                if t and t[2] - t[0] > 0.3 * cw:
                    v, sc = self._rec_one(img, t)
                    if v and sc > 0.5:
                        items.append({"box": t, "kind": "text", "val": v})
        return out

    def _grow_rows(self, t, lo, hi, lh):
        """상자 t 를 위아래로 잉크가 이어지는 데까지 넓힘 (lo~hi 안, 빈 줄이 0.15줄 넘게 이어지면 멈춤: 윗줄 글자를 끌어오지 않게)"""
        g = self._gray
        x0, x1 = int(max(0, t[0])), int(min(g.shape[1], t[2]))
        ink = (g[:, x0:x1] < 160).any(axis=1) if x1 > x0 else None
        if ink is None:
            return list(t)
        gap = max(2, int(0.15 * lh))
        y0, y1 = int(t[1]), int(t[3])
        y, blank = y0 - 1, 0
        while y >= max(0, int(lo)) and blank <= gap:
            blank = 0 if ink[y] else blank + 1
            if ink[y]:
                y0 = y
            y -= 1
        y, blank = y1, 0
        while y < min(len(ink), int(hi)) and blank <= gap:
            blank = 0 if ink[y] else blank + 1
            if ink[y]:
                y1 = y + 1
            y += 1
        return [t[0], min(t[1], y0), t[2], max(t[3], y1)]

    def _unit_choices(self, boxes, items, ws, lh):
        """선지 값이 '수+한글 단위'('6개', '10 cm' 은 아님)이면 첫 글자 인식이 읽은 낱말 그대로 글자로 둔다.
        수식 검출이 그중 일부의 수만 수식으로 잡으면 '① 6개 … ④ $9$개 ⑤ $10$5개' 처럼 선지마다 꼴이 다르고
        단위 글자도 잘못 읽혔다. 선지 둘 이상이 이 꼴일 때만 (한 문제의 선지는 같은 꼴)."""
        spots = getattr(self, "_choice_spots", [])
        if len(spots) < 2:
            return
        found = []
        for k, m in spots:
            cy = (m[1] + m[3]) / 2
            w = min((w for w in ws if w["box"][1] < cy < w["box"][3] and 0 <= w["box"][0] - m[0] and w["box"][0] - m[2] < 1.2 * lh),
                    key=lambda w: w["box"][0], default=None)
            if w is not None and re.fullmatch(r"[-−]?\d+(?:\.\d+)?[가-힣]{1,3}", w["val"].strip()):
                found.append(w)
        if len(found) < 2:
            return
        for w in found:
            b = w["box"]
            inside = lambda t: b[0] <= (t[0] + t[2]) / 2 <= b[2] and b[1] <= (t[1] + t[3]) / 2 <= b[3]  # noqa: E731
            boxes[:] = [t for t in boxes if not inside(t)]
            items[:] = [it for it in items if not (inside(it["box"]) and str(it["val"]).strip() not in CHOICE_MARKS)]
            items.append({"box": list(b), "kind": "text", "val": w["val"].strip().replace("−", "-")})
            _dbg("unit_choice", w["val"])

    def _jamo_rest(self, boxes, items, mark_items, ws, lh):
        """<보기> 선지 값(ㄱ, ㄴ, ㄷ) 중 처음에 못 읽은 것: 처음에는 동그라미로 찾은 번호 뒤만 모양으로 읽는데,
        글자 인식·간격 짐작으로 나중에 찾은 번호 뒤의 'ㄱ, ㄴ' 은 수식(¬, τ)·글자(L, 2)로 읽혀 선지마다 꼴이 섞였다.
        선지 번호 자리를 모두 알게 된 지금 같은 방법으로 읽고, 그 자리의 수식 상자·글 조각을 바꾼다."""
        import marks
        spots = getattr(self, "_choice_spots", [])
        if len(spots) < 2:
            return
        done = [it["box"] for it in mark_items if it["kind"] == "text" and _JAMO_VAL.fullmatch(str(it["val"]))]
        fit = []
        for k, m in spots:  # 짐작한 번호 자리는 조금 어긋날 수 있음: 동그라미 잉크에 맞춤 (동그라미 끝을 값으로 읽지 않게)
            t = _mark_box(self._gray, m, lh, first_only=True)
            fit.append((k, [min(m[0], t[0]), m[1], max(m[2], t[2]), m[3]] if t and t[0] < m[2] and t[2] > m[0] else m))
        spots = fit
        # 같은 줄 다음 번호까지를 값 자리로 보도록 모든 번호 자리를 넘기고, 이미 읽은 선지는 결과에서 뺌
        got = _no_syllables(marks.read_jamo_choices(self._gray, [(m, CHOICE_MARKS[k]) for k, m in spots], lh), ws)
        for b, v in got:
            if any(_inter(b, d) > 0.3 * _area(b) for d in done):
                continue
            inside = lambda t: b[0] <= (t[0] + t[2]) / 2 <= b[2] and b[1] <= (t[1] + t[3]) / 2 <= b[3]  # noqa: E731
            boxes[:] = [t for t in boxes if not inside(t)]
            items[:] = [it for it in items if not (inside(it["box"]) and str(it["val"]).strip() not in CHOICE_MARKS)]
            items.append({"box": b, "kind": "text", "val": v})
            _dbg("jamo_rest", b, v)

    def _choice_math(self, img, items, choice_items, lh, maths=()):
        """선지 줄에서 번호(①~⑤) 바로 뒤 선지 값 자리의 글 조각 중 한글이 없는 것을 빼고 그 자리를 수식 상자로 돌려준다.
        선지 값은 거의 늘 수식(숫자·분수·근호)이고, 글자 OCR 은 분수를 '2|3' 처럼 한 줄로 읽어 틀리므로.
        한글이 든 선지(ㄱ, ㄴ / 참·거짓 같은 말)는 그대로 둠.
        번호는 동그라미로 찾은 것과 OCR 이 읽은 것을 쓰고, 못 찾은 번호 자리는 선지 번호들의 고른 간격으로 짐작
        (그 자리의 숫자 하나는 번호를 숫자로 읽은 것: 번호로 바꿈)."""
        for it in items:  # 글자 인식이 읽은 번호: 상자를 동그라미 잉크에 맞춤 (좁은 상자 밖 가장자리를 값으로 읽지 않게)
            if it["kind"] == "text" and str(it["val"]).strip() in CHOICE_MARKS:
                t = _mark_box(self._gray, it["box"], lh)
                if t and t[2] - t[0] <= 1.5 * (it["box"][2] - it["box"][0]) + 0.3 * lh:
                    it["box"] = [min(t[0], it["box"][0]), it["box"][1], max(t[2], it["box"][2]), it["box"][3]]
        known = [(CHOICE_MARKS.index(c["val"]), c["box"]) for c in choice_items] + \
            [(CHOICE_MARKS.index(str(it["val"]).strip()), it["box"]) for it in items
             if it["kind"] == "text" and str(it["val"]).strip() in CHOICE_MARKS]
        _dbg("choice_math", known)
        self._choice_spots = []  # 선지 번호 자리 [(번호 0~4, 상자)] (찾은 것 + 짐작한 것)
        if len(known) < 2:
            return []
        rows = []
        for k, b in sorted(known, key=lambda kb: kb[1][1]):
            my = (b[1] + b[3]) / 2
            r = next((r for r in rows if r["y0"] <= my <= r["y1"]), None)
            if r is None:
                r = {"y0": b[1], "y1": b[3], "m": {}}
                rows.append(r)
            r["m"].setdefault(k, b)
            r.setdefault("all", []).append(b)
        steps = [(r["m"][j][0] - r["m"][i][0]) / (j - i) for r in rows for i, j in zip(sorted(r["m"]), sorted(r["m"])[1:])]
        if not steps:
            return []
        d = float(np.median(steps))
        mw = float(np.median([b[2] - b[0] for _, b in known]))
        if d < 2 * lh:
            return []
        out = []
        # 줄 사이 경계: 이웃 선지 줄과의 가운데. 줄 간격이 좁은 시험지에서 위·아래 줄 값을 함께 가져가지 않게
        for r in rows:
            r["cy"] = float(np.median([(b[1] + b[3]) / 2 for b in r["all"]]))
        rows.sort(key=lambda r: r["cy"])
        for i, r in enumerate(rows):
            r["lo"] = (rows[i - 1]["cy"] + r["cy"]) / 2 if i else -1e9
            r["hi"] = (rows[i + 1]["cy"] + r["cy"]) / 2 if i + 1 < len(rows) else 1e9
        base = 0  # 줄마다 번호는 앞 줄에 이어서 (번호 글자는 나중에 fix_choice_runs 가 차례로 바로잡음)
        def n_marks(r):  # 줄에서 찾은 번호 수 (겹친 것은 하나로)
            xs = sorted(b[0] for b in r["all"])
            return sum(1 for i, x in enumerate(xs) if not i or x - xs[i - 1] > 0.6 * mw)
        for ri, r in enumerate(rows):
            # 아래 줄들에서 찾은 번호 수만큼은 남겨 둠: 이 줄 끝 번호 짐작은 그 안에서만
            # ('①②③ / ④⑤' 의 첫 줄 끝에 ④ 를 지어내면 다음 줄 번호가 모자라 값이 한데 묶임)
            reserve = sum(n_marks(o) for o in rows[ri + 1:])
            # 이 줄의 번호 자리: 찾은 동그라미(겹친 것은 하나로) + 그 사이·앞뒤의 못 찾은 자리를 고른 간격 d 로 짐작
            xs = []
            for b in sorted(r["all"], key=lambda b: b[0]):
                if not xs or b[0] - xs[-1][0][0] > 0.6 * mw:
                    xs.append((b, True))
            filled = []
            for i, (b, f) in enumerate(xs):
                if i:
                    p0 = filled[-1][0][0]
                    n = int(round((b[0] - p0) / d))
                    for j in range(1, n):
                        x = p0 + j * d
                        filled.append(([x, r["y0"], x + mw, r["y1"]], False))
                filled.append((b, f))
            while len(filled) < 5 - base - reserve and filled[-1][0][0] + d + mw <= img.width:
                x = filled[-1][0][0] + d
                filled.append(([x, r["y0"], x + mw, r["y1"]], False))
            spots = {base + i: v for i, v in enumerate(filled[:max(0, 5 - base)])}
            base += len(spots)
            order = sorted(spots.items(), key=lambda kv: kv[1][0][0])
            self._choice_spots += [(k, list(m)) for k, (m, _f) in order]
            for i, (k, (m, found)) in enumerate(order):
                nxt = order[i + 1][1][0][0] if i + 1 < len(order) else img.width
                take = []
                for it in list(items):
                    v = str(it["val"]).strip()
                    if it["kind"] != "text" or v in CHOICE_MARKS or HANGUL_RUN.search(v):
                        continue
                    t = it["box"]; cy = (t[1] + t[3]) / 2
                    if not max(m[1] - 0.6 * lh, r["lo"]) <= cy <= min(m[3] + 0.6 * lh, r["hi"]):
                        continue
                    if not found and abs(t[0] - m[0]) < 0.5 * mw and (
                            t[2] <= m[2] + 0.3 * mw or (v == str(k + 1) and t[2] - t[0] < 1.5 * mw)):
                        # 못 찾은 번호 자리에 딱 맞는 조각: 번호('④'→'4', '③'→'3)')를 읽은 것
                        items.remove(it)
                        items.append({"box": list(t), "kind": "text", "val": CHOICE_MARKS[k]})
                        found = True
                        continue
                    cx = (t[0] + t[2]) / 2
                    # 짐작한 번호 자리는 조금 어긋날 수 있어 번호 가운데부터 봄
                    if not ((m[2] - 0.2 * mw if found else m[0] + 0.5 * mw) <= cx < nxt - 0.2 * mw) or not re.search(r"[0-9A-Za-zπ√|/−-]", v):
                        continue
                    if any(_inter(t, b) > 0.3 * _area(t) for b in maths):  # 이미 수식 상자가 덮은 자리
                        continue
                    take.append(it)
                # 번호 바로 뒤에서 시작해 빈칸 없이 이어진 조각만
                take.sort(key=lambda it: it["box"][0])
                x, lim = m[2], 2.5 * lh
                for j, it in enumerate(take):
                    if it["box"][0] - x > lim:
                        take = take[:j]
                        break
                    x, lim = max(x, it["box"][2]), 1.2 * lh
                # 한 줄짜리 수 하나('12', '-3', '0.5')는 글로 둠: unify_choices 가 수식으로 바꿈 (수식 인식기는 '~ 2' 처럼 읽기도 함)
                if len(take) == 1 and re.fullmatch(r"[-−]?\d+(\.\d+)?", str(take[0]["val"]).strip()) \
                        and take[0]["box"][3] - take[0]["box"][1] < 1.3 * lh:
                    continue
                if not take:
                    # 값을 글자 인식이 아예 놓친 경우('③ 0' 의 0): 번호 뒤 ~ 다음 번호 앞에 아무것도 덮지 않은 잉크가 있으면 수식으로
                    if found:
                        ib = _ink_box(self._gray, [m[2] + 0.2 * mw, m[1] - 0.3 * lh, nxt - 0.3 * mw, m[3] + 0.3 * lh], pad=1)
                        if ib and ib[2] - ib[0] > 0.2 * mw and not any(
                                _inter(ib, it["box"]) > 0.2 * _area(ib) for it in items) and not any(
                                _inter(ib, b) > 0.2 * _area(ib) for b in maths):
                            ib = self._grow_rows(ib, max(m[1] - 0.8 * lh, r["lo"]), min(m[3] + 0.8 * lh, r["hi"]), lh)
                            h = ib[3] - ib[1]
                            out.append([max(0, ib[0] - 2), max(0, ib[1] - 0.1 * h), min(img.width, ib[2] + 2), min(img.height, ib[3] + 0.1 * h)])
                    continue
                for it in take:
                    items.remove(it)
                t = [min(it["box"][0] for it in take), min(it["box"][1] for it in take),
                     max(it["box"][2] for it in take), max(it["box"][3] for it in take)]
                if not found:  # 짐작한 번호 자리: 글 조각이 번호 동그라미까지 덮었으면 동그라미 뒤부터 (번호는 따로 넣음)
                    runs = _ink_runs(self._gray, [m[0] - 0.5 * mw, t[1], t[2], t[3]])
                    if runs and abs(runs[0][0] - m[0]) < 0.6 * mw and 0.6 * mw <= runs[0][1] - runs[0][0] <= 1.4 * mw \
                            and runs[0][1] < t[2] - 0.2 * mw:
                        a0, a1 = runs[0]
                        items.append({"box": [a0, m[1], a1, m[3]], "kind": "text", "val": CHOICE_MARKS[k]})
                        t[0] = max(t[0], a1 + 1)
                # 글자 상자가 분수의 한 줄만 덮는 일이 있어 위아래 잉크까지 (번호 줄 높이 ± 0.8줄 안)
                t = self._grow_rows(t, max(m[1] - 0.8 * lh, r["lo"]), min(m[3] + 0.8 * lh, r["hi"]), lh)
                h = t[3] - t[1]
                out.append([max(0, t[0] - 2), max(0, t[1] - 0.1 * h), min(img.width, t[2] + 2), min(img.height, t[3] + 0.1 * h)])
        return out

    def _trim_tall(self, img, b, cw, ws=()):
        """키 큰 수식(시그마, 분수 등) 끝에 한글이 걸쳐 있으면, 그 글자 높이의 띠만 보고 끝을 자른다.
        (_trim_edges 는 박스 전체 높이로 글자를 읽어서 키 큰 박스에서는 한글을 못 읽음)
        띠 = 박스 끝 바로 바깥 한 글자 폭 안에서 잉크가 있는 줄 범위."""
        if b[3] - b[1] <= 2.5 * cw:
            return b
        b = list(b); g = self._gray; H, W = g.shape
        y0, y1 = max(0, int(b[1])), min(H, int(b[3]))
        for side in (1, -1):
            e = int(b[2] if side == 1 else b[0])
            xa, xb = (e, min(W, int(e + 0.9 * cw))) if side == 1 else (max(0, int(e - 0.9 * cw)), e)
            if xb - xa < 0.5 * cw:
                continue
            ys = np.nonzero((g[y0:y1, xa:xb] < 160).any(axis=1))[0]
            if len(ys) == 0:
                continue
            # 가장 긴 이어진 줄 묶음 = 옆 글자
            runs, s = [], ys[0]
            for a, c in zip(ys, list(ys[1:]) + [None]):
                if c is None or c - a > 3:
                    runs.append((s, a)); s = c
            r0, r1 = max(runs, key=lambda r: r[1] - r[0])
            if not (0.6 * cw <= r1 - r0 + 1 <= 1.7 * cw):
                continue
            band = self._trim_edges(img, [b[0], y0 + r0 - 2, b[2], y0 + r1 + 3], cw, sides=(side,), rows=(y0, y1))
            if side == 1:
                b[2] = min(b[2], band[2])
            else:
                b[0] = max(b[0], band[0])
        return b

    def _korean_piece(self, img, b):
        """한글 자리에서 나눈 수식 박스 조각이 실은 한글 글(첫 OCR 이 놓침)이면 그 글, 아니면 None.
        스캔본에서 '값을 구하시오. [3점]' 전체를 수식으로 잡고 한글 일부만 OCR 된 경우"""
        t, sc = self._rec_one(img, b)
        t = t.strip()
        if sc < 0.8 or not t or not HANGUL_RUN.search(t):
            return None
        rest = re.sub(r"\[\s*\d+(?:\.\d+)?\s*점\s*\]|[가-힣\s.,?!()\[\]]", "", t)
        return t if not rest else None

    def _split_tall_at_hangul(self, b, ws, cw, gray):
        """키 큰 수식 박스(분수·지수 등) 가운데에 한글 낱말이 끼어 있으면("f(x)=(1/5)^x 이고 f(f(x))=3x")
        그 낱말 자리에서 나눈다. 수식 인식기는 한글을 못 읽어 쓰레기 기호가 됨.
        낱말 세로 띠의 위·아래가 비어 있을 때만 (분수 막대 등이 지나가면 수식 일부이므로 안 나눔)"""
        spans = sorted(sp for w in ws for sp in self._hangul_spans(w, cw)
                       if b[0] < (sp[0] + sp[1]) / 2 < b[2] and b[1] <= (sp[2] + sp[3]) / 2 <= b[3])
        H, W = gray.shape
        y0, y1 = max(0, int(b[1])), min(H, int(b[3]))
        out, x = [], b[0]
        for s0, s1, t0, t1 in spans:
            if s0 - b[0] < 0.5 * cw or b[2] - s1 < 0.5 * cw:  # 박스 끝에 붙은 글자는 _trim_edges 몫
                continue
            col = gray[y0:y1, max(0, int(s0)):min(W, int(s1))] < 160
            band = np.zeros(col.shape[0], bool)
            band[max(0, int(t0) - y0 - 2):max(0, int(t1) - y0 + 3)] = True
            if col[~band].sum() > 0.02 * col.size:
                continue
            if s0 - x > 0.3 * cw:
                t = _ink_box(gray, [x, b[1], s0, b[3]])
                if t:
                    out.append(t)
            x = max(x, s1)
        if not out:
            return [b]
        t = _ink_box(gray, [x, b[1], b[2], b[3]])
        return out + ([t] if t else [])

    def _split_cases(self, b, ws, cw, lh, gray):
        """여러 줄 수식(구간별 함수 등)의 조건 칸에 한글이 있으면 줄별로 나눈다.
        수식 인식기는 한글을 못 읽어 "(aₙ이 홀수인 경우)" 가 쓰레기 기호가 되므로,
        조건 칸을 줄마다 [수식 조각 / 한글] 로 나눠 따로 읽고 나중에 cases 수식 하나로 다시 합친다.
        결과: None(해당 없음) 또는 {"box", "left", "rows": [{"band": (y0, y1), "maths": [박스…]}], "cond": 박스}"""
        H, W = gray.shape
        inside = [w for w in ws if b[0] - cw <= (w["box"][0] + w["box"][2]) / 2
                  and b[1] <= (w["box"][1] + w["box"][3]) / 2 <= b[3]]
        hw = sorted((w for w in inside if HANGUL_RUN.search(w["val"]) and (w["box"][0] + w["box"][2]) / 2 <= b[2] + cw),
                    key=lambda w: w["box"][1] + w["box"][3])
        if sum(len(m.group(0)) for w in hw for m in HANGUL_RUN.finditer(w["val"])) < 2:
            return None
        groups = []
        for w in hw:  # 한글이 있는 줄끼리 묶음
            cy = (w["box"][1] + w["box"][3]) / 2
            if groups and cy - groups[-1]["cy"] < 0.6 * lh:
                groups[-1]["ws"].append(w)
            else:
                groups.append({"cy": cy, "ws": [w]})
        xs = []
        for g in groups:  # 조건의 시작 = 그 줄 첫 한글 앞에서 "(" 로 시작하는 낱말 중 가장 오른쪽 것
            y0 = min(w["box"][1] for w in g["ws"]); y1 = max(w["box"][3] for w in g["ws"])
            first = min(sp[0] for w in g["ws"] for sp in self._hangul_spans(w, cw))
            cands = [w["box"][0] for w in inside if y0 <= (w["box"][1] + w["box"][3]) / 2 <= y1
                     and w["val"].lstrip().startswith("(") and w["box"][0] <= first]
            if not cands:
                return None
            xs.append(max(cands))
        if max(xs) - min(xs) > 1.5 * cw:
            return None
        cx0 = int(min(xs) - 4)
        if cx0 - b[0] < 2 * cw:
            return None
        cx1 = b[2]
        for g in groups:  # 조건이 수식 칸 밖으로 이어지면(긴 조건) 이어진 낱말 끝까지
            y0 = min(w["box"][1] for w in g["ws"]); y1 = max(w["box"][3] for w in g["ws"])
            x = max(w["box"][2] for w in g["ws"])
            for w in sorted((w for w in inside if y0 <= (w["box"][1] + w["box"][3]) / 2 <= y1), key=lambda w: w["box"][0]):
                if w["box"][0] > x - cw and w["box"][0] - x < 1.5 * cw:
                    x = max(x, w["box"][2])
            cx1 = max(cx1, x + 2)
        cx1 = int(min(W, cx1))
        y0, y1 = max(0, int(b[1])), min(H, int(b[3]))
        ys = np.nonzero((gray[y0:y1, cx0:cx1] < 160).any(axis=1))[0]
        if len(ys) == 0:
            return None
        bands, st = [], ys[0]
        for a, c in zip(ys, list(ys[1:]) + [None]):  # 잉크가 있는 줄 묶음 (분수의 위아래처럼 좁은 틈은 한 줄)
            if c is None or c - a > 0.35 * cw:
                bands.append((y0 + st, y0 + a + 1)); st = c
        bands = [bd for bd in bands if bd[1] - bd[0] > 0.4 * cw]
        if len(bands) < 2 or any(not any(bd[0] <= g["cy"] <= bd[1] for bd in bands) for g in groups):
            return None
        rows = []
        for r0, r1 in bands:
            roww = [w for w in inside if cx0 <= (w["box"][0] + w["box"][2]) / 2 <= cx1
                    and r0 <= (w["box"][1] + w["box"][3]) / 2 <= r1]
            spans = sorted(sp for w in roww for sp in self._hangul_spans(w, cw))
            # 한글이 아닌 글자(수식 조각)가 있는 자리: 낱말에서 한글 부분을 뺀 나머지
            others = []
            for w in roww:
                rest = HANGUL_RUN.sub(" ", w["val"]).strip()
                if not rest:
                    continue
                x = w["box"][0]
                for h0, h1, *_ in sorted(self._hangul_spans(w, cw)) + [(w["box"][2], w["box"][2])]:
                    if h0 - x > 1:
                        others.append((x, h0))
                    x = max(x, h1)
            maths, x = [], cx0
            for s0, s1, *_ in spans + [(cx1, cx1)]:
                # 한글 사이 빈칸은 수식이 아님: 한글 아닌 글자가 실제로 있는 틈만 수식 조각으로
                if s0 - x > 0.3 * cw and any(min(o1, s0) - max(o0, x) > 2 for o0, o1 in others):
                    t = _ink_box(gray, [x, r0 - 2, s0, r1 + 2])
                    if t and t[2] - t[0] > 0.2 * cw:
                        maths.append([float(v) for v in t])
                x = max(x, s1)
            rows.append({"band": (r0, r1), "maths": maths})
        left = _ink_box(gray, [b[0], b[1], cx0 - 1, b[3]])
        if not left:
            return None
        return {"box": [b[0], b[1], max(b[2], cx1), b[3]], "left": [float(v) for v in left], "rows": rows,
                "cond": [cx0, y0, cx1, y1]}

    def _join_cases(self, img, comp, items, cw):
        """_split_cases 로 나눈 조각을 읽어 cases 수식 하나로 합친다. 줄 수가 안 맞으면 None"""
        boxes = [comp["left"]] + [m for r in comp["rows"] for m in r["maths"]]
        outs = [clean_latex(x) for x in self.mfr([img.crop(tuple(int(v) for v in bx)) for bx in boxes])]
        left = outs[0]
        m = re.search(r"\\begin\{cases\}(.*)\\end\{cases\}", left, re.S)
        if not m:
            return None
        vals = [re.sub(r"\s*&[\s{}]*$", "", v).strip() for v in re.split(r"\\\\", m.group(1)) if v.strip(" {}&")]
        if len(vals) != len(comp["rows"]):
            return None
        c = comp["cond"]; k = 1; lines = []
        for val, row in zip(vals, comp["rows"]):
            r0, r1 = row["band"]
            parts = [(bx[0], bx[2], "math", outs[k + i]) for i, bx in enumerate(row["maths"])]
            k += len(row["maths"])
            parts += [(it["box"][0], it["box"][2], "text", str(it["val"])) for it in items
                      if it["kind"] == "text" and c[0] - 2 <= (it["box"][0] + it["box"][2]) / 2 <= c[2] + cw
                      and r0 <= (it["box"][1] + it["box"][3]) / 2 <= r1]
            split = []
            for x0, x1, kind, v in parts:
                inner = sorted((a + e) / 2 for a, e, kd, _ in parts if kd == "math" and x0 < (a + e) / 2 < x1) \
                    if kind == "text" else []
                if not inner:
                    split.append((x0, x1, kind, v)); continue
                cuts = [0] + [round(len(v) * (c_ - x0) / (x1 - x0)) for c_ in inner] + [len(v)]
                xb = [x0] + inner + [x1]
                for i in range(len(cuts) - 1):
                    piece = v[cuts[i]:cuts[i + 1]].strip(" :.,·|;'")
                    if piece:
                        split.append((xb[i] + 0.01, xb[i + 1] - 0.01, "text", piece))
            parts = split
            segs, prev = [], None
            for x0, x1, kind, v in sorted(parts, key=lambda t: t[0]):
                v = v.strip()
                if kind == "math":  # 조각 끝에 묻어 나온 점 등 찌꺼기 제거
                    v = re.sub(r"^(?:\\cdot|[.~]|\\[,;:! ]|\s)+|(?:\\cdot|[.~]|\\[,;:! ]|\s)+$", "", v)
                else:
                    v = v.replace("\\", "").replace("{", "(").replace("}", ")")
                if not v:
                    continue
                if kind == "text" and prev and prev[0] == "text":
                    segs[-1] = ("text", segs[-1][1] + (" " if x0 - prev[1] > 0.25 * cw else "") + v)
                else:
                    segs.append((kind, v))
                prev = (kind, x1)
            if self.spacer is not None:
                try:
                    from spacing import respace_paragraph
                    segs = respace_paragraph(self.spacer, segs)
                except Exception:  # noqa: BLE001
                    pass
            segs = [(k, v.rstrip() if k == "text" and i + 1 < len(segs) and segs[i + 1][1].startswith(")") else v)
                    for i, (k, v) in enumerate(segs)]
            cond = " ".join(v if k == "math" else "\\text{" + v + "}" for k, v in segs if v)
            lines.append(val + " & " + cond.strip())
        return left[:m.start()] + "\\begin{cases} " + " \\\\ ".join(lines) + " \\end{cases}" + left[m.end():]

    def _ocr_choice_marks(self, img, ws, found, lh):
        """첫 글자 인식이 낱말 하나로 읽은 선지 번호(①~⑤) 중 동그라미 찾기가 놓친 것.
        모양 찾기는 글꼴(견본)에 따라 놓치는 일이 많은데, 번호를 모르면 수식 상자가 선지 여러 개(다음 줄까지)를
        한 상자로 묶고 두 번째 글자 인식에서도 번호가 빠져 선지가 뒤섞임. 잉크에 맞춘 자리로 넣는다."""
        gray = np.asarray(img.convert("L"))
        cand = []
        for w in ws:
            v = w["val"].strip()
            b = w["box"]
            if not v or v[0] not in CHOICE_MARKS or b[3] - b[1] > 1.5 * lh:
                continue
            t = _mark_box(gray, b, lh, first_only=len(v) > 1)
            if t is None:
                continue
            cand.append({"box": t, "kind": "text", "val": v[0], "ocr": True})
        # 같은 줄에 다른 번호가 있는 선지 줄만 (줄마다 번호 하나인 '1) ⑤' 정답표·긴 선지는 글자 인식이 그대로 읽음)
        allm = cand + [it for it in found if it["val"] in CHOICE_MARKS]
        def row_mates(o):
            cy = (o["box"][1] + o["box"][3]) / 2
            return sum(1 for m in allm if m["box"][1] <= cy <= m["box"][3] and _inter(m["box"], o["box"]) < 0.3 * _area(o["box"]))
        out = []
        for o in cand:
            if row_mates(o) >= 1 and not any(_inter(o["box"], it["box"]) > 0.3 * _area(o["box"]) for it in found + out):
                out.append(o)
        _dbg("ocr_marks", [(o["val"], [int(x) for x in o["box"]]) for o in out])
        return out

    def _marks(self, img, lh, ws=()):
        import marks
        g = np.asarray(img.convert("L"))
        rec = lambda b: self._rec_one(img, b)  # noqa: E731
        try:
            items = [{"box": b, "kind": "text", "val": ch} for b, ch in marks.keep_in_order(marks.find_circles(g, lh))]
            items += [{"box": b, "kind": "math", "val": "\\boxed{\\text{(%s)}}" % ch}
                      for b, ch in marks.find_boxes(g, lh, rec)]
        except Exception:  # noqa: BLE001  찾지 못해도 나머지는 진행
            return []
        try:
            items += self._ocr_choice_marks(img, ws, items, lh)
        except Exception:  # noqa: BLE001
            pass
        # <보기> 문제: 보기 ①~⑤ 의 값(ㄱ, ㄴ, ㄷ)을 모양으로 읽음
        ch = [(it["box"], it["val"]) for it in items if it["val"] in CHOICE_MARKS]
        self._jamo_choices = False
        if re.search(r"보\s*기", "".join(w["val"] for w in ws)):
            try:
                if ch:
                    got = _no_syllables(marks.read_jamo_choices(g, ch, lh), ws)
                    items += [{"box": b, "kind": "text", "val": v} for b, v in got]
                    self._jamo_choices = bool(got)
                top = min(o["box"][1] for o in ws)
                for w in ws:  # 보기 안의 줄머리 ㄱ. ㄴ. ㄷ. (첫 줄의 문제 번호 '7.' 은 제외)
                    if not JAMO_HEAD.match(w["val"]) or not _leftmost(w, ws) or w["box"][1] < top + 0.5 * lh:
                        continue
                    # 선지 줄의 값('④ ㄴ, ㄷ' 의 'ㄴ,')은 보기 줄머리가 아님 (번호 동그라미를 지운 뒤라 줄 맨 왼쪽처럼 보임)
                    if any(min(w["box"][3], b[3]) - max(w["box"][1], b[1]) > 0.5 * (w["box"][3] - w["box"][1]) for b, _ in ch):
                        continue
                    r = marks.read_jamo_label(g, w["box"], lh)
                    if r:
                        items.append({"box": r[0], "kind": "text", "val": r[1]})
            except Exception:  # noqa: BLE001
                pass
        return items

    # ------------------------------------------------------------ 전체
    def __call__(self, img: Image.Image, figures: bool = True, letters=None, regions=None, progress=None):
        """letters: (굵게, 기울임) 이면 지문 속 대문자(점 이름 등)를 모두 수식으로, 그 글꼴로 통일. None 이면 그대로.
        regions: 사용자가 정한 영역 [{"box": [x0, y0, x1, y1] (img 픽셀), "kind": "math"|"text"|"image"}].
          image 는 그대로 그림으로, math 는 수식 인식기로만, text 는 글자 인식으로만 읽고 나머지는 자동.
        읽은 뒤 self.last_regions 에 자동으로 나눈 수식·그림 영역(img 픽셀)을 남긴다 (확인 창에 보여 줌).
          아무 영역에도 안 든 잉크(읽지 않은 곳)는 kind "unread", 글로 읽은 낱말 자리는 kind "words" 로 함께 남긴다
          (확인 창의 'AI 영역 보기'용. 영역 나누기 창에서는 쓰지 않음).
        progress(비율 0~1, 글): 진행 상황 알림 (확인 창의 '다시 읽는 중' 표시용, 없으면 안 알림)."""
        say = progress or (lambda f, t: None)
        say(0.02, "글자 위치 찾는 중")
        img = img.convert("RGB")
        src = img
        self.notes = []  # 이번 인식에서 의심스러운 일 (PDF 변환 확인 창에 표시)
        s = max(1.0, self.scale_to / img.width)
        if s > 1:
            img = img.resize((round(img.width * s), round(img.height * s)), Image.LANCZOS)
        t0 = time.time()
        ureg = [{"box": [v * s for v in r["box"]], "kind": r["kind"]} for r in (regions or [])]
        u_math = [r["box"] for r in ureg if r["kind"] == "math"]
        u_text = [r["box"] for r in ureg if r["kind"] == "text"]
        u_img = [r["box"] for r in ureg if r["kind"] == "image"]
        ws = self._words(img)
        user_figs = []
        if u_img:  # 사용자가 정한 그림 영역: 그대로 잘라 그림으로, 그 자리는 하얗게 지워 인식에서 뺌
            u_img = [_clear_of_words(b, ws) for b in u_img]
            img = img.copy(); d = ImageDraw.Draw(img)
            for b in u_img:
                d.rectangle(b, fill="white")
                user_figs.append({"box": list(b), "kind": "image",
                                  "val": Figure(src.crop(tuple(int(round(v / s)) for v in b)), "image", s)})
            ws = [w for w in ws if not _center_in(w["box"], u_img)]
        # 그림·그래프·표: 원본에서 잘라 그림으로 넣고, 그 자리는 하얗게 지워 글자·수식 인식에서 뺀다
        fig_items = []
        if figures and self.figures is not None:
            say(0.15, "그림 찾는 중")
            from figures import crop_figure, ink_box, trim_text
            try:
                hs0 = sorted(w["box"][3] - w["box"][1] for w in ws if HANGUL_RUN.search(w["val"]))
                lh0 = hs0[len(hs0) // 2] if hs0 else 30
                figs = self.figures(img)
                circ = []
                if figs:  # 선지 번호 ①~⑤ (OCR 은 동그라미 숫자를 못 읽는 일이 많음): 그림 상자가 선지 줄을 품으면 잘라 냄
                    import marks
                    try:
                        circ = [{"box": b, "val": ch} for b, ch in marks.find_circles(np.asarray(img.convert("L")), lh0)
                                if ch in CHOICE_MARKS]
                    except Exception:  # noqa: BLE001
                        circ = []
                figs = trim_text(figs, ws + circ, lh0)
                figs = [dict(f, box=ink_box(img, f["box"])) for f in figs]  # 지우는 곳도 실제 그림까지만
                figs = [f for f in figs if not _overlaps(f["box"], u_math + u_text + u_img)]  # 사용자 영역이 먼저
            except Exception:  # noqa: BLE001  그림 찾기가 실패해도 글자·수식은 읽음
                figs = []
            if figs:
                img = img.copy(); d = ImageDraw.Draw(img)
                for f in figs:
                    b = f["box"]
                    d.rectangle([b[0] - 2, b[1] - 2, b[2] + 2, b[3] + 2], fill="white")
                    pic = crop_figure(src, [v / s for v in b])
                    fig_items.append({"box": b, "kind": "image", "val": Figure(pic, f["kind"], s)})
                inside = lambda w: any(f["box"][0] <= (w["box"][0] + w["box"][2]) / 2 <= f["box"][2]  # noqa: E731
                                       and f["box"][1] <= (w["box"][1] + w["box"][3]) / 2 <= f["box"][3] for f in figs)
                ws = [w for w in ws if not inside(w)]
        fig_items = user_figs + fig_items
        hs = sorted(w["box"][3] - w["box"][1] for w in ws if HANGUL_RUN.search(w["val"]))
        lh = hs[len(hs) // 2] if hs else 30
        cws = sorted((w["box"][2] - w["box"][0]) / len(w["val"]) for w in ws
                     if HANGUL_RUN.fullmatch(w["val"]) and len(w["val"]) >= 2)
        cw = cws[len(cws) // 2] if cws else 0.75 * lh
        self.last_em = cw / s if cws else None  # 원본 그림 기준 한글 한 글자 폭 (PDF 변환에서 글자 크기 추정)
        for f in fig_items:  # 그림 크기를 본문 글자 크기에 맞추려고 원본 기준 글자 폭(1em)을 기록
            f["val"].em = cw / s

        # 원문자(㉠, ㉮)와 네모 칸 (가): 찾아서 기록하고 가림
        mark_items = self._marks(img, lh, ws)
        # 보기 번호 ①~⑤ 는 수식 검출 그림에서는 남겨 둔다: 지우면 빈칸으로 띄엄띄엄 늘어선 보기 줄 전체를
        # 수식 검출이 표(array) 하나로 잡아 버림. 글자 OCR 그림에서만 가린다.
        choice_items = [it for it in mark_items if it["val"] in CHOICE_MARKS]
        if mark_items:
            img = img.copy(); d = ImageDraw.Draw(img)
            for it in mark_items:
                if it["val"] not in CHOICE_MARKS:
                    d.rectangle(it["box"], fill="white")
            ws = [w for w in ws if not any(_inter(w["box"], it["box"]) > 0.5 * _area(w["box"]) for it in mark_items)]
        say(0.3, "수식 위치 찾는 중")
        fboxes = _split_at_rules(self._formulas(img), np.asarray(img.convert("L")), lh)
        if mark_items:
            # 수식 박스가 네모 칸 (가)·원문자를 품으면 그 자리에서 나눔. 안 나누면 "3 × [빈칸] ……" 이 수식 하나가 되고
            # 네모 칸이 그 뒤에 붙어 순서가 바뀜. 여러 줄 수식(cases 등)은 보기 번호만 나눔
            gray = np.asarray(img.convert("L"))
            cut = []
            for b in fboxes:
                marks_in = mark_items if b[3] - b[1] <= 2.2 * lh else choice_items
                parts = _cut_marks(b, marks_in)
                if len(parts) == 1 and parts[0] == list(b):  # 동그라미를 품지 않은 박스는 그대로 (여백도 그대로)
                    cut.append(b)
                else:
                    cut += [t for t in (_ink_box(gray, p) for p in parts) if t]
            fboxes = cut
        if u_math or u_text:  # 사용자가 수식/글로 정한 곳과 겹치는 자동 수식 영역은 버림
            fboxes = [b for b in fboxes if not _overlaps(b, u_math + u_text)]

        boxes = []
        korean = []  # 한글 낱말 자리에서 나눈 수식 박스 조각 중 실은 한글 글자인 것 (첫 OCR 이 놓친 글자)
        comps = []  # 조건 칸에 한글이 있는 여러 줄 수식: 줄별로 나눠 읽고 나중에 합침
        gray0 = np.asarray(img.convert("L"))
        for b in fboxes:
            h = b[3] - b[1]
            if h > 2.2 * lh:  # 여러 줄짜리 수식(cases, 큰 시그마 등)은 그대로
                try:
                    comp = self._split_cases(b, ws, cw, lh, gray0)
                except Exception:  # noqa: BLE001
                    comp = None
                if comp:
                    comps.append(comp)
                else:
                    boxes += self._split_tall_at_hangul(b, ws, cw, gray0)
                continue
            # 한글 자리가 박스와 반 글자 넘게 겹치면 (가운데가 박스 밖이어도: 박스 끝에 걸친 '이다.')
            spans = sorted(sp for w in ws for sp in self._hangul_spans(w, cw, punct=True)
                           if b[1] <= (sp[2] + sp[3]) / 2 <= b[3] and (
                               b[0] <= (sp[0] + sp[1]) / 2 <= b[2]
                               or (min(b[2], sp[1]) - max(b[0], sp[0]) >= 0.5 * cw
                                   and ((sp[5] and sp[1] > b[2]) or (sp[4] and sp[0] < b[0])))
                               # 낱말 가운데 한글: 끝 문장부호를 빼고 본 가운데 ('σ>0이다.Z가' 의 '.' 때문에 밀리지 않게)
                               or (not (sp[4] or sp[5]) and b[0] <= _hangul_mid(sp) <= b[2])))
            if spans:
                runs = _ink_runs(gray0, b)
                fitted = []
                for sp in spans:
                    f, ok = self._fit_span(img, sp, runs, cw)
                    # 가운데가 박스 밖인 한글 자리는 잘라 읽어 한글임이 확인됐고 박스를 반 넘게 덮지 않을 때만
                    # (분수 ½ 를 '늘' 로 읽은 '늘일', 'b에대하여' 의 b 까지 덮는 짐작은 버림)
                    if not b[0] <= (sp[0] + sp[1]) / 2 <= b[2] and (
                            (not ok and (sp[4] or sp[5])) or min(b[2], f[1]) - max(b[0], f[0]) > 0.5 * (b[2] - b[0])):
                        continue
                    fitted.append(f)
                spans = sorted(fitted)
            x = b[0]
            for s0, s1, *_ in spans + [(b[2], b[2])]:
                if s0 - x > 0.3 * h and (not spans or _ink_box(gray0, [x, b[1], s0, b[3]])):
                    piece = [x, b[1], s0, b[3]]
                    t = self._korean_piece(img, piece) if spans else None
                    if t:
                        korean.append((piece, t))
                    else:
                        boxes.append(piece)
                x = max(x, s1)
        self._gray = np.asarray(img.convert("L"))
        self._trimmed = list(korean)  # 수식 박스 끝에서 잘라 낸 한글 글자 (자리, 글자)
        boxes = [self._trim_tall(img, self._trim_edges(img, b, cw), cw, ws) for b in boxes]
        boxes = [b for b in boxes if b[2] - b[0] > 4]
        forced = [list(b) for b in u_math]
        boxes += forced
        for comp in comps:
            for row in comp["rows"]:
                row["maths"] = [t for t in (self._trim_edges(img, m, cw) for m in row["maths"]) if t[2] - t[0] > 4]
        comp_boxes = [bx for comp in comps for bx in [comp["left"]] + [m for r in comp["rows"] for m in r["maths"]]]
        t1 = time.time()

        say(0.45, "글자 읽는 중")
        masked = img.copy(); d = ImageDraw.Draw(masked)
        # 글자 인식으로 찾은 번호는 가리지 않음 (가리면 글자 인식 묶음이 달라져 먼 곳 글자까지 바뀜). 대신 겹친 낱말에서 뺌
        for b in boxes + comp_boxes + [it["box"] for it in choice_items if not it.get("ocr")]:
            d.rectangle(b, fill="white")
        items = [{"box": w["box"], "kind": "text", "val": w["val"]} for w in self._words(masked, text_pass=True)]
        items = _drop_marks(items, [it for it in choice_items if it.get("ocr")])
        # 수식 검출이 놓친 근호 수식('9√77' = 9√7/7 분수를 글자로 읽음): 그 자리를 수식 인식으로 다시 읽음
        # 수식 검출이 놓친 세로 분수(5/4 를 '15|4' 처럼 두 줄을 한 단어로 읽음): 글자 줄보다 훨씬 키 큰 숫자 단어도 다시 읽음
        for it in [it for it in items if not HANGUL_RUN.search(it["val"]) and not _center_in(it["box"], u_text) and (
                _MISSED_ROOT.search(it["val"]) or (it["box"][3] - it["box"][1] >= 1.3 * lh
                                                   and re.fullmatch(r"[-0-9a-zA-Z|/+.]{2,}", it["val"]) and re.search(r"\d", it["val"])))]:
            t = list(it["box"]); h = t[3] - t[1]
            items.remove(it)
            for u in [u for u in items if re.fullmatch(r"[0-9a-z]{1,3}", u["val"])  # 바로 아래 분모
                      and t[0] <= (u["box"][0] + u["box"][2]) / 2 <= t[2] and abs(u["box"][1] - t[3]) < 0.5 * h]:
                t = [min(t[0], u["box"][0]), t[1], max(t[2], u["box"][2]), max(t[3], u["box"][3])]
                items.remove(u)
            py = 0.1 * h
            boxes.append([max(0, t[0] - 2), max(0, t[1] - py), min(img.width, t[2] + 2), min(img.height, t[3] + py)])
        # 수식 검출이 놓친 화살표·윗줄 얹힌 영문 (|AX→| 를 글자로 '|AX' 라 읽음): 그 자리를 수식으로 다시 읽음
        try:
            boxes += self._overbar_words(img, items, cw, lh)
        except Exception:  # noqa: BLE001
            pass
        # 선지 줄(①~⑤ 가 둘 이상인 줄)의 선지 값은 수식 우선: 한글이 없는 글 조각('2|3π', '−π', '1|4')은 수식으로 다시 읽음
        boxes += self._choice_math(img, items, choice_items, lh, boxes + comp_boxes)
        # '6개' 처럼 수에 한글 단위가 붙은 선지 값은 첫 글자 인식대로 글자로 (일부만 수가 수식으로 읽혀 꼴이 섞이지 않게)
        try:
            self._unit_choices(boxes, items, ws, lh)
        except Exception:  # noqa: BLE001
            pass
        # <보기> 선지(ㄱ, ㄴ)를 일부만 모양으로 읽었으면 나머지 선지도 같은 방법으로 (나중에 찾은 번호 뒤의 값)
        if getattr(self, "_jamo_choices", False):
            try:
                self._jamo_rest(boxes, items, mark_items, ws, lh)
            except Exception:  # noqa: BLE001  못 읽어도 나머지는 그대로
                pass
        # 잘라 낸 글자가 혼자 떨어져 있으면(줄 끝의 '이' 등) 글자 검출이 놓치는 일이 있다: 그 자리를 덮는 글자가 없으면 넣어 줌
        for g, ch in self._trimmed:
            gw = g[2] - g[0]
            def covers(it):
                t = it["box"]
                if min(t[3], g[3]) - max(t[1], g[1]) < 0.4 * min(t[3] - t[1], g[3] - g[1]):
                    return False
                if min(t[2], g[2]) - max(t[0], g[0]) > 0.3 * gw:
                    return True
                # 살짝 떨어져 있어도 같은 글자로 시작/끝나는 옆 글자 덩어리면 이미 읽힌 것
                v = str(it["val"]).strip()
                return bool(v) and ((v[0] == ch and 0 <= t[0] - g[0] < 1.2 * gw) or (v[-1] == ch and 0 <= g[2] - t[2] < 1.2 * gw))
            if not any(covers(it) for it in items):
                items.append({"box": g, "kind": "text", "val": ch})
        items += mark_items
        t2 = time.time()
        crops = [img.crop(tuple(int(v) for v in b)) for b in boxes]
        latexes = []
        for i in range(0, len(crops), 4):  # 4개씩 (인식기 안의 묶음과 같음): 진행 상황을 알리려고 나눠 부름
            say(0.55 + 0.4 * i / len(crops), f"수식 읽는 중 ({i + 1}/{len(crops)})")
            latexes += self.mfr(crops[i:i + 4])
        for b, crop, latex in zip(boxes, crops, latexes):
            self._emit_math(img, b, crop, latex, cw, lh, forced, items)
        for comp in comps:
            b = comp["box"]
            try:
                latex = self._join_cases(img, comp, items, cw)
            except Exception:  # noqa: BLE001
                latex = None
            # 조건 칸에서 글자로 읽힌 것은 수식 안으로 들어갔으므로(또는 통째로 다시 읽으므로) 뺀다
            items = [it for it in items if not (it["kind"] == "text"
                     and b[0] <= (it["box"][0] + it["box"][2]) / 2 <= b[2] + cw
                     and b[1] <= (it["box"][1] + it["box"][3]) / 2 <= b[3])]
            if latex is None:  # 줄 수가 안 맞는 등: 예전처럼 통째로 읽음
                latex = clean_latex(self.mfr([img.crop(tuple(int(v) for v in b))])[0])
            items.append({"box": b, "kind": "math", "val": latex})
        say(0.96, "빠진 곳 다시 읽는 중")
        try:
            self._fix_unread(img, items, [f["box"] for f in fig_items] + [it["box"] for it in choice_items] + u_text + u_math,
                             cw, lh, forced)
        except Exception:  # noqa: BLE001  다시 읽기가 실패해도 결과는 그대로
            pass
        self.timing = (t1 - t0, t2 - t1, time.time() - t2)
        say(0.97, "마무리하는 중")
        # 읽지 않은 곳: 수식·글·그림 어느 영역에도 안 든 잉크 (수식 상자가 짧아 빠진 부호, 놓친 글자 등)
        try:
            unread = unread_ink(np.asarray(img.convert("L")), [it["box"] for it in items] + [f["box"] for f in fig_items]
                                + [it["box"] for it in choice_items] + u_text + u_math, lh)
        except Exception:  # noqa: BLE001  점검이 실패해도 결과는 그대로
            unread = []
        if unread:
            self.notes.append(f"읽지 않은 곳 {len(unread)}군데")
        self.last_regions = [{"box": [float(v) / s for v in it["box"]], "kind": "math"} for it in items if it["kind"] == "math"] + \
            [{"box": [float(v) / s for v in f["box"]], "kind": "image"} for f in fig_items] + \
            [{"box": [float(v) / s for v in r["box"]], "kind": "text"} for r in ureg if r["kind"] == "text"] + \
            [{"box": [float(v) / s for v in b], "kind": "unread"} for b in unread] + \
            [{"box": [float(v) / s for v in it["box"]], "kind": "words"} for it in items if it["kind"] == "text"]

        lines = [(cy, unify_choices(single_letters(o_after_math(zero_to_o(fix_choices(segs))))))
                 for cy, segs in merge_lines(items, with_y=True)]
        # 상자 테두리 같은 긴 가로줄 위·아래 줄은 한 문단으로 잇지 않음 ("(나) …" 와 상자 밖 다음 줄)
        lines += [(y, [("rule", "")]) for y in _rule_rows(self._gray, img.width)]
        # 조건 상자(네모 테두리): 상자 안 문단 앞뒤에 [("box", "begin")], [("box", "end")] 문단을 넣음 (한글에서 문단 테두리로 그림)
        try:
            lines += self._box_marks(items, fig_items, lh)
        except Exception:  # noqa: BLE001  상자를 못 찾아도 글은 그대로
            pass
        lines = insert_figures(lines, fig_items)
        paras = fix_choice_runs(fix_condition_labels(to_paragraphs(lines)))
        paras = [_attach_scripts([(k, _fix_words(v) if k == "text" else v) for k, v in p]) for p in paras]
        if self.spacer is not None:
            from spacing import respace_paragraph
            # 문맥은 바로 앞 '내용' 문단 (조건 상자 시작·끝 표시는 건너뜀)
            prev = [next((q for q in reversed(paras[:i]) if not is_box(q)), None) for i in range(len(paras))]
            paras = [p if is_box(p) else respace_paragraph(self.spacer, p, after_math=bool(prev[i]) and prev[i][-1][0] == "math")
                     for i, p in enumerate(paras)]
        if letters is not None:
            paras = [p if is_box(p) else unify_letters(p, *letters) for p in paras]
        return [p if is_box(p) else space_choices(_split_commas(p)) for p in paras]

    def _emit_math(self, img, b, crop, latex, cw, lh, forced, items):
        """수식 상자 하나의 인식 결과를 정리해 items 에 넣는다 (끝 글자 '이/인', 지어낸 수식 → 글자 등)"""
        latex, tail = split_tail(clean_latex(latex))
        latex = _array_to_frac(latex, np.asarray(crop.convert("L")), cw)
        if _hallucinated(latex, b[2] - b[0], cw) and list(b) not in forced:
            # 수식 인식기가 지어낸 결과(같은 조각 반복, \newcommand·\put 같은 수식 밖 명령): 글자 인식으로 대신 읽음
            t, sc = self._rec_one(img, b)
            self.notes.append("지어낸 수식을 글자로 바꿈")
            if t.strip() and sc > 0.6:
                items.append({"box": list(b), "kind": "text", "val": t.strip(), "src": tuple(b)})
            return
        if b[2] - b[0] < 1.2 * cw and re.search(r"\\frac\s*\{\s*\}|\\frac\s*\{[^{}]*\}\s*\{\s*\}", latex):
            return  # 한 글자 폭 조각을 빈 분수로 읽음: 옆 한글 글자의 부스러기
        if not tail:  # "…… ⊙": 점선 뒤 동그라미 기호는 원문자 (원문자 검출이 놓친 경우)
            try:
                from formula_marks import split_circle_tail
                latex, tail = split_circle_tail(latex, np.asarray(crop.convert("L")), lh)
            except Exception:  # noqa: BLE001
                pass
        if not tail:  # 수식 끝의 " O" 는 '이/인' 인 경우가 많음: 끝부분을 글자 OCR 로 다시 읽어 봄
            mo = _TAIL_O.match(latex)
            if mo:
                t, sc = self._rec_one(img, [max(b[0], b[2] - 1.3 * cw), b[1], b[2], b[3]])
                if sc > 0.6 and t and HANGUL_RUN.fullmatch(t):
                    latex, tail = mo.group(1), t
        if tail and tail.strip() == "이":  # '이' 인지 '인' 인지 끝부분을 다시 읽어 봄
            t, sc = self._rec_one(img, [max(b[0], b[2] - 1.3 * cw), b[1], b[2], b[3]])
            if sc > 0.7 and t in ("인", "이고", "이며", "이다", "이면"):
                tail = t
        segs = split_i(latex) if latex.strip() else []
        if tail:
            segs.append(("text", tail.strip() if not segs else tail))
        for i, (k, v) in enumerate(segs):  # 수식 오른쪽 끝 바로 뒤에 글자로 둔다 (x 를 조금씩 밀어 순서 유지)
            items.append({"box": [b[0] + 0.01 * i, b[1], b[2], b[3]], "kind": k, "val": v, "src": tuple(b)})

    def _fix_unread(self, img, items, covered, cw, lh, forced):
        """읽지 않은 곳(어느 영역에도 안 든 잉크)을 원인별로 다시 읽는다. 모양·위치만 본다.
        1) 글자 줄 높이의 덩어리: 그 자리(옆의 빈 잉크까지)를 글자 인식 → 한글 1~3자면 글로 넣음 (줄 끝 '는', '이' 등)
        2) 수식 상자 바로 옆(0.6글자 이내, 같은 줄): 수식 상자를 넓혀 다시 읽음 (앞 마이너스·등호, 뒤쪽 꼬리).
           세로 막대 하나는 'ㅣ'(이) 일 수 있어 넓히지 않음
        3) 글자보다 키 큰 덩어리가 혼자 있으면(놓친 분수 선지 등) 수식으로 읽음
        넓혀 읽은 결과가 지어낸 수식이거나 원래보다 짧으면 그대로 둠. 결과: 고친 곳 수"""
        gray = np.asarray(img.convert("L"))
        blobs = unread_ink(gray, [it["box"] for it in items] + covered, lh)
        fixed = 0
        for b in blobs:
            bw, bh = b[2] - b[0], b[3] - b[1]
            cy = (b[1] + b[3]) / 2
            if bh > 2.5 * lh or bw > 3 * cw:  # 글자·부호보다 큰 잉크(놓친 그림의 선 등)는 다시 읽지 않음 (⚠ 로만 알림)
                continue
            same_line = [it for it in items if min(it["box"][3], b[3]) - max(it["box"][1], b[1]) > 0.3 * min(bh, it["box"][3] - it["box"][1])]
            # 1) 글자: 좌우로 다른 영역에 닿을 때까지(최대 1.2글자 / 0.5글자) 넓힌 자리
            if bh <= 1.3 * lh:
                x0 = max([b[0] - 1.2 * cw] + [it["box"][2] + 1 for it in same_line if it["box"][2] <= b[0] + 1])
                x1 = min([b[2] + 0.5 * cw] + [it["box"][0] - 1 for it in same_line if it["box"][0] >= b[2] - 1])
                r = [x0, min(b[1], cy - 0.6 * lh), x1, max(b[3], cy + 0.6 * lh)]
                r = [r[0], max(0, r[1]), r[2], min(img.height, r[3])]
                rt = _ink_box(gray, r)  # 넓힌 자리도 잉크에 딱 맞게 (여백이 크면 한 글자를 잘 못 읽음)
                for q in [[b[0] - 1, b[1] - 1, b[2] + 1, b[3] + 1]] + ([rt] if rt and r[2] - r[0] > 0.3 * cw else []):
                    t, sc = self._rec_one(img, q)
                    t = t.strip()
                    _dbg("text", [round(v) for v in b], [round(v) for v in q], t, sc)
                    if sc >= 0.7 and t and HANGUL_RUN.fullmatch(t) and len(t) <= 3:
                        break
                    if sc >= 0.7 and t and t in CHOICE_MARKS:  # 선지 번호 동그라미: 다시 읽을 것 없음
                        break
                else:
                    t = None
                if t and t in CHOICE_MARKS:
                    continue
                if t:
                    items[:] = [it for it in items if not (it["kind"] == "text" and _center_in(it["box"], [q]))]
                    items.append({"box": list(q), "kind": "text", "val": t})
                    fixed += 1
                    continue
            # 2) 바로 옆 수식 상자 넓히기
            near = None
            for it in same_line:
                if it["kind"] != "math" or "src" not in it:
                    continue
                m = it["src"]
                if not (m[1] - 0.3 * lh <= cy <= m[3] + 0.3 * lh):
                    continue
                left_gap, right_gap = m[0] - b[2], b[0] - m[2]
                if bw < 0.25 * cw and bh > 0.6 * lh:  # 세로 막대 하나: 'ㅣ'(이) 일 수 있어 넓히지 않음
                    break
                if -2 <= left_gap <= 0.6 * cw or -bw <= right_gap <= 0.6 * cw:
                    near = m
                    break
            if near is not None and list(near) not in forced:
                nb = [min(near[0], b[0] - 2), min(near[1], b[1] - 2), max(near[2], b[2] + 2), max(near[3], b[3] + 2)]
                crop = img.crop(tuple(int(v) for v in nb))
                latex = self.mfr([crop])[0]
                old = " ".join(it["val"] for it in items if it.get("src") == near and it["kind"] == "math")
                _dbg("math", [round(v) for v in b], old, "->", latex)
                ntok = lambda v: len([t for t in re.findall(r"\\[A-Za-z]+|\\.|[^\s{}\\]", v)  # noqa: E731
                                      if t not in ("\\,", "\\;", "\\!", "\\ ", "\\:", "\\quad", "\\qquad", "~")])
                if not _hallucinated(clean_latex(latex), nb[2] - nb[0], cw) and ntok(clean_latex(latex)) > ntok(old) \
                        and "textcircled" not in latex:
                    items[:] = [it for it in items if it.get("src") != near and not (it["kind"] == "text" and _center_in(it["box"], [nb]))]
                    self._emit_math(img, nb, crop, latex, cw, lh, forced, items)
                    fixed += 1
                continue
            # 3) 혼자 있는 키 큰 덩어리 (놓친 분수)
            if near is None and bh >= 1.3 * lh and bw >= 0.4 * cw:
                nb = [b[0] - 2, b[1] - 2, b[2] + 2, b[3] + 2]
                crop = img.crop(tuple(int(v) for v in nb))
                latex = clean_latex(self.mfr([crop])[0])
                if latex.strip() and not _hallucinated(latex, nb[2] - nb[0], cw):
                    self._emit_math(img, nb, crop, latex, cw, lh, forced, items)
                    fixed += 1
        return fixed

    def _box_marks(self, items, fig_items, lh):
        """조건 상자: 글·수식이 들어 있고, 글 폭의 대부분을 차지하고, 그림과 겹치지 않는 네모 테두리.
        결과: 상자 시작·끝 표시 줄 [(y, [("box", "begin")]), (y, [("box", "end")])]"""
        if not items:
            return []
        xs0 = min(it["box"][0] for it in items); xs1 = max(it["box"][2] for it in items)
        out = []
        for x0, y0, x1, y1, label in find_boxes(self._gray, lh):
            b = [x0, y0, x1, y1]
            if x1 - x0 < 0.6 * (xs1 - xs0) or any(_inter(f["box"], b) > 0.2 * _area(f["box"]) for f in fig_items):
                continue
            if not any(_center_in(it["box"], [b]) for it in items):
                continue
            top = y0 - (0.6 * lh if label else 0)  # 〈보기〉 상자: 위 줄에 걸친 '〈보기〉' 글자도 상자 안으로
            out += [(top - 0.01, [("box", "begin")]), (y1 + 0.01, [("box", "end")])]
        return out


_MISSED_ROOT = re.compile(r"√|\dV\d")


def _dbg(*a):
    import os
    if os.environ.get("FIXDBG"):
        print("[fix]", *a)


def unread_ink(gray, covered, lh, th=160, pad=2):
    """어느 영역(covered 상자들)에도 안 든 잉크 덩어리 → 가까운 것끼리 묶은 상자 목록 (gray 픽셀).
    결과를 바꾸지 않고 '확인할 곳'만 알려 주는 점검. 모양만 본다:
    - 아주 작은 점(쉼표·마침표·점선), 긴 직선(밑줄·상자 테두리 한 변), 네모 테두리는 뺌
    - 동그라미(선지 번호 ①~⑤ 등. 번호는 나중에 채워 넣음)와 그 안의 조각은 뺌"""
    import cv2
    ink = (gray < th).astype(np.uint8)
    H, W = ink.shape
    cov = np.zeros((H, W), bool)
    for b in covered:
        x0, y0, x1, y1 = (int(round(v)) for v in b)
        cov[max(0, y0 - pad):max(0, y1 + pad + 1), max(0, x0 - pad):max(0, x1 + pad + 1)] = True
    n, lab, st, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    if n <= 1:
        return []
    unc = np.bincount(lab[(ink > 0) & ~cov], minlength=n)
    def ring(x0, y0, x1, y1, m=None):
        """동그라미(선지 번호 ①~⑤ 등): 한 글자 크기, 가로세로 비슷, 잉크 대부분이 둘레(원)에 있음.
        안의 숫자가 붙어 있거나 원이 여러 조각으로 끊겨 있어도 됨"""
        w, h = x1 - x0, y1 - y0
        if not (0.55 * lh <= w <= 1.6 * lh and 0.55 * lh <= h <= 1.6 * lh and abs(w - h) <= 0.2 * max(w, h)):
            return False
        ys, xs = np.nonzero(ink[y0:y1, x0:x1] if m is None else m)
        if len(xs) < 10:
            return False
        dx, dy = (xs + 0.5 - w / 2) / (w / 2), (ys + 0.5 - h / 2) / (h / 2)
        r = np.hypot(dx, dy)
        if (r > 0.65).mean() < 0.5:
            return False
        # 둘레를 빙 둘러 잉크가 있어야 함 (12 방향 중 11 이상). '는'·'ㅁ' 같은 글자는 빈 방향이 있음
        o = r > 0.65
        sec = ((np.arctan2(dy[o], dx[o]) + np.pi) / (2 * np.pi) * 12).astype(int) % 12
        return len(set(sec.tolist())) >= 11

    rings = [(x, y, x + w, y + h) for i, (x, y, w, h, a) in enumerate(st) if i and ring(x, y, x + w, y + h, lab[y:y + h, x:x + w] == i)]
    out = []
    for i in range(1, n):
        x, y, w, h, a = st[i]
        if a < 6 or unc[i] < 0.9 * a:
            continue
        if max(w, h) < 0.35 * lh:  # 쉼표·마침표·점
            continue
        if (h <= 0.2 * lh and w > 2.0 * lh) or (w <= 0.2 * lh and h > 2.0 * lh):  # 밑줄·테두리 한 변
            continue
        if w > 2 * lh and h > 1.0 * lh:  # 네모 테두리 (잉크가 상자 가장자리에만)
            sub = lab[y:y + h, x:x + w] == i
            e = max(3, int(0.15 * lh))
            # 안쪽(위 변은 '〈보기〉' 같은 이름표가 붙을 수 있어 한 줄 높이 더 뺌)에 잉크가 거의 없으면 테두리
            if sub[int(lh):h - e, e:w - e].sum() < 0.05 * a:
                continue
        cx, cy = x + w / 2, y + h / 2
        if any(r[0] - 2 <= cx <= r[2] + 2 and r[1] - 2 <= cy <= r[3] + 2 for r in rings):
            continue
        out.append([int(x), int(y), int(x + w), int(y + h)])
    # 한 글자의 여러 조각('는' = ㄴ + ㅡ)은 하나로
    gap = 0.3 * lh
    merged = True
    while merged and len(out) > 1:
        merged = False
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                a, b = out[i], out[j]
                if a[0] - gap <= b[2] and b[0] - gap <= a[2] and a[1] - gap <= b[3] and b[1] - gap <= a[3]:
                    out[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    del out[j]
                    merged = True
                    break
            if merged:
                break
    def in_ring(b):
        """b 와 닿은 잉크 덩어리 전체(일부는 다른 영역이 덮었어도)가 동그라미인지: 여러 조각으로 끊긴 ①"""
        m = int(0.6 * lh)
        wx0, wy0, wx1, wy1 = max(0, b[0] - m), max(0, b[1] - m), min(W, b[2] + m), min(H, b[3] + m)
        ids = {i for i in set(np.unique(lab[wy0:wy1, wx0:wx1]).tolist()) - {0}
               if st[i][0] >= wx0 and st[i][1] >= wy0 and st[i][0] + st[i][2] <= wx1 and st[i][1] + st[i][3] <= wy1}
        if not ids:
            return False
        x0 = min(st[i][0] for i in ids); y0 = min(st[i][1] for i in ids)
        x1 = max(st[i][0] + st[i][2] for i in ids); y1 = max(st[i][1] + st[i][3] for i in ids)
        if max(x1 - x0, y1 - y0) > 1.6 * lh:
            return False
        return ring(x0, y0, x1, y1, np.isin(lab[y0:y1, x0:x1], list(ids)))

    return [b for b in out if not ring(*b) and not in_ring(b)]


def _clear_of_words(b, ws):
    """사용자가 그린 그림 상자가 바깥 글줄에 살짝 걸치면(가운데가 상자 밖인 낱말) 그 낱말을 비켜 가도록 상자를 줄임"""
    x0, y0, x1, y1 = b
    for w in ws:
        t = w["box"]
        cx, cy = (t[0] + t[2]) / 2, (t[1] + t[3]) / 2
        if x0 <= cx <= x1 and y0 <= cy <= y1:
            continue
        if t[2] <= x0 or t[0] >= x1 or t[3] <= y0 or t[1] >= y1:
            continue
        if cy < y0:
            y0 = max(y0, t[3] + 1)
        elif cy > y1:
            y1 = min(y1, t[1] - 1)
        elif cx < x0:
            x0 = max(x0, t[2] + 1)
        else:
            x1 = min(x1, t[0] - 1)
    return [x0, y0, x1, y1] if x1 - x0 > 4 and y1 - y0 > 4 else list(b)


def _center_in(b, regs):
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return any(r[0] <= cx <= r[2] and r[1] <= cy <= r[3] for r in regs)


def _overlaps(b, regs, frac=0.3):
    """b 넓이의 frac 이상이 regs 중 하나와 겹치면 True"""
    a = max(1e-6, (b[2] - b[0]) * (b[3] - b[1]))
    return any(max(0, min(b[2], r[2]) - max(b[0], r[0])) * max(0, min(b[3], r[3]) - max(b[1], r[1])) > frac * a
               for r in regs)
_LABELS = ["(가)", "(나)", "(다)", "(라)", "(마)"]
_LABEL_HEAD = re.compile(r"^\s*\(\s*([^()\s]{1,3})\s*\)\s*")


def fix_condition_labels(paras):
    """조건 (가)(나)(다) 줄머리: OCR 이 (나) 를 (4), (LH) 처럼 읽음. (가) 로 시작하는 문단이 있으면
    그 뒤 줄머리를 차례대로 (나), (다)… 로 맞춘다."""
    heads = [i for i, p in enumerate(paras) if p and p[0][0] == "text" and _LABEL_HEAD.match(p[0][1])]
    start = next((i for i in heads if _LABEL_HEAD.match(paras[i][0][1]).group(1) == "가"), None)
    if start is None:
        return paras
    k = 0
    for i in heads:
        if i < start:
            continue
        if k >= len(_LABELS):
            break
        m = _LABEL_HEAD.match(paras[i][0][1])
        if m.group(0).strip() != _LABELS[k]:
            if re.fullmatch(r"\d|[A-Za-z]{1,3}|[가-힣]", m.group(1)) is None:
                continue
            paras[i] = [("text", _LABELS[k] + " " + paras[i][0][1][m.end():])] + paras[i][1:]
        k += 1
    return paras


def fix_choice_runs(paras):
    """①~⑤ 가 든 문단이 이어진 곳(선지 줄들)마다 번호를 ① 부터 차례로 바로잡는다 (latex_fix.fix_choice_numbers)"""
    from latex_fix import fix_choice_numbers, unify_choice_text

    def is_choice(p):
        return all(k in ("text", "math") for k, _ in p) and any(
            k == "text" and any(c in v for c in CHOICE_MARKS) for k, v in p)

    out, i = [], 0
    while i < len(paras):
        if not is_choice(paras[i]):
            out.append(paras[i]); i += 1
            continue
        j = i
        while j < len(paras) and is_choice(paras[j]):
            j += 1
        out += unify_choice_text(fix_choice_numbers(paras[i:j]))
        i = j
    return out


# ------------------------------------------------------------ 줄 묶기, 문단 만들기
class Figure:
    """문단 속 그림 한 개. img: 원본 해상도로 자른 그림, kind: image/table/chart, scale: 인식용 확대 배율"""

    def __init__(self, img: Image.Image, kind: str = "image", scale: float = 1.0):
        self.img, self.kind, self.scale = img, kind, scale
        self.em = None  # 원본 그림에서 본문 한글 한 글자 폭(px). 한글에 넣을 때 크기 계산에 씀

    def __repr__(self):
        return f"<그림 {self.kind} {self.img.width}x{self.img.height}>"


def _split_commas(segs):
    """'AB=2, AC=3' 을 수식 하나가 아니라 '수식, 수식' 으로 (latex_fix.split_commas)"""
    from latex_fix import split_commas
    out = []
    for k, v in segs:
        for k2, v2 in (split_commas(v) if k == "math" else [(k, v)]):
            if out and k2 == "text" and out[-1][0] == "text":  # 글자끼리만 붙임 (나란한 수식은 그대로 둠)
                out[-1] = ("text", out[-1][1] + v2)
            else:
                out.append((k2, v2))
    return out


def space_choices(segs):
    """선지 줄(① ② … 가 2개 이상)의 선지 사이를 넓게, 고르게 띄운다: 한 줄 5개면 빈칸 6개, 줄에 선지가 적을수록 넓게"""
    text = "".join(v for k, v in segs if k == "text")
    n = sum(c in text for c in CHOICE_MARKS)
    if n < 2:
        return segs
    gap = " " * {5: 6, 4: 9, 3: 12}.get(n, 16)
    out = [(k, re.sub(r"\s*([②③④⑤])", lambda m: gap + m.group(1), v) if k == "text" else v) for k, v in segs]
    if out and out[0][0] == "text":
        out[0] = ("text", out[0][1].lstrip())
    return out


def unify_letters(segs, bold: bool, italic: bool):
    """문단 속 알파벳 대문자 표기 통일: 글자로 읽힌 'ABC' 도 수식으로, 수식 속 mathbf/mathrm 등은 벗기고
    대문자 묶음에 정한 글꼴(굵게/기울임)을 입힘"""
    if any(k == "image" for k, _ in segs):
        return segs
    from latex_fix import letters_to_math, style_letters
    out = [(k, style_letters(v, bold, italic) if k == "math" else v) for k, v in letters_to_math(segs)]
    return _tidy(out) if out else out


def insert_figures(lines, fig_items):
    """(줄 가운데 y, segs) 목록에 그림을 한 줄씩 끼워 넣는다. 가운데가 그림 아랫변보다 위인 줄(그림 위의 글,
    그림 옆의 글)은 그림 앞에, 나머지는 뒤에. (윗변으로 비교하면 키 큰 분수 선지가 그림 앞으로 감) 결과: segs 목록"""
    out = []
    figs = sorted(fig_items, key=lambda f: f["box"][3])
    i = 0
    for cy, segs in sorted(lines, key=lambda t: t[0]):
        while i < len(figs) and cy >= figs[i]["box"][3] - 2:
            out.append([("image", figs[i]["val"])]); i += 1
        out.append(segs)
    out += [[("image", f["val"])] for f in figs[i:]]
    return out


def merge_lines(items, with_y=False):
    """위치로 줄을 묶고, 줄 안에서는 왼쪽→오른쪽. 띄운 간격이 크면 공백을 넣는다.
    with_y: (줄 가운데 y, segs) 로 돌려줌"""
    items = sorted(items, key=lambda it: (it["box"][1] + it["box"][3]) / 2)
    lines = []
    for it in items:
        y0, y1 = it["box"][1], it["box"][3]
        for ln in lines:
            ov = min(y1, ln["y1"]) - max(y0, ln["y0"])
            if ov > 0.5 * min(y1 - y0, ln["y1"] - ln["y0"]):
                ln["items"].append(it); ln["y0"] = min(ln["y0"], y0); ln["y1"] = max(ln["y1"], y1)
                break
        else:
            lines.append({"y0": y0, "y1": y1, "items": [it]})
    out = []
    for ln in sorted(lines, key=lambda l: l["y0"]):
        its = sorted(ln["items"], key=lambda it: it["box"][0])
        hs = sorted(it["box"][3] - it["box"][1] for it in its if it["kind"] == "text") or \
            [it["box"][3] - it["box"][1] for it in its]
        h = hs[len(hs) // 2]
        segs, prev = [], None
        for it in its:
            gap = it["box"][0] - prev["box"][2] if prev is not None else 0
            if prev is not None and (gap > 0.25 * h or prev["val"] in CHOICE_MARKS or (
                    # 한글 바로 뒤에 오는 수식 앞은 띄움 (OCR 이 놓치는 경우가 많음): "곡선 y=…", "점 A를"
                    it["kind"] == "math" and prev["kind"] == "text" and HANGUL_RUN.search(prev["val"][-1:]))):
                segs.append(("text", " "))
            segs.append((it["kind"], it["val"]))
            prev = it
        out.append(((ln["y0"] + ln["y1"]) / 2, _tidy(segs)) if with_y else _tidy(segs))
    return out


def _tidy(segs):
    """같은 종류끼리 붙이고, 줄 앞뒤 공백 정리"""
    out = []
    for k, v in segs:
        if out and k == "text" and out[-1][0] == "text":
            out[-1] = ("text", out[-1][1] + v)
        elif out and k == "math" and out[-1][0] == "math":  # 붙어 있는 수식은 한 개로
            out[-1] = ("math", out[-1][1] + " " + v)
        else:
            out.append((k, v))
    if out and out[0][0] == "text":
        out[0] = ("text", out[0][1].lstrip())
    if out and out[-1][0] == "text":
        out[-1] = ("text", out[-1][1].rstrip())
    return [s for s in out if s[1] != ""]


_NEW_PARA = re.compile(r"^\s*(\d+\s*[.)]|[①-⑳•·※]|\(단|<|\[|[ㄱ-ㅎ]\.|\([가-하]\))")
_END = re.compile(r"[.?!:\]]\s*$|(다|오|요)\.?\s*$")


def _plain(segs):
    return "".join(v for k, v in segs if k == "text")


def to_paragraphs(lines):
    """줄바꿈된 문장은 한 문단으로 합친다. 따로 쓴 수식, 보기, 번호로 시작하는 줄은 새 문단."""
    paras = []
    prev_alone = True
    label_seen = False  # 앞에 "(가)" 로 시작하는 줄이 있었나
    for segs in lines:
        if not segs:
            continue
        if segs[0][0] == "rule":
            prev_alone = True
            continue
        if segs[0][0] == "box":  # 조건 상자 시작·끝: 혼자 한 문단 (빈 상자는 뺌)
            if segs[0][1] == "end" and paras and is_box(paras[-1]) and paras[-1][0][1] == "begin":
                paras.pop()
            else:
                paras.append(list(segs))
            prev_alone = True
            continue
        if any(k == "image" for k, _ in segs):  # 그림은 혼자 한 문단
            paras.append(list(segs)); prev_alone = True
            continue
        math_only = all(k == "math" or not v.strip() for k, v in segs)
        plain = _plain(segs) or ""
        start_new = (not paras or prev_alone or math_only or _NEW_PARA.match(plain)
                     or (paras and _ends_sentence(paras[-1]))
                     # 조건 (가) 뒤 줄머리 "(4)" 등: OCR 이 (나) 를 잘못 읽은 것 → 새 문단 (fix_condition_labels 가 (나) 로 고침)
                     or (label_seen and _LABEL_HEAD.match(plain) and segs[0][0] == "text"))
        if re.match(r"\s*\(\s*가\s*\)", plain):
            label_seen = True
        if start_new:
            paras.append(list(segs))
        else:
            last = paras[-1]
            joiner = ("text", " ")
            paras[-1] = _tidy(last + [joiner] + list(segs))
        prev_alone = math_only or _plain(segs).lstrip().startswith(("①", "•"))
    return paras


def is_box(p):
    """조건 상자 시작·끝 표시 문단인가"""
    return len(p) == 1 and p[0][0] == "box"


def strip_boxes(paras):
    """조건 상자 표시 문단을 뺀 문단들 (상자를 못 그리는 곳: 글자 복사 등)"""
    return [p for p in paras if not is_box(p)]


def _ends_sentence(segs):
    k, v = segs[-1]
    return k == "text" and bool(_END.search(v))


def _md(k, v):
    return v if k == "text" else "[그림]" if k == "image" else f"${v}$"


def to_markdown(paras) -> str:
    """다른 프로그램용 글자: 수식은 $…$ 로 감쌈"""
    return "\n".join("".join(_md(k, v) for k, v in p) for p in strip_boxes(paras))
