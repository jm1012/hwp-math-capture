"""인식 결과 후처리: Pix2Text 수식 표기 정리, 보기 번호(①~⑤), 한 글자 변수"""
from __future__ import annotations
import re

CIRC = "①②③④⑤"

def _split_top(s, sep):
    """중괄호 바깥의 sep 로 나눔"""
    out, depth, cur, i = [], 0, [], 0
    while i < len(s):
        if s.startswith(sep, i) and depth == 0:
            out.append("".join(cur)); cur = []; i += len(sep); continue
        c = s[i]
        depth += {"{": 1, "}": -1}.get(c, 0)
        cur.append(c); i += 1
    out.append("".join(cur))
    return out


def _bare(cell):
    """칸 내용에서 빈 묶음 { } 와 바깥 중괄호 한 겹을 걷어냄"""
    c = re.sub(r"\{\s*\}", " ", cell).strip()
    while c.startswith("{") and c.endswith("}") and _split_top(c[1:-1], "}") == [c[1:-1]] and c[1:-1].count("{") == c[1:-1].count("}"):
        c = c[1:-1].strip()
    return c


_REL = re.compile(r"[<>=]|\\(?:leq?|geq?|leqq|geqq|leqslant|geqslant|neq?|ne|lt|gt|in|notin|text)\b|[가-힣]")


def _cond_start(row):
    """줄 끝까지 이어진 괄호 묶음(조건)의 시작 자리. 묶음 안에 부등호·등호·한글 등이 있어야 조건으로 봄"""
    t = row.rstrip()
    m = re.search(r"(\\right\s*\)|\))$", t)
    if not m:
        return None
    depth, i = 0, len(t)
    toks = list(re.finditer(r"\\left\s*\(|\\right\s*\)|\(|\)", t))
    for tk in reversed(toks):
        depth += 1 if tk.group(0).endswith(")") else -1
        if depth == 0:
            i = tk.start()
            break
    else:
        return None
    if i == 0 or not t[:i].strip() or not _REL.search(t[i:]):
        return None
    return i


def tidy_cases(s: str) -> str:
    """cases 줄마다 '값 & 조건' 두 칸으로 다시 나눔. 인식기가 칸 나눔(&)을 엉뚱한 곳에 넣는 일이 잦음
    ('& -1 (a_n <= & -1)'). 이미 '값 & 조건' 두 칸이면 그대로. 조건 = 줄 끝까지 이어진 괄호 묶음 (안에 부등호 등)"""
    def fix(m):
        rows = [r for r in _split_top(m.group(1), "\\\\") if r.strip()]
        out, changed = [], False
        for r in rows:
            cells = [_bare(c) for c in _split_top(r, "&")]
            if len(cells) == 2 and all(cells):
                out.append(cells[0] + " & " + cells[1]); continue
            joined = " ".join(c for c in cells if c)
            k = _cond_start(joined)
            if k is None:
                return m.group(0)
            out.append(joined[:k].strip() + " & " + joined[k:].strip()); changed = True
        if not changed:
            return m.group(0)
        return "\\begin{cases} " + " \\\\ ".join(out) + " \\end{cases}"
    return re.sub(r"\\begin\{cases\}(.*?)\\end\{cases\}", fix, s, flags=re.S)


def clean_latex(s: str) -> str:
    s = s.strip()
    # g^{\ddot{\phantom{a}}} -> g'' : 빈 글자 위의 점 두 개/한 개는 프라임 ('' / ')
    s = re.sub(r"\^\s*\{\s*\\ddot\s*\{\s*(?:\\phantom\s*\{[^{}]*\}\s*)?\}\s*\}", "''", s)
    s = re.sub(r"\^\s*\{\s*\\dot\s*\{\s*(?:\\phantom\s*\{[^{}]*\}\s*)?\}\s*\}", "'", s)
    # 괄호 없는 분수: \frac 12 -> \frac{1}{2}, \frac 1{x} -> \frac{1}{x} (그대로 두면 분모가 빠짐)
    s = re.sub(r"\\([dtc]?frac)\s*([0-9A-Za-z])\s*([0-9A-Za-z])", r"\\\1{\2}{\3}", s)
    s = re.sub(r"\\([dtc]?frac)\s*([0-9A-Za-z])\s*(?=\{)", r"\\\1{\2}", s)
    # f ^ { ( } 1 ) -> f ( 1 ) : 인식기가 괄호를 위첨자로 잘못 붙임 (f(1) 을 이렇게 읽음)
    s = re.sub(r"\s*\^\s*\{\s*\(\s*\}", " (", s)
    # \textsc { N } -> N (작은 대문자 글꼴: 한글 수식에 없음)
    s = re.sub(r"\\(?:textsc|mathsc)\s*\{\s*([^{}]*?)\s*\}", r"\1", s)
    # a _ { n \mathop n + 1 } -> a _ { n + 1 } : 같은 글자가 \mathop 양쪽에 겹쳐 나옴
    s = re.sub(r"(?<![A-Za-z\\])([A-Za-z0-9])\s*\\mathop\s*\1(?![A-Za-z])", r"\1", s)
    s = normalize_p2t(s)
    # \ p i / ~ p i / \p i -> \pi (인식기가 π 를 글자 두 개로 쪼개 냄: 한글에 " p i" 로 찍힘)
    s = re.sub(r"(?:\\\s*|~\s*)p\s+i(?![A-Za-z])", r"\\pi ", s)
    # Pix2Text 는 토큰을 공백으로 나눔: \operatorname { s i n } -> \sin, 숫자 사이 공백 제거
    s = re.sub(r"\\operatorname\*?\s*\{\s*((?:[a-z]\s*)+)\}", lambda m: "\\" + m.group(1).replace(" ", ""), s)
    s = re.sub(r"(?<=\d) (?=\d)", "", s)
    s = re.sub(r"(?<=\d) (?=\d)", "", s)
    # 한 글자 수식이 위첨자로 나오는 경우: ^ { a } / { } ^ { a } -> a
    m = re.fullmatch(r"(?:\{\s*\}\s*)?\^\s*\{\s*(.+?)\s*\}", s)
    if m: s = m.group(1)
    s = re.sub(r"^\\mathbf\{\\(?:mu|Sigma)\}", "", s)
    # 글자 크기 명령과 그 뒤 공백 제거: \mathrm { \scriptsize ~ A } -> \mathrm { A }
    s = re.sub(r"\\(?:scriptscriptstyle|tiny|scriptsize|footnotesize|small|normalsize|large|Large|LARGE|huge|Huge)"
               r"(?![A-Za-z])(?:\s|~|\\[,;:! ])*", "", s)
    # { a _ { n } } ^ { 2 } -> a _ { n } ^ { 2 }: 한글은 중괄호로 묶은 아래첨자 뒤의 위첨자를 잘못 묶어
    # 루트 안이 a^2_{+n-a_n} 처럼 깨짐 (2025 미적 25)
    s = re.sub(r"(?<![_^])(?<![_^]\s)\{\s*([A-Za-z]|\\[A-Za-z]+)\s*_\s*\{([^{}]*)\}\s*\}(?=\s*\^)", r"\1 _ {\2}", s)
    # 빈 첨자: a _ { n } ^ { } -> a _ { n } (한글에서 빈 칸 첨자가 생김)
    s = re.sub(r"\s*[\^_]\s*\{\s*\}", "", s)
    # 글꼴 묶음 맨 앞의 공백: \mathrm { ~ A } -> \mathrm { A }
    s = re.sub(r"(\\(?:mathrm|textrm|mathit|mathbf|mathsf|operatorname)\s*\{)(?:\s|~|\\[,;:! ])+", r"\1", s)
    s = tidy_cases(s)
    return s.strip()

def fix_choices(segs):
    """①~⑤ 보기 줄에서 동그라미가 숫자로 읽힌 것을 되돌린다. segs: [(kind, val)]"""
    text = "".join(v for k, v in segs if k == "text")
    if sum(c in text for c in CIRC) < 2:
        return segs
    out, want_label, k = [], True, 1
    for kind, val in segs:
        if kind != "text":
            out.append((kind, val)); want_label = True; continue
        words = re.split(r"(\s+)", val); new = []
        for w in words:
            if not w.strip():
                new.append(w); continue
            if want_label and k <= 5 and w in (str(k), CIRC[k - 1]):
                new.append(CIRC[k - 1]); k += 1; want_label = False
            else:
                if w in CIRC: k = CIRC.index(w) + 2; want_label = False
                else: want_label = True
                new.append(w)
        out.append((kind, "".join(new)))
    return out

def unify_choices(segs):
    """보기 줄(①~⑤ 가 2개 이상)의 숫자 값을 모두 수식으로: '① 12 ② $14$' -> '① $12$ ② $14$'
    (어떤 값은 글자, 어떤 값은 수식으로 섞여 나오던 것을 통일)"""
    text = "".join(v for k, v in segs if k == "text")
    if sum(c in text for c in CIRC) < 2:
        return segs
    out = []
    for kind, val in segs:
        if kind != "text":
            out.append((kind, val)); continue
        pos = 0
        for m in re.finditer(r"(?<=[①②③④⑤])(\s*)(-?\d+(?:\.\d+)?)(?=\s|$|[①②③④⑤])", val):
            out.append(("text", val[pos:m.start(2)]))
            out.append(("math", m.group(2)))
            pos = m.end(2)
        out.append(("text", val[pos:]))
    return [s for s in out if s[1] != ""]


# 수식 바로 뒤에 붙은 'O' 는 대개 조사 '이' 를 OCR 이 잘못 읽은 것: "{b_n}O 모든" -> "{b_n}이 모든"
# (원점 O 처럼 진짜 O 는 앞에 띄어쓰기가 있거나 뒤에 는/를/와/가/의 가 붙음)
def o_after_math(segs):
    out = list(segs)
    for i in range(1, len(out)):
        k, v = out[i]
        if k == "text" and out[i - 1][0] == "math" and re.match(r"O(?=\s|$|[가-힣])(?![는를와가의])", v):
            nxt_math = i + 1 < len(out) and out[i + 1][0] == "math"
            out[i] = ("text", "이" + (v[1:] if v[1:] or not nxt_math else " "))
    return out


# 숫자 0 과 알파벳 O 구분: 0(영) 뒤에는 은/을/과/이, O(오) 뒤에는 는/를/와/가 가 붙는다
_ZERO_AS_O = re.compile(r"(?<![0-9A-Za-z.])0(?=\s?[는를와가](?![가-힣]*\d))")


def zero_to_o(segs):
    return [(k, _ZERO_AS_O.sub("O", v) if k == "text" else v) for k, v in segs]


SINGLE = re.compile(r"(?<![A-Za-z가-힣])([A-Za-z])(?=[가-힣]|[\s,.)]|$)")

def single_letters(segs):
    """글자 속 한 글자 영문(변수)을 수식으로 바꾼다: '접선을l이라' -> 접선을 $l$이라"""
    out = []
    for kind, val in segs:
        if kind != "text":
            out.append((kind, val)); continue
        pos = 0
        for m in SINGLE.finditer(val):
            if m.start() > pos: out.append(("text", val[pos:m.start()]))
            out.append(("math", m.group(1))); pos = m.end()
        if pos < len(val): out.append(("text", val[pos:]))
    return out

def postprocess(lines):
    res = []
    for segs in lines:
        segs = [(k, clean_latex(v) if k == "math" else v) for k, v in segs]
        segs = fix_choices(segs)
        segs = single_letters(segs)
        res.append(segs)
    return res


# ---- Pix2Text 표기를 흔한 LaTeX 로 바꾸기 (latex2hwp 가 알아듣도록) ----
def _group(s, i):
    """s[i] 부터 공백을 건너뛰고 {…} 또는 토큰 하나를 읽어 (내용, 끝 위치) 반환"""
    while i < len(s) and s[i] == " ": i += 1
    if i >= len(s): return "", i
    if s[i] == "{":
        d = 0
        for j in range(i, len(s)):
            d += s[j] == "{"; d -= s[j] == "}"
            if d == 0: return s[i + 1:j].strip(), j + 1
        return s[i + 1:].strip(), len(s)
    if s[i] == "\\":
        m = re.match(r"\\([A-Za-z]+|.)", s[i:])
        return m.group(0), i + len(m.group(0))
    return s[i], i + 1

def _rewrite(s, cmd, fn, nargs):
    while True:
        m = re.search(r"\\" + cmd + r"(?![A-Za-z])", s)
        if not m: return s
        args, j = [], m.end()
        for _ in range(nargs):
            a, j = _group(s, j); args.append(a)
        s = s[:m.start()] + fn(*args) + s[j:]

def normalize_p2t(s: str) -> str:
    s = re.sub(r"\\mathop\s*\{\s*([^{}]*?)\s*\}", r"\1", s)
    s = re.sub(r"\\mathop\s*(?=[=+\-<>])", "", s)
    s = re.sub(r"\^\s*\{\s*\^\s*(\w)\s*\}", r"^{\1}", s)
    # \root n \of {x} -> \sqrt[n]{x}
    s = re.sub(r"\\root\s*(\S+)\s*\\of\s*", r"\\sqrt[\1]", s)
    def under(a, b):
        mo = re.fullmatch(r"\\overset\s*(.*)", b.strip(), re.S)
        if mo:
            sup, k = _group(mo.group(1), 0); base, _ = _group(mo.group(1), k)
            return f"{base}_{{{a}}}^{{{sup}}}"
        return f"{b}_{{{a}}}" if b.startswith("\\") else f"{{{b}}}_{{{a}}}"
    def over(a, b):
        mo = re.fullmatch(r"\\underset\s*(.*)", b.strip(), re.S)
        if mo:
            sub, k = _group(mo.group(1), 0); base, _ = _group(mo.group(1), k)
            return f"{base}_{{{sub}}}^{{{a}}}"
        mo = re.fullmatch(r"[_^]\s*(.*)", b.strip(), re.S)
        if mo:  # \overset{x}{_ 0}: 밑글자 없이 첨자만 있는 엉터리 (적분 구간에서 나옴) → 첨자 내용만
            return _group(mo.group(1), 0)[0]
        if re.match(r"\\(sum|prod|int|lim|bigcup|bigcap)(?![A-Za-z])", b.strip()):
            return f"{b.strip()}^{{{a}}}"
        return f"\\overset{{{a}}}{{{b}}}"
    s = _rewrite(s, "underset", under, 2)
    if "\\overset" in s:
        s = re.sub(r"\\overset(?=\s*\{)", r"\\OVERSET", s)
        s = _rewrite(s, "OVERSET", over, 2)
        s = s.replace("\\overset", "\\overset")
    # 왼쪽 중괄호 + array/matrix → cases (구간별 함수), cases 속 빈 줄 제거
    s = brace_to_cases(s)
    s = stacked_to_frac(s)
    s = re.sub(r"\\begin\{cases\}(.*?)\\end\{cases\}", lambda m: "\\begin{cases}" + _rows(m.group(1)) + "\\end{cases}",
               s, flags=re.S)
    # 식 전체를 감싼 { … } 제거
    t = s.strip()
    while t.startswith("{"):
        g, e = _group(t, 0)
        if e != len(t): break
        t = g
    # \boldsymbol{a} -> a
    t = re.sub(r"\\boldsymbol\s*\{\s*([^{}]*?)\s*\}", r"\1", t)
    return t


# 수식 끝에 '이'가 기호처럼 잘못 붙어 나오는 흔한 모양 (o| , ∘[ , Φ| …)
_TAIL_I = re.compile(r"\s*(?:\\circ|\\Phi|\\phi|o|0|\\diamond)\s*(?:\\[,;:! ]\s*)*(?:\^\s*\{[^{}]*\}\s*)?(?:[\[\]|]|\\rceil|\\rfloor)\s*$")


def split_tail(latex: str) -> tuple[str, str]:
    """수식 끝에 붙은 '이'를 떼어 (수식, 뒤에 붙일 글자) 로 돌려준다."""
    m = _TAIL_I.search(latex)
    if m and m.start() > 0:
        return latex[:m.start()].rstrip(), "이"
    return latex, ""


# 수식 한가운데 끼어 든 '이' / '이고': "( 1 / 5 ) ^ { x - 3 } \diamond ] \pm f ( f ( x ) ) = 3 x"
# (글자 '이고' 를 사이에 둔 두 수식을 수식 검출이 하나로 잡은 경우)
_MID_I = re.compile(r"\s*(?:\\circ|\\Phi|\\phi|\\diamond|\\Diamond)\s*(?:\\!\s*)?(?:\\right\s*)?(?:\\?[\]|]|\\rceil|\\rfloor)\s*(?P<go>\\pm\s*)?")


def unwrap_single_row(latex: str) -> str:
    """한 줄짜리 aligned/array 를 풀어 칸을 이어 붙인다: \\begin{aligned} {A} & {{} B} \\\\ \\end{aligned} -> A B"""
    m = re.fullmatch(r"\s*\\begin\{(aligned|array)\}(?:\s*\{[lcr\s]*\})?(.*?)\\end\{\1\}\s*", latex, re.S)
    if not m:
        return latex
    rows = [r for r in re.split(r"\\\\", m.group(2)) if re.sub(r"[{}&\s]", "", r)]
    if len(rows) != 1 or "\\begin" in rows[0]:
        return latex
    cells = []
    for c in rows[0].split("&"):
        c = c.strip()
        while c.startswith("{") and c.endswith("}"):
            g, e = _group(c, 0)
            if e != len(c):
                break
            c = g.strip()
        c = re.sub(r"^\{\s*\}\s*", "", c)
        if c:
            cells.append(c)
    return " ".join(cells)


def split_i(latex: str) -> list[tuple[str, str]]:
    """수식 속 '이'(이고) 모양 찌꺼기에서 수식을 나눈다. 결과 [(kind, val)] — kind 는 math/text.
    통째로 찌꺼기면 글자 '이' 하나 (예: 이웃한 → $\\circ ]$웃한)"""
    if _TAIL_I.fullmatch(" " + latex.strip()) or re.fullmatch(r"\s*(?:\\circ|\\diamond)\s*\]\s*", latex):
        return [("text", "이")]
    latex = unwrap_single_row(latex)
    out, pos = [], 0
    for m in _MID_I.finditer(latex):
        if m.start() == 0:
            continue
        head = re.sub(r"\\[{}]", "", latex[:m.start()])
        if head.count("{") != head.count("}") or head.count("\\begin") != head.count("\\end"):
            continue  # 괄호·표 안에서 나누면 수식이 깨짐
        before = latex[pos:m.start()].strip()
        if before:
            out.append(("math", before))
        out.append(("text", "이고" if m.group("go") else "이"))
        pos = m.end()
    rest = latex[pos:].strip()
    if rest:
        out.append(("math", rest))
    if len(out) > 1:  # 나눈 조각 앞뒤의 공백 명령(\, \ ~) 정리
        sp = r"(?:\s|~|\\[,;:! ])+"
        out = [(k, re.sub(rf"^{sp}|{sp}$", "", v) if k == "math" else v) for k, v in out]
        out = [(k, v) for k, v in out if v]
    return out or [("math", latex)]


# ---- 왼쪽 중괄호 + 표(array/matrix/aligned) → cases (구간별 함수) ----
# 중괄호 + 행렬은 수능 문제에 거의 나오지 않으므로, 왼쪽 중괄호 뒤의 표는 구간 중괄호로 본다.
# 단, 오른쪽 중괄호(\\right\\})까지 있으면 집합/행렬로 보고 그대로 둔다.
_BRACE_START = re.compile(
    r"(\{\s*)?(?:\\left|\\[Bb]igg?l?|\\[Bb]igl?)?\s*\\\{\s*(\}\s*)?(?:\\[!,;:]\s*)*(\{\s*)?\\begin\{(array|matrix|aligned)\}")


def _rows(body: str) -> str:
    """표 내용 → cases 내용: 열 지정 { l l } 과 빈 줄({ } & { }) 제거"""
    body = re.sub(r"^\s*\{[lcr\s|]*\}", "", body)
    rows = [r.strip() for r in re.split(r"\\\\", body)]
    keep = [r for r in rows if re.sub(r"[{}&\s]|\\[,;:! ]|\\q?quad", "", r)]
    return " \\\\ ".join(keep)


# 괄호 바로 안에 있을 때만 (두 줄짜리 식을 쌓은 표는 그대로): ( \begin{array} … \end{array} )
_STACK = re.compile(r"(?<=\()(\s*)\\begin\{(array|matrix)\}(?:\s*\{\s*[lcr]?\s*\})?(.*?)\\end\{\2\}(?=\s*(?:\\right\s*)?\))",
                    re.S)


def stacked_to_frac(s: str) -> str:
    """한 칸짜리 두 줄 표 → 분수: 인식기가 분수 막대를 못 보고 위아래로 쌓은 표로 냄
    f \\left( \\begin{array}{c} {1} \\\\ {k^3} \\end{array} \\right) -> f \\left( \\frac{1}{k^3} \\right)"""
    def rep(m):
        body = m.group(3)
        if "&" in body or "\\begin" in body:
            return m.group(0)
        rows = [r.strip() for r in re.split(r"\\\\", body)]
        rows = [r for r in rows if re.sub(r"[{}\s]", "", r)]
        if len(rows) != 2:
            return m.group(0)
        return "%s\\frac{%s}{%s}" % (m.group(1), rows[0], rows[1])
    return _STACK.sub(rep, s)


def brace_to_cases(s: str) -> str:
    pos = 0
    while True:
        m = _BRACE_START.search(s, pos)
        if not m:
            return s
        env = m.group(4)
        tok = re.compile(r"\\(begin|end)\{" + env + r"\}")
        depth, i = 1, m.end()
        while depth:
            t = tok.search(s, i)
            if not t:
                return s
            depth += 1 if t.group(1) == "begin" else -1
            i = t.end()
        body = s[m.end():i - len("\\end{%s}" % env)]
        j = i
        # \begin 앞에 연 { 와, 중괄호를 감싼 { (닫는 } 가 \{ 바로 뒤에 없을 때) 의 짝을 닫음
        for opened in (m.group(3), m.group(1) if not m.group(2) else None):
            if opened:
                t = re.compile(r"\s*\}").match(s, j)
                if t:
                    j = t.end()
        r = re.compile(r"\s*\\right\s*(\.|\\\}|\\rbrace)").match(s, j)
        if r and r.group(1) != ".":
            pos = m.end()
            continue
        if r:
            j = r.end()
        new = "\\begin{cases}" + _rows(body) + "\\end{cases}"
        s = s[:m.start()] + new + s[j:]
        pos = m.start() + len(new)


# ------------------------------------------------------------ 알파벳(점 이름 등) 표기 통일
_FONT_CMD = re.compile(r"\\(mathbf|mathrm|mathit|mathsf|textbf|textit|textrm|boldsymbol|bm|operatorname\*?)\s*(?=\{)")
_FUNCS = {"ln", "log", "sin", "cos", "tan", "lim", "max", "min", "exp", "sec", "csc", "cot"}
_UPPER_RUN = re.compile(r"(?<![\\A-Za-z])([A-Z](?:\s*[A-Z])*)(?![A-Za-z])")


def _unwrap_fonts(s: str) -> str:
    """\\mathbf{A B}, \\mathrm{AB=5}, \\textit{C} 같은 글꼴 묶음을 벗김. 묶음 안이 함수 이름이면 \\ln 처럼"""
    for _ in range(50):
        m = _FONT_CMD.search(s)
        if not m:
            break
        inner, end = _group(s, m.end())
        name = re.sub(r"\\[,;:! ]|~|\s", "", inner)
        rep = "\\" + name + " " if name in _FUNCS else inner
        s = s[:m.start()] + " " + rep + " " + s[end:]
    return s


def style_letters(latex: str, bold: bool, italic: bool) -> str:
    """수식 속 대문자(점·집합 이름 A, AB, P 등)의 글꼴을 하나로: bold 굵게, italic 기울임."""
    s = _unwrap_fonts(latex)

    def wrap(m):
        t = re.sub(r"\s+", "", m.group(1))
        if not italic:
            t = "\\mathrm{" + t + "}"
        if bold:
            t = "\\mathbf{" + t + "}"
        return t
    if bold or not italic:
        s = _UPPER_RUN.sub(wrap, s)
    return re.sub(r"\s{2,}", " ", s).strip()


_TEXT_UPPER = re.compile(r"(?<![A-Za-z0-9])([A-Z]{1,4})(?![A-Za-z])")


def letters_to_math(segs):
    """글자 속 대문자 묶음(삼각형 ABC, 점 D)을 수식으로 바꾼다 (지문마다 글자/수식이 섞여 나오는 것을 통일)."""
    out = []
    for k, v in segs:
        if k != "text" or not _TEXT_UPPER.search(v):
            out.append((k, v))
            continue
        pos = 0
        for m in _TEXT_UPPER.finditer(v):
            if m.start() > pos:
                out.append(("text", v[pos:m.start()]))
            out.append(("math", m.group(1)))
            pos = m.end()
        if pos < len(v):
            out.append(("text", v[pos:]))
    return out


# ------------------------------------------------------------ 선지 번호 ①~⑤ 차례 맞추기
_PUNCT_MARK = set("]|)[(!lI")
_ROUND_MARK = {"D", "O", "Q", "C", "G", "o", "0", "\\bigcirc", "\\circ", "\\odot", "\\ominus", "\\otimes"}


def _choice_tokens(segs):
    """선지 줄 → [(종류, 값, 앞에 띄어쓰기 있었나)]. 종류: mark(①~⑤), text, math"""
    toks, space = [], True
    for k, v in segs:
        if k == "math":
            # 수식 속 ⊕, \textcircled{…} 는 선지 번호(②)를 수식으로 잘못 읽은 것
            parts = [p for p in re.split(r"\s*(?:\\[ ,;:!]\s*)*\\(?:oplus|bigoplus)\s*", _circled_to_oplus(v))
                     if p.strip() and not re.fullmatch(r"(?:\s|\\[ ,;:!])*", p)]
            for i, p in enumerate(parts):  # 수식 속 ⊕ 는 ② 를 잘못 읽은 것
                if i:
                    toks.append(("mark", "⊕", True))
                toks.append(("math", p.strip(), space or i > 0))
                space = False
            continue
        for m in re.finditer(r"\s+|[①-⑤]|[^\s①-⑤]+", v):
            t = m.group(0)
            if t.isspace():
                space = True
                continue
            toks.append(("mark" if t in CIRC else "text", t, space))
            space = False
    return toks


def _circled_to_oplus(v):
    """\\textcircled{…} (중괄호 겹침 포함) 를 \\oplus 로 (선지 번호 자리 표시)"""
    out, k = [], 0
    for m in re.finditer(r"\\textcircled\s*", v):
        if m.start() < k:
            continue
        e = m.end()
        if e < len(v) and v[e] == "{":
            depth = 0
            for q in range(e, len(v)):
                depth += {"{": 1, "}": -1}.get(v[q], 0)
                if depth == 0:
                    e = q + 1
                    break
        elif e < len(v):
            e += 1
        out.append(v[k:m.start()] + " \\oplus ")
        k = e
    return "".join(out) + v[k:]


_NUM_UNIT = re.compile(r"(?:^|(?<=[①-⑤]))\s*[-−]?\d+(?:\.\d+)?\s?([가-힣]{1,3})(?=\s|$|[①-⑤])")


def unify_choice_text(lines):
    """한 문제의 선지 값 꼴 맞추기: 어떤 선지는 '6개' 처럼 글자로, 어떤 선지는 '$9$개' 처럼 수만 수식으로 읽혀
    섞이면 글자로 통일 (단위가 붙은 수는 글자로 읽은 쪽이 원본과 같은 꼴). 글자로 읽힌 선지가 쓴 단위 뒤의
    수식이 평범한 수일 때만 바꾼다. lines: [segs, …]"""
    units = set()
    for segs in lines:
        for k, v in segs:
            if k == "text":
                units |= {m.group(1) for m in _NUM_UNIT.finditer(v)}
    if not units:
        return lines
    out = []
    for segs in lines:
        segs = list(segs)
        new = []
        i = 0
        while i < len(segs):
            k, v = segs[i]
            num = re.sub(r"\\[ ,;:!]|\s", "", v) if k == "math" else ""
            prev = new[-1][1] if new and new[-1][0] == "text" else ""
            nxt = segs[i + 1] if i + 1 < len(segs) else None
            if k == "math" and re.fullmatch(r"-?\d+(?:\.\d+)?", num) and re.search(r"[①-⑤]\s*$", prev) \
                    and nxt and nxt[0] == "text" and any(re.match(re.escape(u) + r"(?=\s|$|[①-⑤])", nxt[1]) for u in units):
                new[-1] = ("text", prev + num + nxt[1])
                i += 2
                continue
            new.append((k, v))
            i += 1
        out.append(new)
    return out


def fix_choice_numbers(lines):
    """한 문제의 선지 줄들(1~3줄) 번호를 바로잡는다. 선지는 ① 부터 차례로 나오므로
    - 숫자(2, 4)나 ']' 로 읽힌 번호, 수식 속 ⊕ 로 읽힌 ② 를 번호로 되돌리고
    - 번호 없이 값이 이어지면(번호가 빠짐) 빠진 번호를 채우고, '49' 처럼 번호와 값이 붙은 것을 나눔
    - 차례에 안 맞는 번호는 잘못 읽은 것으로 보고 앞 번호 + 1 로
    번호가 차례대로 1~5 안에 들어맞을 때만 바꾸고, 아니면 그대로. lines: [segs, …] (줄 나눔은 그대로)"""
    entries = []  # [줄 번호, 번호 또는 None, 값 segs]
    for li, segs in enumerate(lines):
        toks = _choice_tokens(segs)
        cur = None
        for i, (kind, val, sp) in enumerate(toks):
            nxt = toks[i + 1] if i + 1 < len(toks) else None
            last = max([e[1] for e in entries if e[1]] + [len(entries)]) if entries else 0
            at_start = cur is None or bool(cur[2])  # 번호가 올 자리 (줄 처음이거나 앞 선지 값 뒤)
            if kind == "mark":
                cur = [li, CIRC.index(val) + 1 if val in CIRC else None, []]; entries.append(cur)
                continue
            if kind == "text" and at_start and nxt is not None and nxt[0] != "mark":
                if re.fullmatch(r"[1-5]", val) and int(val) > last:
                    cur = [li, int(val), []]; entries.append(cur)
                    continue
                m = re.fullmatch(r"\(?([1-5])[)\]]", val)  # '2)' '(2)': 동그라미를 괄호로 읽음 (값에는 이런 꼴이 없음)
                if m and int(m.group(1)) == last + 1:
                    cur = [li, int(m.group(1)), []]; entries.append(cur)
                    continue
                if val in _PUNCT_MARK and cur is None:
                    cur = [li, None, []]; entries.append(cur)
                    continue
            if kind == "math" and val.strip() in _ROUND_MARK and cur is not None and cur[2] and sp \
                    and nxt is not None and nxt[0] != "mark":  # 동그라미 번호를 D, O 같은 글자로 읽음
                cur = [li, None, []]; entries.append(cur)
                continue
            if kind == "text" and val in _PUNCT_MARK and cur is not None and not cur[2] \
                    and nxt is not None and nxt[0] != "mark":  # '③ ( 0' 의 '(' 같은 부스러기
                continue
            if kind == "text" and at_start and cur is not None and re.fullmatch(r"[1-5]\d+", val) \
                    and int(val[0]) == last + 1:  # '49' = ④ 9
                cur = [li, int(val[0]), [("math", val[1:])]]; entries.append(cur)
                continue
            if cur is None or (cur[2] and sp and not (cur[2][-1][0] == "text" and cur[2][-1][1].endswith(","))):  # 번호 없이 값이 또 나옴: 번호가 빠진 선지
                cur = [li, None, []]; entries.append(cur)
            if cur[2]:
                if sp:
                    cur[2].append(("text", " "))
            if kind == "text" and re.fullmatch(r"[-−]?\d+(?:\.\d+)?", val):
                kind = "math"  # 번호가 빠지며 글자로 남은 숫자 값은 다른 선지처럼 수식으로
            cur[2].append((kind if kind == "math" else "text", val.replace("−", "-") if kind == "math" else val))
    if len(entries) < 2 or not all(e[2] for e in entries):
        return lines
    # 번호 매기기: 차례에 안 맞는 번호는 버리고, 빈 번호는 앞 번호 + 1 (다음 번호와 겹치면 포기)
    filled = False
    nums, prev = [], 0
    if len(entries) == 5 and sum(1 for e in entries if e[1] is not None) >= 3:
        entries = [[li, None, v] for li, _, v in entries]  # 선지 다섯 개가 다 있으면 번호는 ①~⑤ 차례 (③③ 처럼 잘못 읽은 번호)
    for li, n, _ in entries:
        if n is not None and n <= prev:
            n = None
        nums.append(n if n is not None else None)
        prev = n if n is not None else prev + 1
    prev = 0
    for k, n in enumerate(nums):
        if n is None:
            n = prev + 1
            nxt = next((m for m in nums[k + 1:] if m is not None), None)
            if nxt is not None and n >= nxt:
                return lines
            nums[k], filled = n, True
        prev = nums[k]
    if filled and nums != list(range(1, len(nums) + 1)):
        return lines  # 빠진 선지가 있는데 번호도 채워야 하면 어느 번호인지 알 수 없음
    if nums[-1] > 5 or nums != sorted(set(nums)) or len(nums) < 4 and nums[-1] < 4:
        return lines
    out = [[] for _ in lines]
    for (li, _, vals), n in zip(entries, nums):
        if out[li]:
            out[li].append(("text", " "))
        out[li].append(("text", CIRC[n - 1] + " "))
        out[li] += vals
    res = []
    for segs in out:
        merged = []
        for k, v in segs:
            if merged and merged[-1][0] == k == "text":
                merged[-1] = ("text", merged[-1][1] + v)
            else:
                merged.append((k, v))
        res.append(merged)
    return [r for r in res if r]


# ------------------------------------------------------------ 콤마로 이어진 수식 나누기
_SP_EDGE = r"(?:\s|~|\\[,;:! ]|\\q?quad)*"


def split_commas(latex: str):
    """'AB=2, AC=3' 처럼 괄호 밖 콤마로 이어진 수식을 [수식, ', ', 수식] 조각으로 나눈다.
    괄호·중괄호 안의 콤마((1, 2), \\{1, 2\\}, {,})와 여러 줄 수식(\\begin)은 그대로. 결과: [(종류, 값)]"""
    if "," not in latex or "\\begin" in latex:
        return [("math", latex)]
    parts, depth, start, i = [], 0, 0, 0
    while i < len(latex):
        c = latex[i]
        if c == "\\":
            nm = re.match(r"\\([{}]|[A-Za-z]+)", latex[i:])
            if nm and nm.group(1) in ("{", "lbrace", "langle"):
                depth += 1
            elif nm and nm.group(1) in ("}", "rbrace", "rangle"):
                depth -= 1
            i += len(nm.group(0)) if nm else 2
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            parts.append(latex[start:i]); start = i + 1
        i += 1
    parts.append(latex[start:])
    parts = [re.sub("^" + _SP_EDGE + "|" + _SP_EDGE + "$", "", p) for p in parts]
    if len(parts) < 2 or any(not p for p in parts) or depth != 0:
        return [("math", latex)]
    out = []
    for k, p in enumerate(parts):
        if k:
            out.append(("text", ", "))
        out.append(("math", p))
    return out
