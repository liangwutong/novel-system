"""Deterministic local C04 features on authorized slices; no service or learned weights."""

import re
import unicodedata
from collections import Counter
from contextlib import AbstractContextManager
from hashlib import blake2s, sha256
from math import ceil, hypot, log1p
from pathlib import Path

LIMIT = 8192
DIM = 1024
# Related terms aid recall only. They are not equivalent for facts or evidentiary purposes.
_GROUPS = (
    "生病 患病 高烧 发热 发烧 身体不适 卧病 重病 疾病 病倒 病了 染病",
    "治疗 求医 郎中 大夫 医师 医生 看病 诊治",
    "出发 离开 远行 启程 动身 离去 赶路",
    "归来 返回 回家 还乡 回屋 归乡 归途",
    "重逢 相逢 再会 重聚 久别",
    "认出 识破 识出 相认 辨认",
    "隐瞒 掩饰 遮掩 掩盖 隐藏 藏匿",
    "反悔 毁约 背约 食言 失信",
    "许诺 诺言 答应 允诺 承诺 约定",
    "责问 诘问 逼问 质问 追问",
    "偿还 还清 还钱 还债 清偿 抵债",
    "归还 交还 交回 还给 退回 奉还",
    "交付 交给 递给 转交 送交",
    "债务 欠债 欠钱 负债 借款",
    "凭据 字据 借据 收据 欠条 借条 收条 债据 凭证 契据",
    "账本 账册 账簿 帐册 帐本 帐簿",
    "儿童 小孩 孩子 小童 孩童 幼童 娃娃",
    "家人 亲人 亲属 家眷 家属",
    "做饭 煮饭 烧饭 下厨 炊事 淘米",
    "学徒 徒弟 弟子 门徒",
    "师父 师傅 师尊 恩师",
    "争论 吵架 争吵 口角 争执",
    "获救 救援 营救 救下 解救",
    "发现 找到 找着 寻获 寻回 找回",
    "失踪 下落不明 音讯全无 失联",
    "死亡 死去 亡故 去世 病逝 过世 身亡",
    "悲伤 伤心 悲痛 难过 哀伤",
    "害怕 恐惧 惊恐 畏惧 恐慌",
)
_CONCEPT = {term: group.split()[0] for group in _GROUPS for term in group.split()}
_MATCH = re.compile("|".join(sorted(_CONCEPT, key=len, reverse=True)))
_WORDS = re.compile(r"[\u3400-\u9fff\U00020000-\U000323af]+|[a-z0-9]+")


class EncoderError(RuntimeError):
    """Errors must not contain source material."""


def features(text):
    """Keep offsets on the source. Normalisation affects only ephemeral search features."""
    counter = Counter()
    for run in _WORDS.findall(unicodedata.normalize("NFKC", text).casefold()):
        if run.isascii():
            counter["w" + run] += 1
            continue
        for n in (1, 2, 3):
            counter.update(str(n) + run[i : i + n] for i in range(len(run) - n + 1))
        counter.update("c" + _CONCEPT[m[0]] for m in _MATCH.finditer(run))
    if not counter:
        counter["p" + text] = 1
    weights = {"1": 0.45, "2": 1.0, "3": 0.8, "c": 1.8, "w": 1.0, "p": 1.0}
    return {term: weights[term[0]] * log1p(n) for term, n in counter.items()}


def _vector(text):
    if len(text) > LIMIT:
        raise EncoderError("input_too_long")
    if not text.strip():
        raise EncoderError("empty_input")
    row = [0.0] * DIM
    for term, weight in features(text).items():
        key = int.from_bytes(blake2s(term.encode(), digest_size=4).digest(), "big")
        row[key % DIM] += weight if key & DIM else -weight
    norm = hypot(*row)
    if not norm:
        raise EncoderError("invalid_vector")
    return tuple(v / norm for v in row)


def _batch(texts):
    if not isinstance(texts, (list, tuple)) or not all(type(x) is str for x in texts):
        raise EncoderError("invalid_batch")
    return texts


def _split(text):
    length = len(text)
    if not length:
        return ()
    size = ceil(length / ceil(length / LIMIT))
    return tuple((i, min(i + size, length), min(size, length - i)) for i in range(0, length, size))


class Encoder(AbstractContextManager):
    version = sha256(Path(__file__).read_bytes() + unicodedata.unidata_version.encode()).hexdigest()

    def count(self, texts):
        return tuple(map(len, _batch(texts)))

    def split(self, texts):
        return tuple(map(_split, _batch(texts)))

    def encode(self, texts):
        return tuple(map(_vector, _batch(texts)))

    def __exit__(self, *_):
        # Stateless; keep the existing resource boundary.
        pass
