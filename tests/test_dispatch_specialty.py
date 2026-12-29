"""T05. Additional private planning rounds inherit the book planning scope."""

import pytest

from tests import test_dispatch_planning as planning
from tests.test_dispatch_planning import cfg as cfg
from tests.test_dispatch_planning import env as env

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("card", ["P05", "P06", "P09"])
def test_case_T05_specialty_and_blind_choice_are_private(env, cfg, card):
    planning.test_case_T05_book_design_and_check_scope(env, cfg, card, "main")
