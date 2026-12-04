"""학생 필기 지우기 (규칙 방식, 모델 없음). 옵션이 켜졌을 때만 부른다.

원인별로 나눈 일반 규칙만 쓴다 (특정 시험지·문제에 맞춘 규칙 없음):
  1) 종이색·그림자 맞추기: 글자를 지운 바탕을 추정해 나눔 → 바탕이 흰색이 됨 (판단에만 쓰고, 안 지운 픽셀은 원래 값 그대로)
  2) 색 펜 (파랑·빨강·초록 …): 인쇄 잉크는 무채색이라 세 색 채널이 함께 어두워지고, 색 펜은 적어도 한 채널이 밝다.
     채도가 높은 픽셀은 '가장 밝은 채널' 값으로 바꾼다 → 펜만 있는 곳은 바탕색, 펜이 인쇄 글자 위에 겹친 곳은
     인쇄가 그대로 남는다.
  3) 연필 (흐린 회색 획): 인쇄 글자는 가운데가 진하고 가장자리만 회색(안티에일리어싱)이다. 진한 심 근처가 아닌
     흐린 회색 획은 지운다. 회색 칠(그래프 넓이 음영 등)은 흐린 픽셀이 빽빽하게 모여 있으므로 지키고,
     인쇄된 가는 직선(보조선)도 지킨다.
검정 펜·진한 연필처럼 인쇄와 같은 진하기의 필기는 규칙으로 가를 수 없어 남긴다 (v2.1.0 분할 모델 몫).
"""
from __future__ import annotations

import numpy as np
from PIL import Image

CHROMA = 48        # 바탕을 맞춘 뒤 채널 차이(0~255)가 이보다 크면 색 펜
CORE = 110         # 이보다 진하면 인쇄 글자 심 (연필은 대개 더 흐림)
THICK = 0.35        # 색 덩어리 반두께가 글자 높이의 이 배수보다 크면 인쇄된 색 칠로 봄 (펜 획은 가늘다)
PAPER = 150        # 색 펜 픽셀의 가장 밝은 채널이 이보다 밝으면 밑에 인쇄 없음
LIGHT = 205        # 이보다 진하면 잉크
SIZE = 2.0         # 흐린 획 덩어리가 글자 높이의 이 배수보다 커야 연필로 봄
FILL = 0.45        # 주변 칸에서 흐린 잉크 비율이 이보다 높으면 회색 칠로 보고 지킴


_detector = None   # 그림·표 찾기 (figures.FigureDetector). 인식기를 불러올 때 정해 둠


def use_detector(det):
    global _detector
    if det is not None:
        _detector = det


def clean(img: Image.Image) -> Image.Image:
    """그림·표 상자를 찾아 지키면서 필기를 지움 (쪽 그림·캡처 그림 공통)"""
    protect = None
    if _detector is not None:
        try:
            protect = [f["box"] for f in _detector(img)]
        except Exception:  # noqa: BLE001  그림 찾기가 실패해도 지우기는 함 (연필 규칙만 조금 덜 안전)
            protect = None
    return erase(img, protect)


def _cv2():
    import cv2
    return cv2


def background(a: np.ndarray) -> np.ndarray:
    """채널마다 바탕(종이) 밝기 추정: 큰 최대값 필터로 글자를 지우고 흐리게"""
    cv2 = _cv2()
    h, w = a.shape[:2]
    k = max(15, (min(h, w) // 40) | 1)
    ker = cv2.getStructuringElement(cv2.MORPH_RECT, (k, k))
    bg = cv2.dilate(a, ker)
    bg = cv2.blur(bg, (k, k))
    return np.maximum(bg, 1)


def erase(img: Image.Image, protect=None, color: bool = True, pencil: bool = True, return_mask: bool = False):
    """필기를 지운 그림 (RGB). return_mask 면 (그림, 지운 픽셀 마스크).
    protect: 그림·표 상자 [x0, y0, x1, y1] 목록 – 인쇄된 흐린 곡선(동전 테두리, 그래프)이 있을 수 있어 연필 규칙을 쓰지 않음"""
    cv2 = _cv2()
    src = np.asarray(img.convert("RGB"))
    a = src.astype(np.float32)
    bg = background(a)
    n = np.clip(a / bg * 255.0, 0, 255)          # 종이 = 255
    out = a.copy()
    removed = np.zeros(src.shape[:2], bool)
    touched = False

    gray = n.mean(2)
    if color:
        chroma = n.max(2) - n.min(2)
        colored = chroma > CHROMA
        strong = colored.copy()
        # 색 펜 획 가장자리(채도는 낮지만 펜 색이 묻은 픽셀)까지: 색 픽셀 1칸 주변 중 조금이라도 색이 있는 곳
        near = cv2.dilate(colored.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
        colored |= near & (chroma > CHROMA * 0.4)
        # 굵게 칠한 색(인쇄된 색 상자·색 그림)은 지킴: 펜 획은 가늘다
        if colored.any():
            dist = cv2.distanceTransform(strong.astype(np.uint8), cv2.DIST_L2, 3)
            thick = dist > max(3.0, THICK * text_height(gray < CORE))
            if thick.any():
                n_, lab, st, _ = cv2.connectedComponentsWithStats(colored.astype(np.uint8), connectivity=8)
                ids = np.unique(lab[thick])
                colored &= ~np.isin(lab, ids[ids > 0])
        if colored.any():
            mx = n.max(2)
            ys, xs = np.nonzero(colored)
            # 가장 밝은 채널 값을 바탕색에 곱해 되돌림 (인쇄가 겹친 곳은 어둡게 남음)
            v = mx[ys, xs]
            v = np.where(v > PAPER, 255.0, v)     # 펜만 있던 곳: 남은 옅은 색도 바탕으로
            out[ys, xs] = (v[:, None] / 255.0) * bg[ys, xs]
            gray = gray.copy()
            gray[ys, xs] = v
            removed[ys, xs] |= v >= 255
            touched = True

    if pencil:
        drop = pencil_strokes(gray)
        for b in protect or ():
            x0, y0, x1, y1 = (int(round(v)) for v in b)
            drop[max(0, y0 - 4):y1 + 4, max(0, x0 - 4):x1 + 4] = False
        if drop.any():
            ys, xs = np.nonzero(drop)
            out[ys, xs] = bg[ys, xs]
            removed |= drop
            touched = True
    # 바꾼 픽셀이 없으면 원래 그림 그대로 (깨끗한 시험지는 한 픽셀도 바뀌지 않게)
    res = Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8)) if touched else img.convert("RGB")
    return (res, removed) if return_mask else res


def text_height(core: np.ndarray) -> float:
    """인쇄 글자 높이 (진한 심 덩어리 높이의 75% 백분위: 한글은 획이 나뉘어 낱덩어리가 작음)"""
    cv2 = _cv2()
    n, _, st, _ = cv2.connectedComponentsWithStats(core.astype(np.uint8), connectivity=8)
    hs = st[1:, cv2.CC_STAT_HEIGHT]
    ws = st[1:, cv2.CC_STAT_WIDTH]
    ok = (hs >= 6) & (hs <= 80) & (ws <= hs * 3)
    return float(np.percentile(hs[ok], 75)) if ok.sum() >= 5 else 20.0


def pencil_strokes(gray: np.ndarray) -> np.ndarray:
    """연필 획 마스크: 진한 심과 떨어진 흐린 잉크가 글자보다 크게 이어진 것.
    (흐린 덩어리 전체를 연필로 보면 그래프의 가는 곡선까지 지워져서 쓰지 않음 – 2026-12-04 조정 세트에서 인쇄 손상 3.7%)
    인쇄의 가는 획(등호, 분수선, 원문자 테두리 …)은 심이 없을 수 있지만 글자 하나보다 작거나 곧은 선이라 남긴다."""
    cv2 = _cv2()
    core = gray < CORE
    ink = gray < LIGHT
    near_core = cv2.dilate(core.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
    drop = np.zeros_like(ink)
    if ink.sum() < 20:
        return drop
    lh = text_height(core)
    k = max(9, int(lh) | 1)
    dens = cv2.blur(ink.astype(np.float32), (k, k))
    fill = dens > FILL                          # 회색 칠 안은 지킴
    light = ink & ~near_core & ~fill
    n, lab, st, _ = cv2.connectedComponentsWithStats(light.astype(np.uint8), connectivity=8)
    for i in range(1, n):
        x, y, bw, bh, area = st[i]
        if max(bw, bh) < SIZE * lh or area < 10:
            continue
        part = lab[y:y + bh, x:x + bw] == i
        pts = np.column_stack(np.nonzero(part)[::-1]).astype(np.float32)
        (_, _), (rw, rh), _ = cv2.minAreaRect(pts)
        if min(rw, rh) <= 4:                    # 곧은 가는 선 = 인쇄 보조선일 수 있음
            continue
        drop[y:y + bh, x:x + bw] |= part
    return drop
