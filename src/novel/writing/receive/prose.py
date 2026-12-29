"""Accept a single prose channel. Stored scene sizes are soft estimates only."""

import json
import re
from dataclasses import dataclass

from novel.core.length import count
from novel.core.material.model import number
from novel.prompts import RoundKey


@dataclass(frozen=True, slots=True, repr=False)
class Scene:
    chapter: int
    number: int
    revision: int
    minimum: int
    maximum: int
    start: str
    stop: str
    required: str
    freedom: str
    trial: bool = False

    def __post_init__(self):
        for value in (self.chapter, self.number, self.revision, self.maximum):
            number(value, 1)
        number(self.minimum)
        if (
            type(self.trial) is not bool
            or self.minimum > self.maximum
            or not all(
                type(s) is str and s.strip()
                for s in (self.start, self.stop, self.required, self.freedom)
            )
        ):
            raise ValueError("invalid_scene")

    @property
    def key(self):
        return RoundKey("W04", "trial" if self.trial else "main")

    def instruction(self, viewpoint):
        return (
            f"第{self.chapter}章第{self.number}场，{viewpoint}视角。详略随人物经历和本场作用，不赶进度、不补字。"
            f"从“{self.start}”写到“{self.stop}”即止。"
            f"须写成“{self.required}”。可自行决定的部分为“{self.freedom}”。"
        )


# Match explicit answer wrappers at line starts. A chapter or tool named inside
# a conversation is ordinary prose. Never strip a suspicious section and keep the rest.
_LABEL = re.compile(
    r"^(?:#{1,6}\s|`{3}|~~~|</?(?:think|tool_call|analysis|正文)>"
    r"|第[零〇一二三四五六七八九十百千万两\d]+[卷章节回](?:$|[\s:：、·])"
    r"|(?:以下是|下面是|以下为).{0,24}(?:正文|续写|故事)[：:]?$"
    r"|[【*]*(?:正文|目录|标题|题名|写作说明|创作说明|作者有话说|阅读分析|分析|说明|备注|"
    r"(?:版本|方案|答案|候选)[一二三甲乙丙A-C1-3])(?:[】*：:]|$))",
    re.IGNORECASE,
)


def accepts(text: str, scene: Scene) -> bool:
    return rejection(text, scene) is None


def rejection(text: str, scene: Scene) -> str | None:
    """One decision for admission and safe diagnostics. Never return manuscript text."""
    if not count(text):
        return "prose_empty"
    if text.strip() in ("拒答", "拒绝回答", "无法生成正文"):
        return "prose_label"
    if any(_LABEL.match(line.strip()) for line in text.splitlines()) or "\x00" in text:
        return "prose_label"
    if text.lstrip().startswith(("{", "[")):
        try:
            json.JSONDecoder().raw_decode(text.lstrip())
        except RecursionError:
            return "prose_object"
        except ValueError:
            return None
        return "prose_object"
    return None
