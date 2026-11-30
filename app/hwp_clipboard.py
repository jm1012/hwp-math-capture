"""Put a Hancom Hangul (2020) equation on the clipboard so that a plain Ctrl+V in Hangul
pastes a real, editable equation object.

The clipboard gets only "HTML Format" (plus CF_UNICODETEXT if asked). It holds
Hangul's data-hwpjson payload, the format Hangul itself writes when copying.
Never set "Hwp_Native_Info": its presence makes Hangul's Paste fail.
"""
import base64
import copy
import itertools
import json
import re
import time


# Captured from Hangul 11.0.0.1623 (equation copy) with the preview PNG (pi/bi/bidt) removed.
# The equation script sits at cs/<id>/eq/sc and is the placeholder "__SCRIPT__".
JSON_TEMPLATE = '{\r"documentPr": {\r"di": "",\r"dp": {\r"dn": "test.hwp",\r"ta": 1,\r"d1": 5,\r"d2": 1,\r"dv": 0,\r"dr": 1,\r"do": 1,\r"vj": "1.1",\r"an": "Hancom Office Hangul",\r"av": "11, 0, 0, 1623",\r"ao": "WIN",\r"ab": "32",\r"ar": "LE",\r"as": "Windows_8"\r},\r"dis": false,\r"ds": {\r"ti": "",\r"la": "ko",\r"cr": "",\r"su": "",\r"de": "",\r"cd": "2026-11-13T03:51:28.355Z",\r"md": "2026-11-13T03:51:31.511Z",\r"pd": "1601-01-01T09:00:00.000Z",\r"ke": ""\r}\r},\r"dh": {\r"do": {\r"pa": 1,\r"fo": 1,\r"en": 1,\r"pi": 1,\r"tb": 1,\r"eq": 1\r},\r"fo": [ ],\r"cd": {\r"tp": 0,\r"lc": {\r"af": false,\r"ui": false,\r"fu": false,\r"dn": false,\r"ul": false,\r"el": false,\r"at": false,\r"tq": false,\r"da": false,\r"dw": false,\r"dj": false,\r"bc": false,\r"bu": false,\r"al": false,\r"ab": false,\r"ap": false,\r"an": false,\r"aa": false,\r"ds": false,\r"de": false,\r"as": false,\r"cp": false,\r"ao": false,\r"et": false,\r"ay": false,\r"am": false,\r"a1": false,\r"bt": false,\r"av": false,\r"dh": false,\r"dp": false,\r"d1": false,\r"mf": false,\r"bl": false,\r"ag": false,\r"dg": false,\r"ae": false,\r"df": false,\r"do": false,\r"dl": false,\r"di": false,\r"d2": false,\r"d3": false,\r"ob": false,\r"d4": false,\r"ev": false,\r"d5": false,\r"d6": false,\r"a2": false,\r"dc": false\r}\r},\r"ld": {\r"pa": "",\r"pi": true,\r"fo": false\r}\r},\r"bf": {\r"01DD72D6D548357000000004": {\r"id": 1,\r"td": false,\r"sh": false,\r"st": 0,\r"sc": 0,\r"si": false,\r"bt": 0,\r"bi": false,\r"cl": 0,\r"bc": false,\r"lt": 0,\r"lw": 0,\r"lc": 0,\r"rt": 0,\r"rw": 0,\r"rc": 0,\r"tt": 0,\r"tw": 0,\r"tc": 0,\r"bbt": 0,\r"bbw": 0,\r"bbc": 0,\r"dt": 1,\r"dw": 0,\r"dc": 0,\r"fi": { }\r},\r"01DD72D6D5485C8000000005": {\r"id": 2,\r"td": false,\r"sh": false,\r"st": 0,\r"sc": 0,\r"si": false,\r"bt": 0,\r"bi": false,\r"cl": 0,\r"bc": false,\r"lt": 0,\r"lw": 0,\r"lc": 0,\r"rt": 0,\r"rw": 0,\r"rc": 0,\r"tt": 0,\r"tw": 0,\r"tc": 0,\r"bbt": 0,\r"bbw": 0,\r"bbc": 0,\r"dt": 1,\r"dw": 0,\r"dc": 0,\r"fi": {\r"wb": {\r"fc": 4294967295,\r"hc": 10066329,\r"al": 0,\r"hs": -1\r}\r}\r}\r},\r"cp": {\r"01DD72D6D5485C8000000006": {\r"id": 0,\r"he": 1000,\r"tc": 0,\r"sc": 4294967295,\r"uf": false,\r"uk": false,\r"sm": 0,\r"bf": "01DD72D6D548357000000004",\r"f1": "한컴바탕",\r"t1": 1,\r"f2": "한컴바탕",\r"t2": 1,\r"f3": "함초롬바탕",\r"t3": 1,\r"f4": "한컴바탕",\r"t4": 1,\r"f5": "한컴바탕",\r"t5": 1,\r"f6": "한컴바탕",\r"t6": 1,\r"f7": "한컴바탕",\r"t7": 1,\r"r1": 100,\r"r2": 100,\r"r3": 100,\r"r4": 100,\r"r5": 100,\r"r6": 100,\r"r7": 100,\r"s1": 0,\r"s2": 0,\r"s3": 0,\r"s4": 0,\r"s5": 0,\r"s6": 0,\r"s7": 0,\r"e1": 100,\r"e2": 100,\r"e3": 100,\r"e4": 100,\r"e5": 100,\r"e6": 100,\r"e7": 100,\r"o1": 0,\r"o2": 0,\r"o3": 0,\r"o4": 0,\r"o5": 0,\r"o6": 0,\r"o7": 0,\r"it": false,\r"bo": false,\r"ut": 0,\r"us": 1,\r"uc": 0,\r"st": false,\r"ss": 1,\r"so": 0,\r"ot": 0,\r"ht": 0,\r"hc": 0,\r"hx": 0,\r"hy": 0,\r"em": false,\r"en": false,\r"su": false,\r"sb": false\r},\r"01DD72D6D5485C8000000007": {\r"id": 1,\r"he": 1000,\r"tc": 0,\r"sc": 4294967295,\r"uf": false,\r"uk": false,\r"sm": 0,\r"bf": "01DD72D6D5485C8000000005",\r"f1": "함초롬바탕",\r"t1": 1,\r"f2": "함초롬바탕",\r"t2": 1,\r"f3": "함초롬바탕",\r"t3": 1,\r"f4": "함초롬바탕",\r"t4": 1,\r"f5": "함초롬바탕",\r"t5": 1,\r"f6": "함초롬바탕",\r"t6": 1,\r"f7": "함초롬바탕",\r"t7": 1,\r"r1": 100,\r"r2": 100,\r"r3": 100,\r"r4": 100,\r"r5": 100,\r"r6": 100,\r"r7": 100,\r"s1": 0,\r"s2": 0,\r"s3": 0,\r"s4": 0,\r"s5": 0,\r"s6": 0,\r"s7": 0,\r"e1": 100,\r"e2": 100,\r"e3": 100,\r"e4": 100,\r"e5": 100,\r"e6": 100,\r"e7": 100,\r"o1": 0,\r"o2": 0,\r"o3": 0,\r"o4": 0,\r"o5": 0,\r"o6": 0,\r"o7": 0,\r"it": false,\r"bo": false,\r"ut": 0,\r"us": 1,\r"uc": 0,\r"st": false,\r"ss": 1,\r"so": 0,\r"ot": 0,\r"ht": 0,\r"hc": 0,\r"hx": 0,\r"hy": 0,\r"em": false,\r"en": false,\r"su": false,\r"sb": false\r}\r},\r"tp": {\r"01DD72D6D5485C8000000008": {\r"id": 0,\r"al": false,\r"ar": false,\r"tp": [ ]\r}\r},\r"nu": { },\r"bu": { },\r"pp": {\r"01DD72D6D5485C8000000009": {\r"id": 0,\r"ah": 0,\r"av": 0,\r"ht": 0,\r"hi": "",\r"hl": 0,\r"tp": "01DD72D6D5485C8000000008",\r"kb": 0,\r"kn": true,\r"ko": false,\r"kk": false,\r"kl": false,\r"kp": false,\r"kw": 0,\r"co": 0,\r"fl": false,\r"st": true,\r"sl": false,\r"ae": false,\r"aa": false,\r"mi": 0,\r"ml": 0,\r"mr": 0,\r"mp": 0,\r"mn": 0,\r"lt": 0,\r"lv": 160,\r"bf": "01DD72D6D548357000000004",\r"bl": 0,\r"br": 0,\r"bt": 0,\r"bb": 0,\r"bc": false,\r"bi": false\r},\r"01DD72D6D5485C800000000A": {\r"id": 1,\r"ah": 0,\r"av": 0,\r"ht": 0,\r"hi": "",\r"hl": 0,\r"tp": "01DD72D6D5485C8000000008",\r"kb": 0,\r"kn": true,\r"ko": false,\r"kk": false,\r"kl": false,\r"kp": false,\r"kw": 0,\r"co": 0,\r"fl": false,\r"st": true,\r"sl": false,\r"ae": false,\r"aa": false,\r"mi": 0,\r"ml": 0,\r"mr": 0,\r"mp": 0,\r"mn": 0,\r"lt": 0,\r"lv": 160,\r"bf": "01DD72D6D5485C8000000005",\r"bl": 0,\r"br": 0,\r"bt": 0,\r"bb": 0,\r"bc": false,\r"bi": false\r}\r},\r"st": {\r"01DD72D6D5485C800000000B": {\r"id": 0,\r"ty": 0,\r"na": "바탕글",\r"en": "Normal",\r"pp": "01DD72D6D5485C800000000A",\r"cp": "01DD72D6D5485C8000000007",\r"ns": "01DD72D6D5485C800000000B",\r"li": 1042,\r"lf": false\r}\r},\r"mp": { },\r"ro": {\r"hp": "01DD72D6D548357000000003",\r"01DD72D6D548357000000003": {\r"np": "",\r"id": 0,\r"pp": "01DD72D6D5485C8000000009",\r"si": "01DD72D6D5485C800000000B",\r"bf": 3,\r"ru": [\r{\r"cp": "01DD72D6D5485C8000000006",\r"ch": [\r{\r"cc": 2,\r"ci": 1936024420,\r"co": "01DD72D6D548357000000000"\r}\r,\r{\r"cc": 2,\r"ci": 1668246628,\r"co": "01DD72D6D548357000000001"\r}\r,\r{\r"cc": 11,\r"ci": 1701930340,\r"co": "01DD72D6D548357000000002"\r}\r,\r{\r"t": ""\r}\r]\r}\r]\r}\r},\r"sl": { },\r"cs": {\r"01DD72D6D548357000000000": {\r"cc": 2,\r"ci": 1936024420,\r"td": 0,\r"tv": false,\r"sc": 1134,\r"ts": 8000,\r"ms": "",\r"os": "",\r"gl": 0,\r"gc": 0,\r"gw": false,\r"ns": 0,\r"np": 0,\r"ni": 0,\r"nt": 0,\r"ne": 0,\r"hh": false,\r"hf": false,\r"hm": false,\r"fb": false,\r"hb": false,\r"fi": false,\r"hi": false,\r"hp": false,\r"he": false,\r"sl": false,\r"lr": 0,\r"lc": 0,\r"ld": 0,\r"ls": 0,\r"pp": {\r"ls": false,\r"wi": 59528,\r"he": 84188,\r"gt": 0,\r"ml": 8504,\r"mr": 8504,\r"mt": 5668,\r"mb": 4252,\r"mh": 4252,\r"mf": 4252,\r"mg": 0\r},\r"fn": {\r"at": 0,\r"au": "",\r"ap": "",\r"ac": ")",\r"as": false,\r"ll": -1,\r"lt": 1,\r"lw": 1,\r"lc": 0,\r"sa": 850,\r"sb": 567,\r"st": 283\r,\r"nt": 0,\r"nn": 1,\r"pp": 0,\r"pb": false\r},\r"en": {\r"at": 0,\r"au": "",\r"ap": "",\r"ac": ")",\r"as": false,\r"ll": -4,\r"lt": 1,\r"lw": 1,\r"lc": 0,\r"sa": 850,\r"sb": 567,\r"st": 0\r,\r"nt": 0,\r"nn": 1,\r"pp": 0,\r"pb": false\r},\r"pb": [\r{\r"ty": 0,\r"bf": "01DD72D6D548357000000004",\r"tb": true,\r"hi": false,\r"fi": false,\r"fa": 0,\r"ol": 1417,\r"or": 1417,\r"ot": 1417,\r"ob": 1417\r},\r{\r"ty": 1,\r"bf": "01DD72D6D548357000000004",\r"tb": true,\r"hi": false,\r"fi": false,\r"fa": 0,\r"ol": 1417,\r"or": 1417,\r"ot": 1417,\r"ob": 1417\r},\r{\r"ty": 2,\r"bf": "01DD72D6D548357000000004",\r"tb": true,\r"hi": false,\r"fi": false,\r"fa": 0,\r"ol": 1417,\r"or": 1417,\r"ot": 1417,\r"ob": 1417\r}\r],\r"mp": [ ]\r}\r,\r"01DD72D6D548357000000001": {\r"cc": 2,\r"ci": 1668246628,\r"ty": 0,\r"la": 0,\r"co": 1,\r"ss": true,\r"sg": 0,\r"lt": 0,\r"lw": 0,\r"lc": 0,\r"cs": [ ]\r}\r,\r"01DD72D6D548357000000002": {\r"cc": 11,\r"ci": 1701930340,\r"id": 1245838674,\r"zo": 0,\r"nt": 3,\r"tw": 1,\r"tf": 0,\r"lo": false,\r"swi": 9460,\r"she": 2933,\r"swr": 4,\r"shr": 2,\r"spr": false,\r"pta": true,\r"pal": false,\r"pvr": 2,\r"phr": 3,\r"pva": 0,\r"ph1": 0,\r"pvo": 0,\r"ph2": 0,\r"pfw": true,\r"pao": false,\r"pha": false,\r"ole": 56,\r"ori": 56,\r"oto": 0,\r"obo": 0,\r"ca": { },\r"sc": "수식입니다."\r,\r"eq": {\r"ve": "Equation Version 60",\r"bl": 70,\r"tc": 0,\r"bu": 1100,\r"lm": false,\r"sc": "__SCRIPT__",\r"pi": "01DD72D6D5485C800000000C.png"\r}\r}\r},\r"bi": [ ],\r"bidt": {\r"01DD72D6D5485C800000000C.png": "iVBORw0KGgoAAAANSUhEUgAAAH8AAAAoCAIAAABYVLILAAAABnRSTlMA/wD/AP83WBt9AAAACXBIWXMAAA7DAAAOwwHHb6hkAAAD+UlEQVRoge2aP5KqQBDGP7beUcCA8gRwAjQxMjWDEBOzDc1MZkI2M92IROYEeoIpAqbvMi/APyzKExUX5PmLYIpquj6bnrZ7oPtJ4qOD+MlPL/+07dBzEJmttDbbduMaH2078BREhnHnpUdP1X8V8XupfqX4JALXMAzDMNxA/LZXl+ih+pXii9XSXmuttVZTOeqE/i3UIyWUSpjv+IlqxlzC2MFStWXFWHK2+Pt0IPZN04KEbVVnauIBp5rWipFfZZkExqF3j6+F9wRubZ8q6YD6gEoxbWibLKWdc8tERKZnPvg2EYy+HrMAoBvqi1gOB08Rv2yZiEzTNAEQ5/fnfeKZzZz7vTzSAfVFLId2FriG4QbisY/5gvgFy8RnlpXXPIaVDu5OPWKD8bi8uK+n3CAopCQSXJAIKius9tWnTEJisNhqNZXLzcFxERhHrPnX3DrdVlYrJfHLls1we9rwonvFFzwbhKUvlbhrjfCptF7bUu5zHfFgY4We6U2mE6vC2NP28390WortDsUcZ1+kFC5/oph/cV1rrVVyLGkK1U5dy7d6eyyWihYVc3C4Sfz944o55a7OOc/r83iR1tHVp2jzPfzc5qGk0t1wclv+F3y1nAM68vLILwT0bZbreQuxwTgsr63mOz/J3yQyexLmi9/Txfaauba7bCod5u6C+FKydQ0FinhhhNSIReR5JfEftXwRytI0DgIAkLsdVgEmi0H85TCVv1nE6SDKHzxt9/lWf9Fey+pTJgGCBxHMTqF6E97EH8UiQkn8BiyfY4bR/kckLiUWUWgSXyL/rkgES0y2xLkKx4DMCJ5JnKtxeZs4cS01PRnFfAeAc5bY6ybi/FHfPzNQabkBp5OD6URpxXyWKKWUUszJl3KnHABXdhtDa91EVLQKcXeG9bY6xLpKL9QHCQHPeznxa9X7xdK7RCcahYD5itIDh7yvmJMnqfzieqX6pgk+AID4ZrDWaprO3BnWikFmD7fv3tTh9ENc/0NYh24eJuga++RyUr9a/BuKvzc3cax5ClUbER7tf7+pxQdx1+UE2nzvAIAEDzZtO/Xf8AcY4nvlppO1ms4s49tPttE78H+LtlPfE9j3GJ7TZWiU9qcrDUPcnWGx1VprNZVzq4HZ9/Ponfoq3e1SRQBghp8+dqlq26Vqeqe+F2kdFfoOjn2c6l0cvbZK79QvImLJ1vvO58XRa+u0vfE8jR/D4Iuj1/bpq/oJK54fTPzT3/KkG4cItdY9Vb94uCFJEp34pyFThyK/hxUnIATCw5iLeJxZlEnkM+589Oo9dJCtSXqnPvHlaFQ4h4WBaY6nvg0iIlg2ZMzVw2doG6Ifk8VXpXex/1K81W+TvwYBT6S/1ZF5AAAAAElFTkSuQmCC"\r}\r}'

_PLACEHOLDER = '"sc": "__SCRIPT__"'

_HEADER = ("Version:1.0\r\nStartHTML:{:010d}\r\nEndHTML:{:010d}\r\n"
           "StartFragment:{:010d}\r\nEndFragment:{:010d}\r\n")


def build_json(script: str) -> str:
    return JSON_TEMPLATE.replace(_PLACEHOLDER, '"sc": ' + json.dumps(script, ensure_ascii=False))


def build_html(script: str) -> bytes:
    """Return CF_HTML bytes for one equation with the given Hangul equation script."""
    # Hangul's convention: fragment offsets point at the START of the marker comments.
    return _wrap_html(build_json(script).encode("utf-8"))


_ids = itertools.count(0x100)

# 그림 컨트롤 (한글 11.0.0.1623 에서 그림을 복사해 뜬 것, 2026-11-20). ci 1735618336 = 'gso', 안쪽 rc 는 '$pic'.
# 크기 단위 HWPUNIT (1pt = 100). sw/sh·ow/oh·cw/ch 는 문서에 보이는 크기, iw/ih 는 그림 원본 크기(96dpi).
PIC_CI = 1735618336
_PIC_TEMPLATE = {
    "cc": 11, "ci": PIC_CI, "id": 0, "zo": 0, "nt": 1, "tw": 1, "tf": 0, "lo": False, "swi": 0, "she": 0,
    "swr": 4, "shr": 2, "spr": False, "pta": True, "pal": False, "pvr": 2, "phr": 2, "pva": 0, "ph1": 0, "pvo": 0,
    "ph2": 0, "pfw": True, "pao": False, "pha": False, "ole": 0, "ori": 0, "oto": 0, "obo": 0, "ca": {},
    "sc": "그림입니다.",
    "rc": {"cc": 11, "ci": 611346787, "hr": "", "gl": 0, "ii": 0, "ox": 0, "oy": 0, "ow": 0, "oh": 0, "cw": 0,
           "ch": 0, "fh": False, "fv": False, "ra": 0, "rcx": 0, "rcy": 0, "rc": False, "ri": True,
           "in": {"ma": False, "rb": False,
                  "tm": {"e1": 1.0, "e2": 0.0, "e3": 0.0, "e4": 0.0, "e5": 1.0, "e6": 0.0},
                  "re": [{"sm": {"e1": 1.0, "e2": 0.0, "e3": 0.0, "e4": 0.0, "e5": 1.0, "e6": 0.0},
                          "ro": {"e1": 1.0, "e2": 0.0, "e3": 0.0, "e4": 0.0, "e5": 1.0, "e6": 0.0}}]},
           "re": False, "ls": {}, "iw": 0, "ih": 0, "ix0": 0, "iy0": 0, "ix1": 0, "iy1": 0, "ix2": 0, "iy2": 0,
           "ix3": 0, "iy3": 0, "il": 0, "ir": 0, "it": 0, "ib": 0, "ml": 0, "mr": 0, "mt": 0, "mb": 0,
           "img": {"br": 0, "co": 0, "ef": 0, "al": 0, "ie": True, "bi": ""},
           "ef": {"sh": {}, "gl": {}, "se": {}, "re": {}}},
}
_inst = itertools.count(1300000001)


def picture_control(key: str, w: int, h: int, px_w: int, px_h: int) -> dict:
    """그림 컨트롤 하나. key: bidt 의 그림 파일 키, w/h: 문서에 보일 크기(HWPUNIT), px_w/px_h: 그림 픽셀 크기"""
    c = copy.deepcopy(_PIC_TEMPLATE)
    w, h = int(w), int(h)
    c["id"] = next(_inst)
    c["swi"], c["she"] = w, h
    c["sc"] = f"그림입니다.\r\n원본 그림의 크기: 가로 {px_w}pixel, 세로 {px_h}pixel"
    r = c["rc"]
    r["ii"] = next(_inst)
    r["ow"], r["oh"], r["cw"], r["ch"] = w, h, w, h
    r["rcx"], r["rcy"] = w // 2, h // 2
    r["iw"], r["ih"] = px_w * 75, px_h * 75
    r["ir"], r["ib"] = px_w * 75, px_h * 75
    r["ix1"], r["ix2"], r["iy2"], r["iy3"] = w, w, h, h
    r["img"]["bi"] = key
    return c


def _new_id() -> str:
    return f"01DD72D6D5485C80{next(_ids):08X}"


PIC_MAX_W = 42520  # 그림 최대 가로 (150mm, HWPUNIT). 이보다 크면 비율대로 줄임


def figure_for_hwp(fig, body_pt: float = 10.0):
    """passage.Figure → 한글 그림 (PNG, 가로, 세로 HWPUNIT, 픽셀 가로, 세로).
    캡처 속 본문 한글 한 글자 폭(em)을 한글 본문 글자 크기(10pt)로 보고 같은 비율로 키움."""
    import io
    buf = io.BytesIO()
    fig.img.save(buf, "PNG", optimize=True)
    pw, ph = fig.img.size
    unit = body_pt * 100 / fig.em if fig.em else 75.0  # 픽셀당 HWPUNIT (글자 크기를 모르면 96dpi 기준)
    w, h = pw * unit, ph * unit
    if w > PIC_MAX_W:
        w, h = PIC_MAX_W, h * PIC_MAX_W / w
    return buf.getvalue(), round(w), round(h), pw, ph


_LABEL = re.compile(r"^\s*(\([가-하]\)|[ㄱ-ㅎ]\s*\.|[•·])")
_BOGI = re.compile(r"^\s*[<〈＜]\s*보\s*기\s*[>〉＞]\s*$")


def _box_shapes(d, base_pp):
    """조건 상자용 테두리(bf)와 문단 모양(pp) 추가. 한글 2020 이 문단 테두리를 복사할 때 쓰는 값과 같음 (J PC 2026-11-30):
    bf 네 면 lt/rt/tt/bbt=1(실선), 굵기 1(0.12mm). pp 의 여백·들여쓰기는 HWPUNIT×2 (ml 2000 = 10pt), bc=이어 그리기.
    결과: {"edge"(위·아래 빈 문단), "body", "label"((가)·ㄱ. 내어쓰기), "center"(〈보기〉, 따로 쓴 식): pp 열쇠}"""
    bf0 = next(iter(d["bf"].values()))
    bf_key = _new_id()
    bf = dict(copy.deepcopy(bf0), id=len(d["bf"]) + 1, fi={})
    for side in ("l", "r", "t", "bb"):
        bf[side + "t"], bf[side + "w"], bf[side + "c"] = 1, 1, 0
    d["bf"][bf_key] = bf
    base = d["pp"][base_pp]
    out = {}
    for kind, extra in (("edge", {"lv": 75}), ("body", {"mp": 200, "mn": 200}), ("label", {"mi": -4000, "mp": 200, "mn": 200}),
                        ("center", {"ah": 3, "mp": 200, "mn": 200})):
        key = _new_id()
        d["pp"][key] = dict(copy.deepcopy(base), id=len(d["pp"]), ml=2000, mr=2000, bf=bf_key, bc=True, bl=0, br=0, bt=0, bb=0,
                            **extra)
        out[kind] = key
    key = _new_id()  # 상자 바로 뒤 문단: 위 여백 5pt (상자 아랫줄이 다음 글에 붙지 않게)
    d["pp"][key] = dict(copy.deepcopy(base), id=len(d["pp"]), mp=1000)
    out["after"] = key
    return out


def build_passage_json(paras) -> str:
    """paras: [[("text", "함수 "), ("eq", "f(x)=x^2"), ("pic", (PNG, 가로, 세로, 픽셀 가로, 세로)), ...], ...]
    (eq 는 한글 수식 스크립트, pic 크기는 HWPUNIT).
    한글이 글자+수식을 복사할 때와 같은 구조: 문단(ro)의 ch 목록에 {"t": 글자} 와 수식 컨트롤 참조가 차례로 들어감."""
    d = json.loads(JSON_TEMPLATE.replace(_PLACEHOLDER, '"sc": ""'))
    ro = d["ro"]
    head_id = ro["hp"]
    head = ro[head_id]
    secd, cold, eq_ref = head["ru"][0]["ch"][:3]
    eq_tpl = d["cs"].pop(eq_ref["co"])
    cp = head["ru"][0]["cp"]
    # 조건 상자: [("box", "begin")] … [("box", "end")] 사이 문단에 네 면 문단 테두리(이어 그리기)
    paras = [p for p in paras if p] or [[("text", "")]]
    box_of, inside, out = [], None, []
    for p in paras:
        if len(p) == 1 and p[0][0] == "box":
            if p[0][1] == "begin" and inside is None:
                inside = "edge"
                out.append([("text", "")]); box_of.append("edge")
                inside = "body"
            elif p[0][1] == "end" and inside is not None:
                out.append([("text", "")]); box_of.append("edge")
                inside = None
            continue
        out.append(p); box_of.append(inside)
    if inside is not None:
        out.append([("text", "")]); box_of.append("edge")
    paras = out
    box_pp = _box_shapes(d, head["pp"]) if any(box_of) else {}
    pids = [head_id] + [_new_id() for _ in paras[1:]]
    center_pp = None
    for i, segs in enumerate(paras):
        ch = [secd, cold] if i == 0 else []
        for kind, val in segs:
            if kind == "text":
                if ch and "t" in ch[-1]:
                    ch[-1] = {"t": ch[-1]["t"] + val}
                else:
                    ch.append({"t": val})
            elif kind == "pic":  # val = (PNG 바이트, 가로, 세로 HWPUNIT, 픽셀 가로, 세로)
                png, w, h, pw, ph = val
                key = _new_id() + ".png"
                d["bi"].append({"ty": "image/png", "sr": key})
                d["bidt"][key] = base64.b64encode(png).decode("ascii")
                cid = _new_id()
                d["cs"][cid] = picture_control(key, w, h, pw, ph)
                ch.append({"cc": 11, "ci": PIC_CI, "co": cid})
            else:
                cid = _new_id()
                c = copy.deepcopy(eq_tpl)
                c["eq"]["sc"] = val
                c["id"] = eq_tpl["id"] + len(d["cs"])
                d["cs"][cid] = c
                ch.append({"cc": 11, "ci": eq_ref["ci"], "co": cid})
        if "t" not in ch[-1]:
            ch.append({"t": ""})
        p = copy.deepcopy(head)
        p["ru"] = [{"cp": cp, "ch": ch}]
        if segs and all(k == "pic" for k, _ in segs):  # 그림만 있는 문단은 가운데 정렬
            if center_pp is None:
                center_pp = _new_id()
                base = d["pp"][head["pp"]]
                d["pp"][center_pp] = dict(copy.deepcopy(base), id=len(d["pp"]), ah=3)  # ah: 문단 정렬 (3 = 가운데)
            p["pp"] = center_pp
        if box_of[i]:
            text = "".join(v for k, v in segs if k == "text")
            kind = "edge" if box_of[i] == "edge" else "center" if _BOGI.match(text) or (
                segs and all(k == "pic" for k, _ in segs)) or (len(segs) == 1 and segs[0][0] == "eq") \
                else "label" if _LABEL.match(text) else "body"
            p["pp"] = box_pp[kind]
        elif i > 0 and box_of[i - 1] == "edge" and p["pp"] == head["pp"]:
            p["pp"] = box_pp["after"]
        p["np"] = pids[i + 1] if i + 1 < len(pids) else ""
        if i > 0:
            # 첫 문단의 bf=3 은 구역/단 나누기 표시. 그대로 복사하면 문단마다 새 쪽이 시작됨
            p["bf"] = 0
        ro[pids[i]] = p
    return json.dumps(d, ensure_ascii=False)


def _wrap_html(jb: bytes) -> bytes:
    html = (b"<html><body><!--StartFragment-->"
            b"<div id='hwpEditorBoardContent' class='hwp_editor_board_content' data-hjsonver='1.0' "
            b"data-jsonlen='" + str(len(jb)).encode("ascii") + b"'><!--[data-hwpjson]" + jb +
            b"--></div><!--EndFragment--></body></html>")
    hlen = len(_HEADER.format(0, 0, 0, 0).encode("ascii"))
    sf = html.index(b"<!--StartFragment-->")
    ef = html.index(b"<!--EndFragment-->")
    return _HEADER.format(hlen, hlen + len(html), hlen + sf, hlen + ef).encode("ascii") + html


def _open_clipboard(retries: int = 50, delay: float = 0.02):
    import win32clipboard as cb
    for i in range(retries):
        try:
            cb.OpenClipboard()
            return
        except Exception:
            if i == retries - 1:
                raise
            time.sleep(delay)


def set_equation_clipboard(script: str, plain_text: "str | None" = None) -> None:
    """Replace the clipboard with an equation for Hangul (and optional plain text for other apps)."""
    _set_html(build_html(script), plain_text)


def set_passage_clipboard(paras, plain_text: "str | None" = None) -> None:
    """글자 + 수식이 섞인 여러 문단을 클립보드에 넣는다 (한글에서 Ctrl+V)."""
    _set_html(_wrap_html(build_passage_json(paras).encode("utf-8")), plain_text)


def _set_html(data: bytes, plain_text: "str | None") -> None:
    import win32clipboard as cb
    fmt = cb.RegisterClipboardFormat("HTML Format")
    _open_clipboard()
    try:
        cb.EmptyClipboard()
        cb.SetClipboardData(fmt, data)
        if plain_text is not None:
            cb.SetClipboardData(cb.CF_UNICODETEXT, plain_text)
    finally:
        cb.CloseClipboard()
