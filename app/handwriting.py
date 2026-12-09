"""학생 필기 지우기 (규칙 방식, 모델 없음). 옵션이 켜졌을 때만 부른다.

원인별로 나눈 일반 규칙만 쓴다 (특정 시험지·문제에 맞춘 규칙 없음):
  1) 종이색·그림자 맞추기: 글자를 지운 바탕을 추정해 나눔 → 바탕이 흰색이 됨 (판단에만 쓰고, 안 지운 픽셀은 원래 값 그대로)
  2) 색 펜 (파랑·빨강·초록 …): 인쇄 잉크는 무채색이라 세 색 채널이 함께 어두워지고, 색 펜은 적어도 한 채널이 밝다.
     채도가 높은 픽셀은 '가장 밝은 채널' 값으로 바꾼다 → 펜만 있는 곳은 바탕색, 펜이 인쇄 글자 위에 겹친 곳은
     인쇄가 그대로 남는다. 굵게 칠한 색(인쇄된 색 상자)은 지킨다.
연필·검정 펜은 지우지 않는다: 흐린 회색 획 규칙을 시험해 보니 인쇄된 가는 곡선(경우 나누기 중괄호, 그래프)까지
지워 깨끗한 쪽의 인식이 나빠지고, 일부만 지운 연필 조각 때문에 오히려 더 틀렸다 (2026-12-04 합성 시험).
이 둘은 v2.1.0 분할 모델 몫.
"""
from __future__ import annotations

import numpy as np
from PIL import Image

CHROMA = 48        # 바탕을 맞춘 뒤 채널 차이(0~255)가 이보다 크면 색 펜
CORE = 110         # 이보다 진하면 인쇄 글자 심 (글자 높이 재기용)
THICK = 0.35        # 색 덩어리 반두께가 글자 높이의 이 배수보다 크면 인쇄된 색 칠로 봄 (펜 획은 가늘다)
HALO = 170         # 펜 둘레에서 이보다 밝으면 (인쇄 없음) 번짐으로 보고 지움
PAPER = 150        # 색 펜 픽셀의 가장 밝은 채널이 이보다 밝으면 밑에 인쇄 없음


def clean(img: Image.Image) -> Image.Image:
    """쪽 그림·캡처 그림에서 필기를 지움"""
    return erase(img)


def _cv2():
    import cv2
    return cv2


def background(a: np.ndarray) -> np.ndarray:
    """채널마다 바탕(종이) 밝기 추정. 넓은 칸의 중앙값 = 종이색 (글자는 칸의 절반이 안 됨).
    최대값으로 잡으면 잡음 때문에 종이보다 밝아져 지운 자리가 흰 얼룩으로 보였음.
    글자가 빽빽한 곳(굵은 제목)은 중앙값이 어두워질 수 있어 최대값 쪽(조금 줄인 것)과 비교해 밝은 쪽을 씀"""
    cv2 = _cv2()
    h, w = a.shape[:2]
    k = max(15, (min(h, w) // 40) | 1)
    u8 = np.clip(a, 0, 255).astype(np.uint8)
    med = cv2.medianBlur(u8, min(k, 31) | 1).astype(np.float32)
    ker = cv2.getStructuringElement(cv2.MORPH_RECT, (k, k))
    hi = cv2.blur(cv2.dilate(a, ker), (k, k)) * 0.93
    return np.maximum(np.maximum(med, hi), 1)


def erase(img: Image.Image, return_mask: bool = False):
    """필기를 지운 그림 (RGB). return_mask 면 (그림, 지운 픽셀 마스크)"""
    cv2 = _cv2()
    src = np.asarray(img.convert("RGB"))
    a = src.astype(np.float32)
    bg = background(a)
    n = np.clip(a / bg * 255.0, 0, 255)          # 종이 = 255
    removed = np.zeros(src.shape[:2], bool)
    chroma = n.max(2) - n.min(2)
    strong = chroma > CHROMA
    if not strong.any():                         # 색이 없으면 원래 그림 그대로 (깨끗한 시험지는 한 픽셀도 안 바뀜)
        res = img.convert("RGB")
        return (res, removed) if return_mask else res
    # 색 펜 획 가장자리(채도는 낮지만 펜 색이 묻은 픽셀)까지
    near = cv2.dilate(strong.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
    colored = strong | (near & (chroma > CHROMA * 0.4))
    # 굵게 칠한 색(인쇄된 색 상자·색 그림)은 지킴: 펜 획은 가늘다
    dist = cv2.distanceTransform(strong.astype(np.uint8), cv2.DIST_L2, 3)
    thick = dist > max(3.0, THICK * text_height(n.mean(2) < CORE))
    if thick.any():
        _, lab, _, _ = cv2.connectedComponentsWithStats(colored.astype(np.uint8), connectivity=8)
        ids = np.unique(lab[thick])
        colored &= ~np.isin(lab, ids[ids > 0])
    # 인쇄된 색 줄(단 사이 세로줄, 머리말·꼬리말 가로줄)은 지킴: 쪽 길이의 1/4 넘게 곧게 이어진 가로·세로 줄은
    # 펜 획이 아니다. 지우면 단 나누기가 중앙선을 못 찾아 왼쪽·오른쪽 문제를 한 문제로 읽음
    h, w = strong.shape
    s8 = colored.astype(np.uint8)
    rule = cv2.morphologyEx(s8, cv2.MORPH_OPEN, np.ones((1, max(40, w // 4)), np.uint8)) | \
        cv2.morphologyEx(s8, cv2.MORPH_OPEN, np.ones((max(40, h // 4), 1), np.uint8))
    if rule.any():
        colored &= ~cv2.dilate(rule, np.ones((3, 3), np.uint8)).astype(bool)
    out = a.copy()
    ys, xs = np.nonzero(colored)
    # 가장 밝은 채널 값을 바탕색에 곱해 되돌림 (인쇄가 겹친 곳은 어둡게 남음)
    v = n.max(2)[ys, xs]
    v = np.where(v > PAPER, 255.0, v)            # 펜만 있던 곳: 남은 옅은 색도 바탕으로
    out[ys, xs] = (v[:, None] / 255.0) * bg[ys, xs]
    removed[ys, xs] = v >= 255
    # 펜 획 둘레의 옅은 번짐(안티에일리어싱·JPEG 얼룩): 인쇄가 없을 만큼 밝은 픽셀은 바탕으로
    if len(ys):
        halo = cv2.dilate(colored.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool) & ~colored
        halo &= n.mean(2) > HALO
        hy, hx = np.nonzero(halo)
        out[hy, hx] = bg[hy, hx]
        removed |= halo
    res = Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8)) if len(ys) else img.convert("RGB")
    return (res, removed) if return_mask else res


def text_height(core: np.ndarray) -> float:
    """인쇄 글자 높이 (진한 심 덩어리 높이의 75% 백분위: 한글은 획이 나뉘어 낱덩어리가 작음)"""
    cv2 = _cv2()
    n, _, st, _ = cv2.connectedComponentsWithStats(core.astype(np.uint8), connectivity=8)
    hs = st[1:, cv2.CC_STAT_HEIGHT]
    ws = st[1:, cv2.CC_STAT_WIDTH]
    ok = (hs >= 6) & (hs <= 80) & (ws <= hs * 3)
    return float(np.percentile(hs[ok], 75)) if ok.sum() >= 5 else 20.0
