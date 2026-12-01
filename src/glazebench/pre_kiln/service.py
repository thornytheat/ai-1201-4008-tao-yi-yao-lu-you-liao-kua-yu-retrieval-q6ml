"""Pre-kiln suggestion list service (开窑前替釉建议清单).

The entry point :func:`build_pre_kiln_list` follows the same retrieval funnel
as ``FiringDesk.decide`` but adds the shift-planning layer:

    recall pool (with truncation evidence)
        -> per-card hard claim review (胎土/釉面/气氛/温域/试片/凭据/档案)
        -> claim lane (protected, ordered by inspection-backed utility)
        -> experimental reserve lane + 补试 routing (body-change / archive gap)
        -> claim-first slot allocation
        -> serializable checklist document

The document keeps every rejected card and reason so the master and the
diagnostics view can audit why a glaze was refused or parked.
"""

from collections import Counter

from ..domain import InputError, fingerprint
from ..glaze_order.contracts import RankTuning
from ..glaze_order.ordering import corroboration
from ..pigment_channels.service import recall_trace
from .allocation import SlotCandidate, allocate_slots
from .contracts import (
    LANE_CLAIM,
    RETEST_PENDING_ARCHIVE,
    STATUS_MANUAL,
    STATUS_READY,
    PreKilnConfig,
)
from .eligibility import build_retest, closeness_score, review_claim


def _claim_utility(offer, query, frame):
    """Inspection-backed ordering for the claim lane.

    Mirrors ``glaze_order.ordering.choose``'s utility but never applies the
    reliability floor: hard eligibility decides whether a card is claimable,
    the utility only orders the protected claim seats.
    """
    try:
        tuning = RankTuning.parse(frame.data.get('config', {}).get('ranking', {}))
        probability, local, _checks = corroboration(offer.record, query)
        recall_score, freshness_factor = tuning.values(offer, query)
        return (.59 * (recall_score / (recall_score + .5))
                + .28 * probability + .1 * freshness_factor + .03 * local)
    except InputError:
        return float(offer.score or 0.0)


def _manual_reasons(claims, reviews, denials):
    counts = Counter()
    for review in reviews:
        if not review.claimable:
            counts.update(review.reasons)
    for code, count in (denials or {}).items():
        if code != 'invalid-restriction':
            counts[code] += int(count)
    reasons = ['no-claimable-match']
    reasons.extend(code for code, _ in counts.most_common())
    return tuple(dict.fromkeys(reasons))


def compose_plan(query, frame, config, pool, denials=None, trace=None, entry_offers=None):
    """Build the list document from an ordered recall pool."""
    denials = dict(denials or {})
    reviews = []
    claim_candidates = []
    reserve_candidates = []
    retest_suggestions = []
    pending_archive = []

    for offer in pool:
        record = offer.record
        review = review_claim(record, query, config, score=float(offer.score or 0.0))
        reviews.append(review)
        if review.claimable:
            claim_candidates.append(SlotCandidate(review, _claim_utility(offer, query, frame)))
            continue

        plan = build_retest(record, review, query, config, closeness=closeness_score(review))
        if plan.kind == RETEST_PENDING_ARCHIVE:
            pending_archive.append(plan)
        if review.experimental and plan.kind != RETEST_PENDING_ARCHIVE:
            reserve_candidates.append(SlotCandidate(review, plan.closeness, plan))
            retest_suggestions.append(plan)

    claim_candidates.sort(key=lambda item: (-item.score, item.review.key))
    reserve_candidates.sort(key=lambda item: (-item.score, item.review.key))
    retest_suggestions.sort(key=lambda plan: (-plan.closeness, plan.key))
    pending_archive.sort(key=lambda plan: plan.key)

    slots, allocation = allocate_slots(claim_candidates, reserve_candidates, config)

    claim_reviews = [item.review.to_dict() for item in claim_candidates]
    rejected_reviews = [review.to_dict() for review in reviews if not review.claimable]
    slot_dtos = [slot.to_dict() for slot in slots]

    has_qualified = bool(claim_candidates)
    status = STATUS_READY if has_qualified else STATUS_MANUAL
    manual_reasons = () if has_qualified else _manual_reasons(claim_candidates, reviews, denials)

    checklist = []
    claim_slots = [slot for slot in slots if slot.lane == LANE_CLAIM]
    reserve_slots = [slot for slot in slots if slot.lane == 'reserve']
    if claim_slots:
        first = claim_slots[0]
        checklist.append(f'当班先核首位可领替釉 {first.key}（{first.label}），核对胎土/釉面/气氛与试片凭据后领用')
    backup = next((slot for slot in claim_slots if slot.role == 'backup'), None)
    if backup is not None:
        checklist.append(f'多带一份可领替釉 {backup.key}（{backup.label}）作备份，防主用批次缺料')
    if reserve_slots:
        reserved = reserve_slots[0]
        retest = reserved.retest or {}
        if retest.get('kind') == 'retest-on-target-body':
            route_note = '需换胎，禁止派去原胎补烧，须在目标胎上新制试片'
        elif retest.get('kind') == 'pending-archive':
            route_note = '缺样片档案，留待补档'
        else:
            route_note = '胎土匹配，只差一次复烧'
        checklist.append(
            f'为最贴近目标的实验釉 {reserved.key} 留一格：按补试建议「{retest.get("action", "retest")}」安排，'
            f'{route_note}')
    if pending_archive:
        checklist.append(f'{len(pending_archive)} 张釉卡缺样片档案，留待补档后再派补烧，本次不占补烧格')
    if not has_qualified:
        checklist.append('本次检索没有合格可领匹配，清单转人工：按拒绝原因开新试片或补齐档案/凭据')

    trace_info = None
    if trace is not None:
        trace_info = {key: trace[key] for key in ('budget', 'total', 'returned', 'truncated') if key in trace}
        if entry_offers is not None:
            trace_info['entry_returned'] = len(entry_offers)
    elif entry_offers is not None:
        trace_info = {'entry_returned': len(entry_offers)}

    document = {
        'status': status,
        'generated_at': query.at,
        'list_kind': 'pre-kiln-substitution',
        'search_terms': list(query.glaze_keywords),
        'request_context': {key: value for key, value in query.firing_brief.items()
                            if not key.startswith('_')},
        'policy': config.to_dict(),
        'slots': slot_dtos,
        'allocation': allocation,
        'claimable': claim_reviews,
        'rejected': rejected_reviews,
        'retest_suggestions': [plan.to_dict() for plan in retest_suggestions],
        'pending_archive': [plan.to_dict() for plan in pending_archive],
        'gate_exclusions': denials,
        'retrieval': trace_info or {},
        'manual_reasons': list(manual_reasons),
        'shift_checklist': checklist,
        'summary': {
            'candidates_reviewed': len(reviews),
            'claimable_matches': len(claim_candidates),
            'claim_slots': allocation['claim_seats'],
            'reserve_slots': allocation['reserve_seats'],
            'experimental_candidates': len(reserve_candidates) + len(pending_archive),
            'retest_assignments': len(retest_suggestions),
            'pending_archive': len(pending_archive),
            'truncated': bool(trace_info and trace_info.get('truncated')),
            'manual_review': status == STATUS_MANUAL,
        },
        'revision': {'cursor': frame.recipe_revision.cursor,
                     'generation': frame.recipe_revision.generation,
                     'edition_digest': frame.recipe_revision.digest},
    }
    document['plan_digest'] = fingerprint([
        frame.recipe_revision.cursor, query.at,
        [(slot.key, slot.lane, slot.role) for slot in slots],
        config.to_dict()])
    return document


def build_pre_kiln_list(query, frame, source, admitted, denials, offers):
    """Engine-stage entry: resolve policy, trace recall, compose the list."""
    config = PreKilnConfig.parse(frame.data.get('config', {}).get('pre_kiln'))
    trace = recall_trace(query, source, admitted, frame)
    return compose_plan(query, frame, config, trace['pool'], denials,
                        trace=trace, entry_offers=offers)


# Descriptive aliases for callers that prefer the action-oriented name.
build_plan = build_pre_kiln_list
plan_pre_kiln = build_pre_kiln_list
create_pre_kiln_list = build_pre_kiln_list
build_shift_list = build_pre_kiln_list
shift_suggestions = build_pre_kiln_list
