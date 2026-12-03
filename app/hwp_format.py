"""PDF → 한글 파일 변환의 '한글 서식' (용지·단·중앙선·여백·글자·수식 크기·문제 간격).

용지·단은 "orig" 이면 원본 PDF 와 같게. 여백·간격·글자 크기·문제 간격은 늘 값이 있음 (빈 값은 기본값).
exe(pdf_dialog·review_dialog)와 웹(webapi)이 같이 쓴다. 미리보기 그림도 여기서 계산한다.
"""
from __future__ import annotations

MM = 72 / 25.4  # pt per mm
PAPERS = {"A4": (210.0, 297.0), "B4": (257.0, 364.0), "A3": (297.0, 420.0)}

LINE = 1.6  # 한 줄 높이 = 글자 크기 × 1.6 (본문 줄 간격 160%)

DEFAULT = {
    "paper": "orig",        # orig | A4 | B4 | A3
    "cols": "orig",         # orig | 1 | 2
    "col_line": True,       # 2단일 때 가운데 세로선
    "left_only": False,     # 2단 자리에서 왼쪽 단에만 문제를 쓰고 오른쪽은 풀이 공간으로 비움
    "margins_mm": {"top": 15.0, "bottom": 15.0, "left": 15.0, "right": 15.0},
    "col_gap_mm": 8.0,      # 단 사이 간격
    "body_pt": 10.0,        # 본문 글자 크기
    "eq_pt": 11.0,          # 수식 글자 크기
    "break_each": "none",   # none | column(문제마다 새 단) | page(문제마다 새 쪽)
    "problem_gap_lines": 3.0,  # 문제 사이 빈 줄 수
}
LIMITS = {"margin": (0, 80), "col_gap_mm": (0, 60), "body_pt": (6, 20), "eq_pt": (6, 24), "problem_gap_lines": (0, 30)}


def normalize(fmt) -> dict:
    """저장된 값(옛 판, 사용자 입력)을 알맞은 값으로. 모르거나 빈 값은 기본값"""
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULT.items()}
    for k, v in (fmt or {}).items():
        if k in DEFAULT and k != "margins_mm":
            out[k] = v
    if out["paper"] not in ("orig", *PAPERS):
        out["paper"] = "orig"
    if out["cols"] not in ("orig", 1, 2):
        try:
            out["cols"] = int(out["cols"]) if int(out["cols"]) in (1, 2) else "orig"
        except (TypeError, ValueError):
            out["cols"] = "orig"
    if out["break_each"] not in ("none", "column", "page"):
        out["break_each"] = "none"
    out["col_line"], out["left_only"] = bool(out["col_line"]), bool(out["left_only"])

    def num(v, lo, hi, dflt):
        try:
            v = float(v)
        except (TypeError, ValueError):
            return dflt
        return min(hi, max(lo, v))
    m = (fmt or {}).get("margins_mm")
    m = m if isinstance(m, dict) else {}
    out["margins_mm"] = {k: num(m.get(k), *LIMITS["margin"], DEFAULT["margins_mm"][k]) for k in ("top", "bottom", "left", "right")}
    for k in ("col_gap_mm", "body_pt", "eq_pt", "problem_gap_lines"):
        out[k] = num(out[k], *LIMITS[k], DEFAULT[k])
    return out


def is_default(fmt) -> bool:
    return normalize(fmt) == DEFAULT


def resolve(fmt, auto: dict) -> dict:
    """원본에서 잰 값(auto: page_w_pt, page_h_pt, margins_pt=(왼, 오, 위, 아래), cols, col_gap_pt, body_pt)에
    서식을 덮어 실제 쓸 값을 정한다. 결과는 write_hwpx 인자 + 문제 배치 방법."""
    f = normalize(fmt)
    w, h = auto["page_w_pt"], auto["page_h_pt"]
    if f["paper"] in PAPERS:
        pw, ph = PAPERS[f["paper"]]
        if w > h:  # 원본이 가로 방향이면 그대로 가로
            pw, ph = ph, pw
        w, h = pw * MM, ph * MM
    m = f["margins_mm"]
    l, r, t, b = (m[k] * MM for k in ("left", "right", "top", "bottom"))
    cols = auto["cols"] if f["cols"] == "orig" else f["cols"]
    left_only = f["left_only"] and cols == 2
    gap = f["col_gap_mm"] * MM
    body = f["body_pt"]
    # 본문 너비가 너무 좁아지지 않게 (여백을 크게 잡은 경우)
    min_text = 40 * MM
    if w - l - r < min_text:
        k = max(0.0, (w - min_text) / max(1e-6, l + r))
        l, r = l * k, r * k
    return {
        "page_w_pt": w, "page_h_pt": h, "margins_pt": (l, r, t, b), "cols": cols, "col_gap_pt": gap,
        "col_line": f["col_line"], "left_only": left_only, "body_pt": body, "eq_pt": f["eq_pt"],
        "break_each": f["break_each"],
        "problem_gap_pt": f["problem_gap_lines"] * LINE * body,
        # 원본 단 나누기를 그대로 따를지: 단 수가 원본과 같고 다른 배치를 고르지 않았을 때만
        "keep_col_breaks": cols == auto["cols"] and not left_only and f["break_each"] == "none",
    }


def preview_shapes(res: dict) -> dict:
    """미리보기용 도형 (pt): 종이, 글 칸들, 가운데 선, 비워 두는 풀이 칸"""
    w, h = res["page_w_pt"], res["page_h_pt"]
    l, r, t, b = res["margins_pt"]
    cols, gap = res["cols"], res["col_gap_pt"]
    n = 2 if res["left_only"] else max(1, cols)
    cw = (w - l - r - (n - 1) * gap) / n
    boxes = [(l + i * (cw + gap), t, l + i * (cw + gap) + cw, h - b) for i in range(n)]
    text, empty = (boxes[:1], boxes[1:]) if res["left_only"] else (boxes, [])
    lines = [l + (i + 1) * cw + (i + 0.5) * gap for i in range(n - 1)] if n > 1 and res["col_line"] else []
    return {"page": (w, h), "text": text, "empty": empty, "lines": [(x, t, x, h - b) for x in lines],
            "body_pt": res["body_pt"]}


def summary(fmt) -> str:
    """서식을 한 줄로 (버튼 옆 설명)"""
    f = normalize(fmt)
    m = f["margins_mm"]
    out = ["용지 원본" if f["paper"] == "orig" else f["paper"], "단 원본" if f["cols"] == "orig" else f"{f['cols']}단"]
    if f["left_only"]:
        out.append("왼쪽 단만")
    if not f["col_line"]:
        out.append("중앙선 없음")
    out.append("여백 " + "/".join(f"{m[k]:g}" for k in ("top", "bottom", "left", "right")) + "mm")
    out.append(f"단 간격 {f['col_gap_mm']:g}mm")
    out.append(f"글자 {f['body_pt']:g}pt")
    out.append(f"수식 {f['eq_pt']:g}pt")
    if f["break_each"] == "column":
        out.append("문제마다 새 단")
    elif f["break_each"] == "page":
        out.append("문제마다 새 쪽")
    out.append(f"문제 간격 {f['problem_gap_lines']:g}줄")
    return ", ".join(out)
