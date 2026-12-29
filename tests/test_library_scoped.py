"""Opting into subranges cannot expand a source, bridge excluded passages or outlive a grant."""

from dataclasses import replace

import pytest
from test_library_rights import COMPARE, resolve
from test_library_rights import stores as stores
from test_library_rights import versions as versions

from novel.core.rights import Action, RightsError, Window

pytestmark = pytest.mark.offline


def test_case_C01_subranges_need_explicit_approval_and_an_active_single_window(stores, versions):
    _, publisher, library = stores
    grant = versions[0][1]
    full = resolve(library, grant).selection
    part = replace(full, bounds=Window(3, 2, 4, 5))
    with pytest.raises(RightsError):
        library.reader(COMPARE, (full,)).prepare(COMPARE, (part,))
    reader = library.reader(COMPARE, (full,), subranges=True)
    piece = reader.prepare(COMPARE, (part,))
    assert piece == library.prepare(COMPARE, (part,))
    with pytest.raises(RightsError):
        reader.prepare(COMPARE, (replace(full, bounds=Window(3, 0, 4, 6)),))
    local = replace(COMPARE, mode=Action.READ, receiver=None)
    restricted = library.reader(
        local,
        (replace(full, bounds=Window(3, 1, 3, 3)), replace(full, bounds=Window(4, 0, 4, 6))),
        subranges=True,
    )
    with pytest.raises(RightsError):
        restricted.prepare(local, (full,))
    publisher.revoke(grant)
    with pytest.raises(RightsError):
        reader.recheck(piece, piece.fingerprint, COMPARE)
