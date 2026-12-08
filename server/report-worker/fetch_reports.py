"""오인식 제보를 내 컴퓨터 폴더로 내려받기 (고칠 때 시험 자료로 씀)

    set REPORT_ADMIN_TOKEN=관리토큰
    python fetch_reports.py https://hwp-math-report.<계정>.workers.dev 받을폴더 [--status new]

제보마다 <폴더>/<문제>_<번호>.png (문제 그림) 와 .json (영역·인식 결과·설명) 을 만든다. 이미 받은 것은 건너뜀.
"""
import argparse
import base64
import json
import os
import re
import urllib.parse
import urllib.request


def get(base, path, token):
    req = urllib.request.Request(base.rstrip("/") + path, headers={"Authorization": "Bearer " + token,
                                                                   "User-Agent": "hwp-math-report-fetch"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base", help="Worker 주소 (…workers.dev)")
    ap.add_argument("out", help="받을 폴더")
    ap.add_argument("--status", default="", help="new / checking / fixed / wontfix (비우면 모두)")
    a = ap.parse_args()
    token = os.environ.get("REPORT_ADMIN_TOKEN") or input("관리 토큰: ").strip()
    os.makedirs(a.out, exist_ok=True)
    items, cursor = [], None
    while True:
        j = get(a.base, "/api/list" + ("?cursor=" + urllib.parse.quote(cursor) if cursor else ""), token)
        items += j["items"]
        cursor = j.get("cursor")
        if not cursor:
            break
    n = 0
    for it in items:
        if a.status and it.get("st") != a.status:
            continue
        name = re.sub(r'[\\/:*?"<>| ]+', "_", f"{it.get('label', '')}_{it['id'][-8:]}")
        jp = os.path.join(a.out, name + ".json")
        if os.path.exists(jp):
            continue
        d = get(a.base, "/api/get?id=" + urllib.parse.quote(it["id"]), token)
        with open(os.path.join(a.out, name + ".png"), "wb") as f:
            f.write(base64.b64decode(d.pop("image")))
        with open(jp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        n += 1
    print(f"제보 {len(items)}개 중 새로 받은 것 {n}개 → {a.out}")


if __name__ == "__main__":
    main()
