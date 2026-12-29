"""Q01. A fixed two-sentence W04 echo at the current, unmodified Flash limits."""

from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Receiver
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.writing.receive import Scene, count

BOOK = "FlashSeam"
RUN = "Q01"
SNAP = Versions(BOOK, "seam", 1, 0, 1, 1, 1, 1, 1)
KEY = RoundKey("W04")
WHO = Receiver("W04", "deepseek", "cn", 0, False, False)
ORIGINAL = "“末班船停在芦花渡。认准船头那盏青灯。”"
BLOCKS = tuple(
    Block(slot, text, RecordRef(BOOK, "自拟", i, 1))
    for i, (slot, text) in enumerate(
        (
            ("任务", "接着问句，只写小满刚才的两句答话原文，保留原有的一对中文引号和句号。"),
            ("叙述", "只写直接引语，不附人物动作或说明。"),
            ("现场", "渡口。"),
            ("本书原段", f"卖茶的说：“头班船停在南岸。认红灯。”小满说：{ORIGINAL}"),
            ("接缝", "老汉没听清，又问小满：“末班船停在哪儿？我怎么认？”"),
        ),
        1,
    )
)
REQUEST = Request(BOOK, RUN, 1, "seam1", SNAP, dict(check="接缝原句"))


KEPT = "风停了。门开了。"
TAIL = "墙根下的小毛驴打了个喷嚏。"
SIZE = count(KEPT + TAIL)
SCENE = Scene(1, 1, 1, SIZE, SIZE, "风停", "小毛驴打喷嚏", "门开后小毛驴打喷嚏", "动作描写")
