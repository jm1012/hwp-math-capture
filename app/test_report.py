"""오인식 제보 내용 만들기 시험 (보내기는 HWP_REPORT_URL 이 있을 때만)

    python test_report.py                     # 내용만 검사
    HWP_REPORT_URL=http://localhost:8787/report python test_report.py   # wrangler dev 에 실제로 보냄
"""
import base64
import io
import json
import os
import tempfile

from PIL import Image, ImageDraw

import pdf_layout as L
import pdf_work as W
import report as R
from passage import Figure


def _work(tmp):
    os.makedirs(os.path.join(tmp, "crops"))
    im = Image.new("RGB", (600, 200), "white")
    ImageDraw.Draw(im).text((10, 10), "12. f(x)=x^2", fill="black")
    im.save(W.crop_path(type("w", (), {"dir": tmp})(), 0))
    p = L.Problem(num=12, page=2, col=0, blocks=[L.Block([10, 20, 610, 220], "")])
    paras = [[("text", "함수 "), ("math", r"f(x)=x^{2}"), ("text", "에 대하여")],
             [("box", "begin")], [("image", Figure(Image.new("RGB", (50, 40), "gray")))], [("box", "end")]]
    return W.Work(dir=tmp, pdf=os.path.join(tmp, "비밀_학생이름.pdf"), out="", dpi=200, probs=[p], pinfo=[0],
                  results=[paras], flags=[["unread"]], edited=[False],
                  regions=[[{"box": [40, 10, 120, 40], "kind": "math"}, {"box": [0, 0, 30, 20], "kind": "words"}]],
                  user_regions=[[]])


def test_payload():
    with tempfile.TemporaryDirectory() as tmp:
        w = _work(tmp)
        d = R.payload(w, 0, "  2번째 수식이 틀림  ", "exe")
        s = R.dumps(d)
        assert "비밀_학생이름" not in s and tmp not in s  # 파일 이름·경로는 보내지 않음
        assert d["v"] == 1 and d["app"] and d["label"] == "3쪽 12번" and d["note"] == "2번째 수식이 틀림"
        assert d["image"].startswith("iVBORw0KGgo") and d["image_size"] == [600, 200]
        assert d["result"][0][1][0] == "math" and d["result"][0][1][2]  # LaTeX 와 한글 수식 둘 다
        assert d["result"][2][0][0] == "image" and d["result"][1] == [["box", "begin"]]
        assert d["regions"][0]["kind"] == "math" and d["flags"] == ["unread"]
        assert "12. 함수" in d["result_text"]
        json.loads(s)
        # 아주 큰 그림은 줄여서 보냄
        big = R.payload(w, 0, "", "web", crop=Image.new("RGB", (5000, 1000), "white"))
        with Image.open(io.BytesIO(base64.b64decode(big["image"]))) as im:
            assert max(im.size) == R.MAX_SIDE
        assert big["image_size"] == [5000, 1000] and big["source"] == "web"
        if os.environ.get("HWP_REPORT_URL"):
            rid = R.send(d)
            assert rid.startswith("r:"), rid
            print("보냄:", rid)


def test_no_url():
    old = os.environ.pop("HWP_REPORT_URL", None)
    try:
        if not R.REPORT_URL:
            try:
                R.send({"v": 1})
            except RuntimeError as e:
                assert "준비" in str(e)
            else:
                raise AssertionError("주소 없이 보내짐")
    finally:
        if old:
            os.environ["HWP_REPORT_URL"] = old


if __name__ == "__main__":
    test_payload()
    test_no_url()
    print("ok")
