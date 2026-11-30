"""PDF → 한글 파일 변환의 '한글 서식' (용지·단·중앙선·여백·글자 크기·문제 간격).

값이 None 이거나 "orig" 이면 원본 PDF 에서 잰 값을 그대로 쓴다 (예전과 같음).
exe(pdf_dialog·review_dialog)와 웹(webapi)이 같이 쓴다. 미리보기 그림도 여기서 계산한다.
"""
from __future__ import annotations

MM = 72 / 25.4  # pt per mm
PAPERS = {"A4": (210.0, 297.0), "B4": (257.0, 364.0), "A3": (297.0, 420.0)}

DEFAULT = {
    "paper": "orig",        # orig | A4 | B4 | A3
    "cols": "orig",         # orig | 1 | 2
    "col_line": True,       # 2단일 때 가운데 세로선
    "left_only": False,     # 2단 자리에서 왼쪽 단에만 문제를 쓰고 오른쪽은 풀이 공간으로 비움
    "margins_mm": None,     # None(원본) 또는 {"left", "right", "top", "bottom"} (mm, 빠진 값은 원본)
    "col_gap_mm": None,     # 단 사이 간격 (None 원본)
    "body_pt": None,        # 본문 글자 크기 (None 원본에서 잰 값)
    "break_each": "none",   # none | column(문제마다 새 단) | page(문제마다 새 쪽)
    "problem_gap_mm": None,  # 문제 사이 간격 (None 원본 간격)
}


def normalize(fmt) -> dict:
    """저장된 값(옛 판, 사용자 입력)을 알맞은 값으로. 모르는 값은 기본값"""
    out = dict(DEFAULT)
    for k, v in (fmt or {}).items():
        if k in DEFAULT:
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

    def num(v, lo, hi):
        try:
            v = float(v)
        except (TypeError, ValueError):
            return None
        return min(hi, max(lo, v))
    m = out["margins_mm"]
    if isinstance(m, dict):
        m = {k: num(m.get(k), 0, 80) for k in ("left", "right", "top", "bottom")}
        out["margins_mm"] = m if any(v is not None for v in m.values()) else None
    else:
        out["margins_mm"] = None
    out["col_gap_mm"] = None if out["col_gap_mm"] is None else num(out["col_gap_mm"], 0, 60)
    out["body_pt"] = None if out["body_pt"] is None else num(out["body_pt"], 6, 20)
    out["problem_gap_mm"] = None if out["problem_gap_mm"] is None else num(out["problem_gap_mm"], 0, 200)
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
    l, r, t, b = auto["margins_pt"]
    if f["margins_mm"]:
        m = f["margins_mm"]
        l, r, t, b = [m[k] * MM if m.get(k) is not None else v
                      for k, v in zip(("left", "right", "top", "bottom"), (l, r, t, b))]
    cols = auto["cols"] if f["cols"] == "orig" else f["cols"]
    left_only = f["left_only"] and cols == 2
    gap = auto["col_gap_pt"] if f["col_gap_mm"] is None else f["col_gap_mm"] * MM
    body = auto["body_pt"] if f["body_pt"] is None else f["body_pt"]
    # 본문 너비가 너무 좁아지지 않게 (여백을 크게 잡은 경우)
    min_text = 40 * MM
    if w - l - r < min_text:
        k = max(0.0, (w - min_text) / max(1e-6, l + r))
        l, r = l * k, r * k
    return {
        "page_w_pt": w, "page_h_pt": h, "margins_pt": (l, r, t, b), "cols": cols, "col_gap_pt": gap,
        "col_line": f["col_line"], "left_only": left_only, "body_pt": body,
        "break_each": f["break_each"],
        "problem_gap_pt": None if f["problem_gap_mm"] is None else f["problem_gap_mm"] * MM,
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
    if f == DEFAULT:
        return "원본과 같게"
    out = []
    if f["paper"] != "orig":
        out.append(f["paper"])
    if f["cols"] != "orig":
        out.append(f"{f['cols']}단")
    if f["left_only"]:
        out.append("왼쪽 단만")
    if not f["col_line"]:
        out.append("중앙선 없음")
    if f["margins_mm"]:
        out.append("여백 " + "/".join("원본" if f["margins_mm"][k] is None else f"{f['margins_mm'][k]:g}"
                                    for k in ("top", "bottom", "left", "right")) + "mm")
    if f["col_gap_mm"] is not None:
        out.append(f"단 간격 {f['col_gap_mm']:g}mm")
    if f["body_pt"] is not None:
        out.append(f"글자 {f['body_pt']:g}pt")
    if f["break_each"] == "column":
        out.append("문제마다 새 단")
    elif f["break_each"] == "page":
        out.append("문제마다 새 쪽")
    if f["problem_gap_mm"] is not None:
        out.append(f"문제 간격 {f['problem_gap_mm']:g}mm")
    return ", ".join(out)
