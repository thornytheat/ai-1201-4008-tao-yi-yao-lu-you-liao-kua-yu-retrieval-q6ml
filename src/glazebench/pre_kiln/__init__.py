"""Pre-kiln substitution suggestion list (开窑前替釉建议清单).

Public entry points::

    from glazebench.pre_kiln import build_pre_kiln_list, compose_plan
    plan = build_pre_kiln_list(query, frame, source, admitted, denials, offers)

The HTTP/CLI entry is ``FiringDesk.pre_kiln_list`` / ``POST /substitute/pre-kiln``.
"""

from .allocation import SlotCandidate, allocate_slots
from .contracts import (
    RETEST_BODY_CHANGE,
    RETEST_PENDING_ARCHIVE,
    RETEST_SAME_BODY,
    STATUS_MANUAL,
    STATUS_READY,
    ClaimReview,
    PreKilnConfig,
    RetestPlan,
    SlotAssignment,
)
from .eligibility import build_retest, is_experimental, review_claim
from .service import (
    build_plan,
    build_pre_kiln_list,
    build_shift_list,
    compose_plan,
    create_pre_kiln_list,
    plan_pre_kiln,
    shift_suggestions,
)

__all__ = [
    'build_pre_kiln_list', 'build_plan', 'compose_plan', 'plan_pre_kiln',
    'create_pre_kiln_list', 'build_shift_list', 'shift_suggestions',
    'allocate_slots', 'SlotCandidate',
    'PreKilnConfig', 'ClaimReview', 'RetestPlan', 'SlotAssignment',
    'review_claim', 'build_retest', 'is_experimental',
    'STATUS_READY', 'STATUS_MANUAL',
    'RETEST_BODY_CHANGE', 'RETEST_SAME_BODY', 'RETEST_PENDING_ARCHIVE',
]
