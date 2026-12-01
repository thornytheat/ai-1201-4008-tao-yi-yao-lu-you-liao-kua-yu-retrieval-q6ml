"""Shift-slot allocation (这几格给谁).

The master can only verify a fixed number of cards per shift.  The allocator
implements the operating rule from the brief:

1. Qualified *claim* matches are seated first and protected: the primary pick
   plus one extra claimable backup (``claim_quota``) guard against a stock-out.
   Experimental cards can never occupy a seat that a qualified claim could use.
2. One reserved seat (``reserve_quota``) goes to the closest assignable
   experimental glaze that is only a re-firing away, preserving the lead.
3. Any seats still unused are filled by the next-best claims and then the
   next-best experiments, so the shift capacity is used when the supply exists.

The function is pure: callers pass already ordered ``SlotCandidate`` lists.
"""

from dataclasses import dataclass

from .contracts import (
    LANE_CLAIM,
    LANE_RESERVE,
    ROLE_BACKUP,
    ROLE_EXPERIMENTAL,
    ROLE_EXPERIMENTAL_EXTRA,
    ROLE_EXTRA_CLAIM,
    ROLE_PRIMARY,
    SlotAssignment,
)


@dataclass(frozen=True)
class SlotCandidate:
    review: object          # ClaimReview
    score: float
    retest: object = None   # RetestPlan | None


def _dto(value):
    return value.to_dict() if hasattr(value, 'to_dict') else value


def allocate_slots(claims, experiments, config):
    """Allocate the shift grid.

    ``claims`` / ``experiments`` are ordered sequences of ``SlotCandidate``
    (best first).  Returns ``(slots, allocation_evidence)``.
    """
    claim_items = list(claims)
    experiment_items = list(experiments)
    capacity = config.slot_capacity
    slots = []

    def seat(item, lane, role):
        slots.append(SlotAssignment(
            position=len(slots) + 1, key=item.review.key, lane=lane, role=role,
            label=item.review.label, score=float(item.score),
            review=_dto(item.review), retest=_dto(item.retest) if item.retest is not None else None))

    # Phase 1 — protected claim seats (primary + one extra backup).  This block
    # is always filled before any experimental seat, which is the guarantee
    # that a qualified order is never pushed to manual by experimental cards.
    protected_claim_seats = min(config.claim_quota, capacity, len(claim_items))
    for index, item in enumerate(claim_items[:protected_claim_seats]):
        seat(item, LANE_CLAIM, ROLE_PRIMARY if index == 0 else ROLE_BACKUP)

    # Phase 2 — reserved experimental seats (the 留一格 lead).
    reserve_seats_planned = min(config.reserve_quota, capacity - len(slots), len(experiment_items))
    for index, item in enumerate(experiment_items[:reserve_seats_planned]):
        seat(item, LANE_RESERVE, ROLE_EXPERIMENTAL if index == 0 else ROLE_EXPERIMENTAL_EXTRA)

    # Phase 3 — use leftover shift capacity: more claims first, then experiments.
    for item in claim_items[protected_claim_seats:]:
        if len(slots) >= capacity:
            break
        seat(item, LANE_CLAIM, ROLE_EXTRA_CLAIM)
    for item in experiment_items[reserve_seats_planned:]:
        if len(slots) >= capacity:
            break
        seat(item, LANE_RESERVE, ROLE_EXPERIMENTAL_EXTRA)

    claim_seats = sum(1 for slot in slots if slot.lane == LANE_CLAIM)
    reserve_seats = sum(1 for slot in slots if slot.lane == LANE_RESERVE)
    claim_block_positions = [slot.position for slot in slots
                             if slot.role in (ROLE_PRIMARY, ROLE_BACKUP)]
    reserve_block_positions = [slot.position for slot in slots if slot.lane == LANE_RESERVE]
    allocation = {
        'policy': 'claim-protected-first',
        'capacity': capacity,
        'filled': len(slots),
        'empty_seats': capacity - len(slots),
        'claim_seats': claim_seats,
        'reserve_seats': reserve_seats,
        'protected_claim_seats': protected_claim_seats,
        'claim_quota': config.claim_quota,
        'reserve_quota': config.reserve_quota,
        'claimable_available': len(claim_items),
        'experimental_available': len(experiment_items),
        'qualified_match_protected': bool(claim_items) and claim_seats >= 1,
        'quota_claims_before_reserves': (
            not claim_block_positions or not reserve_block_positions
            or max(claim_block_positions) < min(reserve_block_positions)),
        'ordering': [{'position': slot.position, 'lane': slot.lane, 'role': slot.role,
                      'id': slot.key} for slot in slots],
    }
    return tuple(slots), allocation
