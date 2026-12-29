"""Participant slots used by review and publication for the same V01 record."""

from novel.memory.transfer.view import first_holding

from .protocol import Doubt, Pending


def roles(item):
    """Only an explicit knowledge change carries a proposition, route and stance."""
    if isinstance(item, Doubt):
        return
    if isinstance(item, Pending):
        for name in item.在场者:
            yield "在场者", name, "", "", ""
        return

    detail = item.附项
    if item.种类 == "知情":
        yield "知情者", item.主体, detail.命题, detail.途径, detail.态度
    else:
        yield "主体", item.主体, "", "", ""
    yield "对象", item.对象, "", "", ""
    for observer in item.感知者:
        yield "感知者", observer.原称, observer.所见所闻, "", ""
    for name in getattr(detail, "听者", ()):
        yield "听者", name, "", "", ""
    for role in (
        "交出方",
        "接收方",
        "地点",
        "所指",
        "原称",
        "新称",
        "保管处",
        "存放处",
        "能力原称",
        "器具",
        "组织",
        "授予方",
    ):
        if (name := getattr(detail, role, None)) not in (None, "待证", "无", "未说明"):
            yield role, name, "", "", ""


def compatible(event, role, kind):
    if role in ("主体", "对象") and first_holding(event):
        return kind == ("人物" if role == "主体" else "物件")
    if role in ("地点", "存放处", "保管处"):
        return kind == "地点"
    if role == "器具" or role == "对象" and event.种类 == "物件":
        return kind == "物件"
    if role == "组织":
        return kind == "势力"
    if role in ("感知者", "听者"):
        return kind == "人物"
    return role == "对象" or kind in ("人物", "势力")


_UNNAMED = frozenset(
    "待证 待辨 未说明 未定 未明 未知 不详 无 某人 有人 自己 我 你 他 她 它 我们 你们 他们 她们 它们".split()
)


def named(name):
    return (
        bool(name.strip())
        and name == name.strip()
        and name not in _UNNAMED
        and ":" not in name
        and "：" not in name
    )
