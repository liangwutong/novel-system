"""One interpretation of the signed viewpoint choice for intake, planning and release."""

import re
from collections import defaultdict
from dataclasses import dataclass

from novel.core.material.model import check

_ERROR = "unclear_viewpoint"
_NAME = r"[\w·]{1,20}"
_NAMES = rf"({_NAME}?(?:、{_NAME}?)*)(?:的?视角)?"
_SWITCH = r"(?:切换|切|转换|转)(?:视角)?(?:到|至|为|向|跟随)?"
_BAN = r"(?:不要|不得|不许|禁止|不允许|不能|不可|不准|不)"


@dataclass(frozen=True)
class View:
    person: str = ""
    distance: str = ""
    primary: str = ""
    alternates: tuple[str, ...] = ()
    forbidden: tuple[str, ...] = ()
    fixed: str = ""
    dominant: bool = False

    def check_chapter(self, views, records, previous=None):
        """Match approved identities privately. Never grant access by a spelling."""
        if self.fixed in ("全书", "章"):
            check(len(set(views)) <= 1, _ERROR)
            if previous and self.fixed == "全书":
                check(all(v == previous for v in views), _ERROR)
        known = defaultdict(set)
        for r in records:
            if r.state == "已核" and r.subject:
                known[r.name].add(f"实体{r.subject}")

        def matches(name, key):
            if key.startswith("实体"):
                return known[name] == {key}
            return key.startswith("拟议") and key.partition(":")[-1] == name and not known[name]

        for key in views:
            if self.distance in ("全知", "旁观"):
                check(key == self.distance, _ERROR)
            elif self.distance or self.primary:
                check(key not in ("全知", "旁观"), _ERROR)
            check(not any(matches(n, key) or key in known[n] for n in self.forbidden), _ERROR)
            if self.primary and (not self.dominant or self.alternates or self.fixed == "全书"):
                check(any(matches(n, key) for n in (self.primary, *self.alternates)), _ERROR)

    def narration(self, name):
        """Use only the resolved scene spelling, never arbitrary commission text."""
        base = f"采用{name}视角。" if name in ("全知", "旁观") else f"跟随{name}能感知的范围。"
        style = self.person + self.distance
        if self.primary or self.fixed:
            base += "本场内保持视角一致。"
        return (style + "。" if style else "") + base


def parse(text):
    if text is None:
        return View()
    check(type(text) is str and text.strip(), _ERROR)
    primary = person = distance = fixed = ""
    dominant = False
    alternatives = []
    forbidden = []
    for part in re.split(r"[,，。；;！\n]+", re.sub(r"[ \t]+", "", text)):
        if not part:
            continue
        if m := re.fullmatch(
            r"(?:(?:同一|同|每一|每|本)?(章|场景|场)内?|全书|全篇|全程)?"
            + _BAN
            + r"(?:随意)?(?:切换|转换|更换|换)(?:人物)?(?:视角)?",
            part,
        ):
            scope = {"章": "章", "场": "场", "场景": "场", None: "全书"}[m[1]]
            fixed = max((fixed, scope), key=("", "场", "章", "全书").index)
            continue
        if m := re.fullmatch(_BAN + _SWITCH + _NAMES, part):
            forbidden.extend(m[1].split("、"))
            continue
        if m := re.fullmatch(
            r"(?:偶尔|有时|必要时|允许|可以|可|也可)(?:可以|可)?" + _SWITCH + _NAMES,
            part,
        ):
            alternatives.extend(m[1].split("、"))
            continue
        part = re.sub(r"^(?:请)?(?:使用|采用|用)", "", part)
        for p in re.findall(r"第([一二三123])人称", part):
            found = "第" + p.translate(str.maketrans("123", "一二三")) + "人称"
            check(not person or person == found, _ERROR)
            person = found
        part = re.sub(r"第[一二三123]人称(?:为主)?", "", part)
        for mode in re.findall("全知|旁观|限知|限制性?|有限|近距离?|贴近", part):
            value = {
                "全知": "全知",
                "旁观": "旁观",
                "近距": "近距离",
                "近距离": "近距离",
                "贴近": "近距离",
            }.get(mode, "限知")
            check(
                not distance or value == distance or {value, distance} <= {"限知", "近距离"}, _ERROR
            )
            distance = "近距离限知" if distance and value != distance else value
        part = re.sub(r"(?:全知|旁观|限知|限制性?|有限|近距离?|叙述|叙事|主视角|视角)", "", part)
        if not part:
            continue
        m = re.fullmatch(
            r"(?:以|始终|全程|只|主要|固定)?(?:跟随|跟着|贴近|采用|是)?("
            + _NAME
            + r"?)(?:的)?(?:为主|为中心)?",
            part,
        )
        check(m and (len(m[1]) <= 5 or m[1] != part) and (not primary or primary == m[1]), _ERROR)
        primary = m[1]
        dominant = dominant or part.startswith("主要") or part.endswith("为主")
    check(person or distance or primary or forbidden or fixed, _ERROR)
    check(not alternatives or (primary and fixed != "全书"), _ERROR)
    check(not set((primary, *alternatives)).intersection(forbidden), _ERROR)
    check(not (primary and distance in ("全知", "旁观")), _ERROR)
    return View(person, distance, primary, tuple(alternatives), tuple(forbidden), fixed, dominant)
