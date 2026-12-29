"""L01 receives batch-local aliases; only the program computes text offsets."""

from typing import Annotated

from pydantic import Field

from novel.gateway.schema import StrictModel

Text = Annotated[str, Field(pattern=r"\S")]
Number = Annotated[int, Field(gt=0, lt=2**63)]
Ref = Annotated[int, Field(ge=0, lt=2**63)]


class Mark(StrictModel):
    段号: Number
    原句: Text
    扩引: str


class Person(StrictModel):
    号: Number
    原称: Text
    在场: Text
    听见: Text
    误解: Text
    引证: Mark


class Voice(StrictModel):
    说者: Text
    听者: Text
    原句: list[Mark]


class Action(StrictModel):
    号: Number
    接前号: Ref
    行动者: Ref
    原称: Text
    对象: Text
    问题: Text
    所求: str
    限制: str
    选择: Text
    性质: Text
    结果: str
    未完: bool
    引证: Mark


class Change(StrictModel):
    从: Number
    至: Number
    原状: str
    变化: Text
    引证: Mark


class Scene(StrictModel):
    首: Mark
    尾: Mark
    续前场: bool
    视角: Text
    人称: Text
    距离: Text
    场合: Text
    参与者: list[Person]
    声音: list[Voice]
    动作: list[Action]
    关系: list[Change]
    规则: list[Mark]


class Answer(StrictModel):
    场景: list[Scene]
    待辨: list[Text]

    @staticmethod
    def json_example():
        line = "阿禾把钥匙交给了店主。"
        mark = dict(段号=1, 原句=line, 扩引="")
        return dict(
            场景=[
                dict(
                    首=mark,
                    尾=mark,
                    续前场=False,
                    视角="外观",
                    人称="第三人称",
                    距离="中",
                    场合="交接",
                    参与者=[
                        dict(号=1, 原称="阿禾", 在场="是", 听见="不明", 误解="不明", 引证=mark),
                        dict(号=2, 原称="店主", 在场="是", 听见="不明", 误解="不明", 引证=mark),
                    ],
                    声音=[dict(说者="叙述者", 听者="读者", 原句=[mark])],
                    动作=[
                        dict(
                            号=1,
                            接前号=0,
                            行动者=1,
                            原称="阿禾",
                            对象="店主",
                            问题="钥匙交接",
                            所求="",
                            限制="",
                            选择="交出钥匙",
                            性质="实际",
                            结果="店主拿到钥匙",
                            未完=False,
                            引证=mark,
                        )
                    ],
                    关系=[],
                    规则=[],
                )
            ],
            待辨=[],
        )
