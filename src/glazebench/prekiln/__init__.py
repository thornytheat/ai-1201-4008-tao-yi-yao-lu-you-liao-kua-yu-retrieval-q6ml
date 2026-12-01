"""Compatibility alias package for :mod:`glazebench.pre_kiln`.

The canonical module name follows the codebase's snake_case convention
(``glaze_notation``, ``kiln_readings``, ...); this package re-exports the same
public API under the shorthand ``prekiln`` spelling.
"""

from ..pre_kiln import *  # noqa: F401,F403
from ..pre_kiln import (  # noqa: F401
    SlotCandidate,
    allocate_slots,
    build_plan,
    build_pre_kiln_list,
    compose_plan,
    plan_pre_kiln,
)
from ..pre_kiln import contracts, eligibility, service  # noqa: F401
