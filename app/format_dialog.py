"""한글 서식 고르기 창 (PDF → 한글 변환, 문제 확인 창에서 다시 저장할 때)

용지, 단 수, 중앙선, 왼쪽 단에만 쓰기(오른쪽은 풀이 공간), 여백, 단 간격, 글자 크기, 문제 배치·간격(줄)을 고르고
오른쪽 미리보기에서 쪽 모양을 바로 본다. 칸마다 기본값이 들어 있음 (용지·단의 '원본과 같게' = 원본 PDF 를 따름).
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import hwp_format as HF

F = ("Malgun Gothic", 10)
FS = ("Malgun Gothic", 9)
PAPER_NAMES = [("orig", "원본과 같게"), ("A4", "A4 (210×297)"), ("B4", "B4 (257×364)"), ("A3", "A3 (297×420)")]
COL_NAMES = [("orig", "원본과 같게"), (1, "1단"), (2, "2단")]
BREAK_NAMES = [("none", "원본처럼 이어서"), ("column", "문제마다 새 단"), ("page", "문제마다 새 쪽")]
# 미리보기 기준 (원본 크기를 모를 때): A4 2단, 여백 15mm
PREVIEW_AUTO = {"page_w_pt": 210 * HF.MM, "page_h_pt": 297 * HF.MM, "margins_pt": (15 * HF.MM,) * 4, "cols": 2,
                "col_gap_pt": 8 * HF.MM, "body_pt": 10.0}


class FormatDialog:
    """fmt(dict)를 고쳐 on_ok(새 fmt) 로 돌려줌. auto: 원본에서 잰 값 (모르면 None → A4 2단 기준으로 미리보기)"""

    def __init__(self, parent, fmt, on_ok, auto=None, ok_text="확인"):
        self.on_ok = on_ok
        self.auto = auto or PREVIEW_AUTO
        f = HF.normalize(fmt)
        w = self.win = tk.Toplevel(parent)
        w.title("한글 서식")
        w.configure(bg="white", padx=14, pady=12)
        w.transient(parent)
        w.resizable(False, False)

        left = tk.Frame(w, bg="white")
        left.grid(row=0, column=0, sticky="n")
        self.vars = {}

        def combo(row, label, key, names, cur):
            tk.Label(left, text=label, font=F, bg="white").grid(row=row, column=0, sticky="w", pady=3)
            v = tk.StringVar(value=dict(names).get(cur, names[0][1]))
            cb = ttk.Combobox(left, textvariable=v, values=[n for _, n in names], state="readonly", width=18, font=F)
            cb.grid(row=row, column=1, columnspan=4, sticky="w", pady=3)
            cb.bind("<<ComboboxSelected>>", lambda e: self._draw())
            self.vars[key] = (v, names)

        combo(0, "용지", "paper", PAPER_NAMES, f["paper"])
        combo(1, "단", "cols", COL_NAMES, f["cols"])
        self.col_line = tk.BooleanVar(value=f["col_line"])
        tk.Checkbutton(left, text="단 사이 중앙선 긋기", variable=self.col_line, font=F, bg="white",
                       command=self._draw).grid(row=2, column=1, columnspan=4, sticky="w")
        self.left_only = tk.BooleanVar(value=f["left_only"])
        tk.Checkbutton(left, text="왼쪽 단에만 문제 쓰기 (오른쪽은 풀이 공간, 2단일 때)", variable=self.left_only, font=F,
                       bg="white", command=self._draw).grid(row=3, column=1, columnspan=4, sticky="w")

        tk.Label(left, text="여백 (mm)", font=F, bg="white").grid(row=4, column=0, sticky="w", pady=(8, 3))
        m = f["margins_mm"]
        self.margin = {}
        for i, (k, name) in enumerate((("top", "위"), ("bottom", "아래"), ("left", "왼쪽"), ("right", "오른쪽"))):
            fr = tk.Frame(left, bg="white")
            fr.grid(row=4 + i // 2, column=1 + 2 * (i % 2), columnspan=2, sticky="w", pady=(8 if i < 2 else 3, 3))
            tk.Label(fr, text=name, font=FS, bg="white", width=5, anchor="e").pack(side="left")
            v = tk.StringVar(value=f"{m[k]:g}")
            e = tk.Entry(fr, textvariable=v, width=5, font=F)
            e.pack(side="left", padx=(2, 0))
            v.trace_add("write", lambda *a: self._draw())
            self.margin[k] = v

        def entry(row, label, val, unit):
            tk.Label(left, text=label, font=F, bg="white").grid(row=row, column=0, sticky="w", pady=3)
            fr = tk.Frame(left, bg="white")
            fr.grid(row=row, column=1, columnspan=4, sticky="w")
            v = tk.StringVar(value=f"{val:g}")
            tk.Entry(fr, textvariable=v, width=6, font=F).pack(side="left")
            tk.Label(fr, text=unit, font=FS, bg="white", fg="#555").pack(side="left", padx=4)
            v.trace_add("write", lambda *a: self._draw())
            return v

        self.gap = entry(6, "단 간격", f["col_gap_mm"], "mm")
        self.body = entry(7, "글자 크기", f["body_pt"], "pt")
        self.eq = entry(8, "수식 크기", f["eq_pt"], "pt")
        combo(9, "문제 배치", "break_each", BREAK_NAMES, f["break_each"])
        self.pgap = entry(10, "문제 사이 간격", f["problem_gap_lines"], "줄 (문제가 쪽 끝에서 잘리면 통째로 다음 쪽으로)")
        tk.Label(left, text="용지·단의 '원본과 같게'는 원본 PDF 의 크기·단 수를 따릅니다.", font=FS, bg="white", fg="#666").grid(
            row=11, column=0, columnspan=5, sticky="w", pady=(8, 0))

        right = tk.Frame(w, bg="white")
        right.grid(row=0, column=1, sticky="n", padx=(16, 0))
        tk.Label(right, text="미리보기" + ("" if auto else " (원본 크기를 모를 때는 A4 2단 기준)"), font=FS, bg="white",
                 fg="#555").pack(anchor="w")
        self.cv = tk.Canvas(right, width=240, height=320, bg="#f6f8fa", highlightthickness=1, highlightbackground="#ddd")
        self.cv.pack()
        self.info = tk.Label(right, text="", font=FS, bg="white", fg="#555", wraplength=240, justify="left")
        self.info.pack(anchor="w", pady=(4, 0))

        bar = tk.Frame(w, bg="white")
        bar.grid(row=1, column=0, columnspan=2, sticky="e", pady=(12, 0))
        tk.Button(bar, text="기본값으로", font=F, command=self._reset).pack(side="left")
        tk.Button(bar, text="취소", font=F, width=8, command=w.destroy).pack(side="left", padx=6)
        tk.Button(bar, text=ok_text, font=F, width=10, command=self._ok).pack(side="left")
        self._draw()
        w.grab_set()

    # ------------------------------------------------------------------
    def value(self) -> dict:
        def pick(key):
            v, names = self.vars[key]
            return next((k for k, n in names if n == v.get()), names[0][0])

        def num(v):
            s = v.get().strip()
            try:
                return float(s) if s else None
            except ValueError:
                return None
        m = {k: num(v) for k, v in self.margin.items()}
        return HF.normalize({"paper": pick("paper"), "cols": pick("cols"), "col_line": self.col_line.get(),
                             "left_only": self.left_only.get(), "margins_mm": m, "col_gap_mm": num(self.gap),
                             "body_pt": num(self.body), "eq_pt": num(self.eq), "break_each": pick("break_each"),
                             "problem_gap_lines": num(self.pgap)})

    def _draw(self):
        if not hasattr(self, "cv"):
            return
        f = self.value()
        res = HF.resolve(f, self.auto)
        sh = HF.preview_shapes(res)
        c = self.cv
        c.delete("all")
        W, H = int(c["width"]), int(c["height"])
        pw, ph = sh["page"]
        s = min((W - 20) / pw, (H - 20) / ph)
        ox, oy = (W - pw * s) / 2, (H - ph * s) / 2
        c.create_rectangle(ox + 3, oy + 3, ox + pw * s + 3, oy + ph * s + 3, fill="#d0d7de", outline="")
        c.create_rectangle(ox, oy, ox + pw * s, oy + ph * s, fill="white", outline="#8c959f")
        line_h = max(2.0, sh["body_pt"] * 1.6 * s)
        for x0, y0, x1, y1 in sh["empty"]:
            c.create_rectangle(ox + x0 * s, oy + y0 * s, ox + x1 * s, oy + y1 * s, outline="#d0d7de", dash=(2, 2))
            c.create_text(ox + (x0 + x1) / 2 * s, oy + (y0 + y1) / 2 * s, text="풀이 공간", fill="#8c959f", font=FS)
        brk = f["break_each"]
        gap = f["problem_gap_lines"] * HF.LINE * sh["body_pt"] * s
        num = 1
        for x0, y0, x1, y1 in sh["text"]:
            yy, n = oy + y0 * s, 0
            while yy + 4 * line_h <= oy + y1 * s and n < 8:  # 문제 하나 = 번호 + 글 네 줄
                c.create_text(ox + x0 * s + 1, yy, text=f"{num}.", anchor="nw", fill="#1f6feb",
                              font=("Malgun Gothic", max(6, int(sh["body_pt"] * s * 1.2))))
                for k in range(4):
                    ly = yy + 2 + k * line_h
                    c.create_rectangle(ox + x0 * s + 14, ly, ox + x1 * s - (k == 3) * (x1 - x0) * s * 0.4,
                                       ly + line_h * 0.45, fill="#c9d1d9", outline="")
                yy += 4 * line_h + gap
                n += 1
                num += 1
                if brk != "none":  # 문제마다 새 단/쪽: 단에 한 문제
                    break
            if brk == "page":  # 문제마다 새 쪽: 쪽에 한 문제
                break
        for x0, y0, x1, y1 in sh["lines"]:
            c.create_line(ox + x0 * s, oy + y0 * s, ox + x1 * s, oy + y1 * s, fill="#57606a")
        l, r, t, b = res["margins_pt"]
        self.info.config(text=f"종이 {pw / HF.MM:.0f}×{ph / HF.MM:.0f}mm · 여백 위 {t / HF.MM:.0f} 아래 {b / HF.MM:.0f} "
                              f"왼쪽 {l / HF.MM:.0f} 오른쪽 {r / HF.MM:.0f}mm · 글자 {sh['body_pt']:g}pt\n{HF.summary(f)}")

    def _reset(self):
        d = HF.DEFAULT
        for key, (v, names) in self.vars.items():
            v.set(dict(names)[d[key]])
        self.col_line.set(d["col_line"])
        self.left_only.set(d["left_only"])
        for k, v in self.margin.items():
            v.set(f"{d['margins_mm'][k]:g}")
        for v, k in ((self.gap, "col_gap_mm"), (self.body, "body_pt"), (self.eq, "eq_pt"), (self.pgap, "problem_gap_lines")):
            v.set(f"{d[k]:g}")
        self._draw()

    def _ok(self):
        f = self.value()
        self.win.destroy()
        self.on_ok(f)
