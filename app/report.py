"""오인식 제보 (v2.0.10)

확인 창에서 [오인식 제보하기]를 누르면 그 문제의 그림, AI 가 나눈 영역(수식·글·그림),
인식 결과를 개발자 서버(Cloudflare Worker, server/report-worker)로 보낸다.
exe 는 send() 로 바로 보내고, 웹은 payload() 를 만든 뒤 브라우저 fetch 로 보낸다.

보내지 않는 것: PDF 파일 이름·경로, 다른 문제, 컴퓨터 정보.
프로그램에는 비밀 키가 없다 (받는 쪽이 IP 별·하루 총량으로 횟수를 막는다).
"""
from __future__ import annotations

import base64
import io
import json
import os
import urllib.error
import urllib.request

from version import VERSION

# 제보 받는 주소. 시험할 때는 환경 변수 HWP_REPORT_URL 로 바꿀 수 있음
REPORT_URL = "https://hwp-math-report.hwp-math.workers.dev/report"

NOTICE = ("이 문제의 그림, AI 가 나눈 영역(수식·글·그림), 인식 결과, 프로그램 버전이 개발자에게 전송됩니다. "
          "PDF 파일 이름이나 다른 문제는 보내지 않습니다. 보낸 자료는 오인식을 고치는 데만 쓰고 공개하지 않습니다. "
          "시험지 그림에 이름 등 개인 정보가 보이면 보내지 마세요.")

MAX_NOTE = 1000
MAX_SIDE = 2400   # 문제 그림 긴 변 최대 (넘으면 줄여서 보냄)


def url() -> str:
    return os.environ.get("HWP_REPORT_URL") or REPORT_URL


def _png_b64(im) -> str:
    im = im.convert("RGB")
    if max(im.size) > MAX_SIDE:
        s = MAX_SIDE / max(im.size)
        im = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))))
    b = io.BytesIO()
    im.save(b, "PNG", optimize=True)
    return base64.b64encode(b.getvalue()).decode()


def _result(paras):
    """문단들 → [[["text", 글] | ["math", LaTeX, 한글 수식] | ["image", {kind, box}] | ["box", begin/end]]]"""
    from latex2hwp import latex_to_hwp
    if paras is None:
        return None
    out = []
    for para in paras:
        row = []
        for kind, v in para:
            if kind == "math":
                try:
                    h = latex_to_hwp(v)
                except Exception:  # noqa: BLE001
                    h = None
                row.append(["math", v, h])
            elif kind == "image":
                row.append(["image", {"kind": getattr(v, "kind", "image"),
                                      "size": list(v.img.size) if getattr(v, "img", None) is not None else None}])
            else:
                row.append([kind, v])
        out.append(row)
    return out


def payload(work, k: int, note: str = "", source: str = "exe", crop=None) -> dict:
    """제보 한 건. crop: 문제 그림 (없으면 작업 폴더의 crops/ 에서 읽음)"""
    import pdf_work as W
    from PIL import Image
    p = work.probs[k]
    if crop is None:
        with Image.open(W.crop_path(work, k)) as im:
            crop = im.convert("RGB")
    return {
        "v": 1,
        "app": VERSION,
        "source": source,
        "label": work.label(k),
        "num": p.num,
        "kind": p.kind,
        "page": p.page,
        "flags": work.flags[k],
        "edited": bool(work.edited[k]),
        "handwriting": bool(getattr(work, "handwriting", False)),
        "dpi": work.dpi,
        "note": (note or "").strip()[:MAX_NOTE],
        "image": _png_b64(crop),
        "image_size": list(crop.size),
        "regions": work.regions[k] if k < len(work.regions) else [],
        "user_regions": work.user_regions[k] if k < len(work.user_regions) else [],
        "result": _result(work.results[k]),
        "result_text": W.preview_text(work.results[k], p.num),
    }


def _plain(o):
    if hasattr(o, "item"):
        return o.item()
    if isinstance(o, tuple):
        return list(o)
    raise TypeError(type(o).__name__)


def dumps(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, default=_plain)


def send(data: dict, timeout: float = 30) -> str:
    """보내고 서버가 준 제보 번호를 돌려준다. 실패하면 RuntimeError (사용자에게 보일 글)"""
    if not url():
        raise RuntimeError("제보 받는 곳이 아직 준비되지 않았습니다.")
    body = dumps(data).encode("utf-8")
    req = urllib.request.Request(url(), data=body, method="POST",
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": f"hwp-math-capture/{VERSION}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            res = json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error")
        except Exception:  # noqa: BLE001
            msg = None
        raise RuntimeError(msg or f"서버 오류 ({e.code})") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise RuntimeError("서버에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요.") from e
    if not res.get("ok"):
        raise RuntimeError(res.get("error") or "보내지 못했습니다.")
    return res.get("id", "")
