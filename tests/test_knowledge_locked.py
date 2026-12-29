"""N02. Actual locked versions, permissions and public planner-visible message bytes."""

from dataclasses import replace

import pytest

from novel.commit.publish import Publisher
from novel.memory import knowledge
from novel.prompts.compile import Block
from tests import test_terminal_flow as terminal
from tests.test_candidate_extract import statement
from tests.test_knowledge_memory import FULL, PLAIN
from tests.test_preflight import gate
from tests.test_publish import approved as approved
from tests.test_publish import assigned as assigned
from tests.test_publish import base as base
from tests.test_publish import closing as closing
from tests.test_publish import comparison_for as comparison_for
from tests.test_publish import end as end
from tests.test_publish import fixture as fixture
from tests.test_publish import library as library
from tests.test_publish import opened as opened
from tests.test_publish import planned as planned
from tests.test_publish import ready as ready
from tests.test_publish import released as released
from tests.test_publish import source as source
from tests.test_transfer import item

pytestmark = pytest.mark.offline


def test_case_N02_separate_reader_and_person_at_exact_locked_position(approved, library):
    text = f"许川从沈禾手里接过原账册，听她说：“{FULL}。”"
    said = dict(
        statement("言语", text),
        主体="沈禾",
        对象="渡船",
        后态="已说出",
        感知者=[dict(原称="许川", 所见所闻=PLAIN)],
        附项=dict(命题=FULL, 听者=["许川"], 来源="本人发言"),
    )
    checks = terminal.ordinary(approved, library, text, [item(text), said])
    terminal.send(approved, checks)
    worker = gate(approved, checks)
    request = worker.prepare("听闻").request
    locked = Publisher(worker).submit(request).actual

    def reopen(c):
        hidden = knowledge.read(c, worker.store, locked, cutoff=(1, 1, 10))
        assert not hidden.disclosures(FULL) and not hidden.public(3)
        return knowledge.read(c, worker.store, locked)

    directory = worker.db.read(reopen)
    assert directory.disclosures(FULL)[0].quote == text
    assert directory.received(3, PLAIN).status == "确立命题"
    assert not directory.public(1)
    public = directory.scene(3, "P08")
    private = directory.planning()
    assert any("除非水退" in b.text and b.scope == "private" for b in private)
    assert all(isinstance(b, Block) for b in public)
    from novel.prompts import RoundKey
    from novel.prompts.compile.materials import visible

    visible_items = visible(
        replace(request, expected=locked), RoundKey("P08"), (*private, *public), "planning", 1, 0
    )
    assert tuple(visible_items) == public
    assert [x.text for x in public] == [PLAIN] and public[0].slot == "新消息与来源"
    assert directory.scene(3, "W04")[0].slot == "本书原段"
    assert public[0].source.source.local_id == 1
    assert not visible(request, RoundKey("P08"), public, "planning", 0, 0)
