"""Architecture §§3.84–86. The selected kind controls the entire attachment."""

from typing import Annotated, Literal, get_args

from pydantic import Field

from novel.book.extract.protocol import Number, Text
from novel.gateway.approval.document import Citation
from novel.gateway.schema import StrictModel

Quotes = Annotated[list[Citation], Field(min_length=1)]
WRAP = Field(json_schema_extra={"repair_wrap": True})


class Observer(StrictModel):
    原称: Text
    所见所闻: Text


class Event(StrictModel):
    种类: Text
    时点: Text
    主体: Text
    对象: Text
    前态: Text
    后态: Text
    感知者: list[Observer]
    引句: Quotes


class Action(StrictModel):
    动作: Text
    地点: Text
    结果: Text


class Speech(StrictModel):
    命题: Text
    听者: list[Text]
    来源: Text


class Knowledge(StrictModel):
    命题: Text
    途径: Text
    态度: Literal["听闻", "认定", "存疑", "否认", "待证"]


class Relation(StrictModel):
    方向: Text
    场合: Text
    表现: Text


class Name(StrictModel):
    原称: Text
    新称: Text
    听者: list[Text]
    所指: Text
    场合: Text


class ObjectState(StrictModel):
    事项: Literal["持有", "所有", "使用"]
    交出方: Text
    接收方: Text
    期限: Text
    存放处: Text


class Obligation(StrictModel):
    性质: Literal["要求", "承诺", "约定"]
    条件: Text
    期限: Text
    进展: Text


class Resource(StrictModel):
    批次: Text
    保管处: Text
    单位: Text
    增减量: Text
    适用范围: Text


class Ability(StrictModel):
    能力原称: Text
    阶段: Literal["获授", "学习", "许可", "掌握", "使用", "失效"]
    器具: Text
    环境: Text
    成本: Text
    持续: Text
    限制: Text
    结果: Text
    必要条件依据: list[Citation]


class Office(StrictModel):
    职位: Text
    组织: Text
    授予方: Text
    性质: Text
    任期: Text


class Permission(StrictModel):
    授予方: Text
    事项: Text
    范围: Text
    起止: Text
    条件: Text
    转授限制: Text


class Rule(StrictModel):
    地点: Text
    适用方: Text
    行为: Text
    条件: Text
    效果: Text
    代价: Text
    例外: Text
    起止: Text
    覆盖关系: Text


class Move(Event):
    种类: Literal["行动"]
    附项: Annotated[Action, WRAP]


class Said(Event):
    种类: Literal["言语"]
    附项: Annotated[Speech, WRAP]


class Heard(Event):
    种类: Literal["知情"]
    附项: Annotated[Knowledge, WRAP]


class Related(Event):
    种类: Literal["关系"]
    附项: Annotated[Relation, WRAP]


class Called(Event):
    种类: Literal["称谓"]
    附项: Annotated[Name, WRAP]


class Held(Event):
    种类: Literal["物件"]
    附项: Annotated[ObjectState, WRAP]


class Agreed(Event):
    种类: Literal["约定"]
    附项: Annotated[Obligation, WRAP]


class Counted(Event):
    种类: Literal["资源"]
    附项: Annotated[Resource, WRAP]


class Performed(Event):
    种类: Literal["能力"]
    附项: Annotated[Ability, WRAP]


class Appointed(Event):
    种类: Literal["任职"]
    附项: Annotated[Office, WRAP]


class Granted(Event):
    种类: Literal["权限"]
    附项: Annotated[Permission, WRAP]


class Applied(Event):
    种类: Literal["规则"]
    附项: Annotated[Rule, WRAP]


class Doubt(StrictModel):
    所疑: Text
    可能所指: list[Text]
    引句: Quotes


class Pending(StrictModel):
    事项: Text
    在场者: list[Text]
    已到哪一步: Text
    引句: Quotes


Kinds = (
    Move
    | Said
    | Heard
    | Related
    | Called
    | Held
    | Agreed
    | Counted
    | Performed
    | Appointed
    | Granted
    | Applied
)
ChangeItem = Annotated[Kinds, Field(discriminator="种类")]


class Extract(StrictModel):
    覆盖范围: list[Number]
    变化: list[ChangeItem]
    待辨: list[Doubt]
    未完: list[Pending]


def guide():
    names = {}
    for branch in get_args(Kinds):
        fields = branch.model_fields
        kind = get_args(fields["种类"].annotation)[0]
        model = fields["附项"].annotation
        names[kind] = "、".join(model.model_fields)
    return (
        "四栏均为数组。责任号按序全报，空项给空数组。变化按种类、时点、主体、对象、前态、后态、感知者、引句、附项提交。"
        "感知者逐人给原称和所见所闻，待辨列所疑、可能所指、引句，未完列事项、在场者、已到哪一步、引句。"
        "引句各给材料别号本稿、段号、逐字引句。同段重复须扩到含唯一上下句。按时序列证，最后一条须指向本批负责的结果处。"
        "不能把准备、许诺、传闻、否认当成交付。说法先记言语，约定与履行、使用与所有分开取证。"
        "未确定的文本填待证，无法归类留待辨。空听者不等于无人。不要编实体号、消息真伪或未经证明的条件。"
        "行动按原称，属性变化的对象填属性名。形成意图、调整意图、放弃意图的对象填目标。位置变化区分途中和到达。"
        "物件仅在交接完成时后态填已接收，分段交出尚未接收填已交出。准备与承诺不得填已接收。"
        "位置变化仅证实到达时后态填已抵达，途中填在途。空间关系明确可达时后态填单向可达或双向可达。"
        "上述词仅标已证实的情形。保留原称与原值，未明的不得推断。"
        "空间关系写两地、方向、方式和耗时。单向不推出双向。附项严格按种类交对象。\n"
        + "\n".join(k + "　" + v for k, v in names.items())
    )
