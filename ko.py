"""Korean wording for quest-reward stat lines (PoB2 data is English only).

Terms follow the Korean client as shown on poe2db.tw/kr (냉기 저항, 생명력 최대치, 정신력, 호신부,
접근 효과 범위, 기절 한계치, 재사용 대기시간 회복 속도 ...). Unknown lines are returned unchanged.
"""
import re

_NOUNS = {
    "cold resistance": "냉기 저항", "fire resistance": "화염 저항", "lightning resistance": "번개 저항",
    "all elemental resistances": "모든 원소 저항", "maximum life": "생명력 최대치",
    "maximum mana": "마나 최대치", "spirit": "정신력", "strength": "힘", "dexterity": "민첩",
    "intelligence": "지능", "all attributes": "모든 능력치", "attributes": "능력치",
    "cooldown recovery rate": "재사용 대기시간 회복 속도",
    "global armour, evasion and energy shield": "전역 방어도, 회피, 에너지 보호막",
    "presence area of effect": "접근 효과 범위", "mana regeneration rate": "마나 재생 속도",
    "stun threshold": "기절 한계치", "movement speed": "이동 속도",
    "charm charges gained": "호신부 충전 획득량", "charm effect duration": "호신부 효과 지속시간",
    "elemental ailment threshold": "원소 상태 이상 한계치",
    "life recovery from flasks": "플라스크의 생명력 회복량",
    "mana recovery from flasks": "플라스크의 마나 회복량", "experience gain": "경험치 획득량",
}

_LINES = [
    (r"\+(\d+) Weapon Set Passive Skill Points?", lambda m: f"무기 세트 패시브 스킬 포인트 +{m[1]}"),
    (r"\+(\d+) Charm Slots?", lambda m: f"호신부 슬롯 +{m[1]}"),
    (r"\+(\d+)% of Armour also applies to Elemental Damage",
     lambda m: f"방어도의 {m[1]}%가 원소 피해에도 적용"),
    (r"Gain Deflection Rating equal to (\d+)% of Evasion Rating",
     lambda m: f"회피의 {m[1]}%만큼 굴절 수치 획득"),
    (r"(\d+)% faster start of Energy Shield Recharge", lambda m: f"에너지 보호막 재충전 시작 {m[1]}% 빨라짐"),
    # +10% to Cold Resistance / -5% to all Elemental Resistances / +30 to Spirit
    (r"([+-]\d+%?) to (.+)", lambda m: _noun(m[2]) and f"{_noun(m[2])} {m[1]}"),
    # 5% increased maximum Life / 3% reduced Movement Speed
    (r"(\d+)% (increased|reduced) (.+)",
     lambda m: _noun(m[3]) and f"{_noun(m[3])} {m[1]}% {'증가' if m[2] == 'increased' else '감소'}"),
]


def _noun(s):
    return _NOUNS.get(s.strip().lower())


def stat(text):
    """Translate one or more stat lines (newline separated)."""
    if not text:
        return text
    out = []
    for line in str(text).split("\n"):
        line = line.strip()
        ko = None
        for pat, fn in _LINES:
            m = re.fullmatch(pat, line, re.I)
            if m:
                ko = fn(m)
                if ko:
                    break
        out.append(ko or line)
    return "\n".join(out)


def rewards(lst):
    """Add Korean text (statKo / optionsKo) to the reward entries from the engine."""
    for r in lst or []:
        if r.get("stat"):
            r["statKo"] = stat(r["stat"])
        if r.get("options"):
            r["optionsKo"] = [stat(o) for o in r["options"]]
    return lst


if __name__ == "__main__":
    for t in ["+10% to Cold Resistance", "+2 Weapon Set Passive Skill Points", "+30 to Spirit",
              "5% increased Maximum Mana", "30% increased Charm Charges Gained\n+1 Charm Slot",
              "5% increased Experience Gain\n-5% to all Elemental Resistances\n3% reduced Movement Speed\n5% reduced Attributes",
              "+15% of Armour also applies to Elemental Damage\nGain Deflection Rating equal to 12% of Evasion Rating\n12% faster start of Energy Shield Recharge",
              "20% increased Presence Area Of Effect", "+5 to all Attributes"]:
        print(stat(t).replace("\n", " / "))
