"""Top-level alias for the pre-kiln shift suggestion list.

The canonical implementation lives in :mod:`glazebench.pre_kiln`; this module
exposes the same builder under the shift-list vocabulary used by the handoff
receipt (``shift_readiness``).
"""

from .pre_kiln import (
    STATUS_MANUAL,
    STATUS_READY,
    PreKilnConfig,
    SlotCandidate,
    allocate_slots,
    build_plan,
    build_pre_kiln_list,
    build_shift_list,
    compose_plan,
    create_pre_kiln_list,
    plan_pre_kiln,
    shift_suggestions,
)

__all__ = [
    'build_pre_kiln_list', 'build_shift_list', 'create_pre_kiln_list',
    'shift_suggestions', 'plan_pre_kiln', 'build_plan', 'compose_plan',
    'allocate_slots', 'SlotCandidate', 'PreKilnConfig',
    'STATUS_READY', 'STATUS_MANUAL',
]
