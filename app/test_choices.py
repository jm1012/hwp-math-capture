"""선지 값 꼴 맞추기 시험 (모델 없이)"""
import passage
from latex_fix import unify_choice_text


def test_unit_choices_unified_to_text():
    lines = [[("text", "① 6개            ② 7개            ③ 8개")],
             [("text", "④ "), ("math", "9"), ("text", "개                ⑤ "), ("math", "10"), ("text", "개")]]
    out = unify_choice_text(lines)
    assert out[1] == [("text", "④ 9개                ⑤ 10개")]


def test_unit_choices_leave_math_values():
    # 단위 없는 수, 분수는 그대로 (선지는 수식 우선)
    a = [[("text", "① "), ("math", "12"), ("text", " ② 13")]]
    assert unify_choice_text(a) == a
    b = [[("text", "① 1개 ② 2개")], [("text", "④ "), ("math", "\\frac{1}{2}"), ("text", "개")]]
    assert unify_choice_text(b) == b


def test_jamo_choice_not_over_syllables():
    """<보기> 가 점(•) 목록인 '옳은 것의 개수' 문제: '1개' 를 ㄱ, ㄴ 모양으로 읽은 것은 버림"""
    ws = [{"box": [80, 10, 140, 50], "val": "1개"}, {"box": [380, 10, 440, 50], "val": "L,C"}]
    found = [([75, 5, 150, 55], "ㄹ, ㄱ, ㄹ"), ([375, 5, 450, 55], "ㄴ, ㄷ")]
    assert passage._no_syllables(found, ws) == [found[1]]
