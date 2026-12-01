"""Hard claim eligibility and retest (补试) routing.

Every rule in the shift brief is evaluated here with stable reason codes so the
planner can attribute a rejection and route the follow-up action:

* 胎土 / 釉面 / 气氛 mismatch      -> ``clay-mismatch`` / ``finish-mismatch`` /
  ``atmosphere-mismatch`` (the firing gate already enforces atmosphere and the
  temperature envelope; the review re-checks the full claim contract);
* 试片过期                          -> ``trial-expired``;
* 缺凭据                            -> ``missing-credentials``;
* 缺样片档案                        -> ``sample-archive-incomplete`` and the
  card is parked in ``pending-archive`` (留待补档);
* a tile that needs a body change is routed to a *new* tile on the target body
  and is explicitly forbidden from being re-fired on its original body
  (需换胎的试片不能派去原胎补烧).
"""

from ..firing_match.restrictions import range_pair
from .contracts import (
    ARCHIVE_INCOMPLETE,
    ATMOSPHERE_MISMATCH,
    CLAY_MISMATCH,
    CREDENTIAL_MARKER_KEYS,
    CREDENTIAL_STATUS_INVALID,
    CREDENTIAL_STATUS_VALID,
    EXPERIMENTAL_KIND_VALUES,
    FINISH_MISMATCH,
    MISSING_CREDENTIALS,
    RANGE_INSUFFICIENT,
    RETEST_PENDING_ARCHIVE,
    RETEST_SAME_BODY,
    RETEST_BODY_CHANGE,
    TRIAL_EXPIRED,
    ArchiveState,
    ClaimReview,
    RetestPlan,
)


def _text(value):
    if value is None:
        return ''
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _string_set(value):
    if not isinstance(value, (list, tuple, set, frozenset)):
        return ()
    found = set()
    for item in value:
        text = _text(item)
        if text:
            found.add(text)
    return tuple(sorted(found))


def _nonempty(value):
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, set, frozenset)):
        return any(_nonempty(item) for item in value)
    if isinstance(value, dict):
        return bool(value) and any(_nonempty(item) for item in value.values())
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return True
    return bool(value)


def archive_state(record):
    """Extract the sample-piece archive fields from a glaze card's meta."""
    meta = record.recipe_data
    tile_ref = _text(meta.get('tile_ref'))
    lot = _text(meta.get('lot'))
    finish = _text(meta.get('finish'))
    bodies = _string_set(meta.get('clay_bodies'))
    trial_raw = meta.get('trial_at')
    trial_at = trial_raw if type(trial_raw) is int and not isinstance(trial_raw, bool) else None
    missing = tuple(name for name, value in (
        ('tile_ref', tile_ref), ('lot', lot), ('clay_bodies', bodies),
        ('finish', finish), ('trial_at', trial_at),
    ) if not value)
    return ArchiveState(not missing, missing, tile_ref, lot, bodies, finish, trial_at)


def credential_evidence(record, policy):
    """Return ``(present, refs, note)`` for the claim credentials.

    ``strict`` only accepts explicit credential/certificate markers.
    ``evidence`` also accepts a documented inspection bundle (positive
    independent checks plus a quality score), which is the library's existing
    样片核验 evidence for tested glazes.  ``off`` disables the check.
    """
    if policy == 'off':
        return True, (), 'credential-check-disabled'
    meta = record.recipe_data
    refs = []
    explicit = meta.get('credentials')
    if isinstance(explicit, (list, tuple)):
        for item in explicit:
            if isinstance(item, dict):
                ref = item.get('id') or item.get('code') or item.get('ref') or item.get('name')
                if _nonempty(ref):
                    refs.append(_text(ref))
            elif _nonempty(item):
                refs.append(_text(item))
    elif _nonempty(explicit):
        refs.append(_text(explicit))
    for key in CREDENTIAL_MARKER_KEYS:
        if key == 'credentials':
            continue
        if key in meta and _nonempty(meta[key]):
            value = meta[key]
            if isinstance(value, (dict, list, tuple)):
                refs.append(key)
            else:
                refs.append(f'{key}={_text(value)}')
    status = meta.get('credential_status')
    if isinstance(status, str) and status.strip():
        folded = status.strip().casefold()
        if folded in CREDENTIAL_STATUS_INVALID:
            return False, tuple(dict.fromkeys(refs)), f'credential-status:{folded}'
        if folded in CREDENTIAL_STATUS_VALID:
            refs.append(f'credential_status:{folded}')
    if policy == 'strict':
        return bool(refs), tuple(dict.fromkeys(refs)), 'explicit-credentials'
    checks = meta.get('checks')
    quality = meta.get('quality')
    inspection_bundle = type(checks) is int and not isinstance(checks, bool) and checks > 0 \
        and isinstance(quality, (int, float)) and not isinstance(quality, bool)
    present = bool(refs) or inspection_bundle
    return present, tuple(dict.fromkeys(refs)), 'markers-or-inspection-bundle'


def is_experimental(record, config):
    """Whether a card is an experimental glaze (实验釉) candidate."""
    meta = record.recipe_data
    for flag in ('experimental', 'is_experimental', 'pilot', 'trial_formula'):
        if meta.get(flag) is True:
            return True
    kind = meta.get('kind') or meta.get('type') or meta.get('stage')
    if isinstance(kind, str) and kind.strip().casefold() in EXPERIMENTAL_KIND_VALUES:
        return True
    haystack = ' '.join((record.label or '', record.text or '', ' '.join(record.tags)))
    folded = haystack.casefold()
    if any(word in folded for word in config.experimental_tags):
        return True
    lot = _text(meta.get('lot')).casefold()
    return any(lot.startswith(prefix) for prefix in config.experimental_lot_prefixes)


def _range_covers(certified, target):
    """Same containment semantics as firing_match.restrictions.allowed."""
    if target is None:
        return True, None
    try:
        wanted_low, wanted_high = range_pair(target, 'requested working range')
    except Exception:
        return True, None
    if certified is None:
        return False, {'certified': None, 'requested': [wanted_low, wanted_high]}
    try:
        safe_low, safe_high = range_pair(certified, 'certified working range')
    except Exception:
        return False, {'certified': certified, 'requested': [wanted_low, wanted_high]}
    covers = safe_low <= wanted_low and safe_high >= wanted_high
    return covers, {'certified': [safe_low, safe_high], 'requested': [wanted_low, wanted_high],
                   'common': [max(safe_low, wanted_low), min(safe_high, wanted_high)]}


def review_claim(record, query, config, score=0.0):
    """Evaluate every hard claim rule for one retrieved card."""
    brief = query.firing_brief
    archive = archive_state(record)
    reasons = []
    dimensions = {}

    requested_fit = _text(brief.get('fit'))
    profiles = set(_string_set(record.recipe_data.get('profiles')))
    atmosphere_ok = not requested_fit or requested_fit in profiles
    dimensions['atmosphere'] = {'requested': requested_fit, 'certified': sorted(profiles),
                                'matches': atmosphere_ok}
    if not atmosphere_ok:
        reasons.append(ATMOSPHERE_MISMATCH)

    range_ok, range_detail = _range_covers(record.recipe_data.get('range'), brief.get('range'))
    dimensions['range'] = range_detail or {'matches': True}
    dimensions['range']['matches'] = range_ok
    if not range_ok:
        reasons.append(RANGE_INSUFFICIENT)

    target_clay = _text(brief.get('clay'))
    clay_ok = not target_clay or target_clay in archive.bodies
    dimensions['clay'] = {'requested': target_clay, 'tested_bodies': list(archive.bodies),
                          'matches': clay_ok}
    if not clay_ok:
        reasons.append(CLAY_MISMATCH)

    target_finish = _text(brief.get('finish'))
    finish_ok = not target_finish or archive.finish == target_finish
    dimensions['finish'] = {'requested': target_finish, 'recorded': archive.finish,
                            'matches': finish_ok}
    if target_finish and archive.finish != target_finish:
        reasons.append(FINISH_MISMATCH)

    if archive.trial_at is None:
        dimensions['trial'] = {'trial_at': None, 'max_age': config.max_trial_age, 'fresh': False}
        reasons.append(ARCHIVE_INCOMPLETE)
    else:
        age = query.at - archive.trial_at
        fresh = 0 <= age <= config.max_trial_age
        dimensions['trial'] = {'trial_at': archive.trial_at, 'age': age,
                               'max_age': config.max_trial_age, 'fresh': fresh}
        if not fresh:
            reasons.append(TRIAL_EXPIRED)

    credentials_present, credential_refs, credential_note = credential_evidence(record, config.credential_policy)
    dimensions['credentials'] = {'policy': config.credential_policy, 'present': credentials_present,
                                 'evidence': list(credential_refs), 'basis': credential_note}
    if not credentials_present:
        reasons.append(MISSING_CREDENTIALS)

    if not archive.complete and ARCHIVE_INCOMPLETE not in reasons:
        reasons.append(ARCHIVE_INCOMPLETE)

    experimental = is_experimental(record, config)
    return ClaimReview(record.key, record.label, not reasons, tuple(dict.fromkeys(reasons)),
                       dimensions, float(score or 0.0), experimental)


def closeness_score(review):
    """Transparent closeness-to-target used to order experimental reserves.

    Technical fit dimensions dominate; the retrieval fusion score is a small
    deterministic tie-breaker (already scaled around 0..1 for RRF).
    """
    dims = review.dimensions
    score = 0.0
    if dims.get('atmosphere', {}).get('matches'):
        score += 3.0
    if dims.get('range', {}).get('matches'):
        score += 3.0
    if dims.get('clay', {}).get('matches'):
        score += 2.0
    if dims.get('finish', {}).get('matches'):
        score += 2.0
    if dims.get('trial', {}).get('fresh'):
        score += 1.0
    score += min(max(review.score, 0.0), 1.0)
    return round(score, 6)


def build_retest(record, review, query, config, closeness=0.0):
    """Route the follow-up 补试 for an experimental / near-miss card.

    Missing sample archive -> ``pending-archive`` (留待补档), no firing
    assignment.  A body change -> a NEW tile on the requested target body with
    an explicit prohibition on re-firing the historical tile on its original
    body.  Matching body -> one fresh re-fire on the same certified body.
    """
    archive = archive_state(record)
    target_body = _text(query.firing_brief.get('clay'))
    if not archive.complete:
        return RetestPlan(
            key=record.key, kind=RETEST_PENDING_ARCHIVE, assignable=False,
            action='archive-sample-card-first',
            instruction=f'{record.label} 缺样片档案字段（{"、".join(archive.missing)}），留待补档后再派补烧',
            tile_ref=archive.tile_ref, original_bodies=archive.bodies,
            missing=archive.missing, steps=['补齐样片档案（试片编号/批次/胎土/釉面/烧制时间）', '档案核验后重新生成补试派工'],
            closeness=closeness)

    body_change = bool(target_body) and target_body not in archive.bodies
    credential_gap = MISSING_CREDENTIALS in review.reasons
    steps = []
    if body_change:
        original = archive.bodies[0] if archive.bodies else '原胎'
        steps.append(f'在目标胎「{target_body}」上新制试片')
        steps.append('按委托温区与气氛补烧一次并留档')
        if credential_gap:
            steps.append('随补试补齐领用凭据')
        return RetestPlan(
            key=record.key, kind=RETEST_BODY_CHANGE, assignable=True,
            action='fire-new-tile-on-target-body',
            instruction=(f'{record.label} 的现有试片 {archive.tile_ref} 烧在原胎「{original}」上，'
                         f'与委托胎土「{target_body}」不符；需在「{target_body}」上新制试片补烧一次，'
                         f'不得把 {archive.tile_ref} 派去原胎「{original}」补烧'),
            target_body=target_body, original_bodies=archive.bodies, tile_ref=archive.tile_ref,
            reuse_existing_tile=False,
            forbidden=('refire-existing-tile-on-original-body', 'reuse-original-clay-body'),
            steps=tuple(steps), closeness=closeness)

    body = target_body or (archive.bodies[0] if archive.bodies else '')
    if TRIAL_EXPIRED in review.reasons:
        action = 'fire-fresh-tile-on-matching-body'
        instruction = f'{record.label} 的试片 {archive.tile_ref} 已过核验有效期，在匹配胎土「{body}」上新制试片复烧一次'
        steps.append(f'在「{body}」上重新制试片')
        steps.append('复烧一次并更新试片日期')
    else:
        action = 'refire-on-matching-body'
        instruction = f'{record.label} 与委托胎土匹配，只差一次复烧确认：在「{body}」上补烧一次'
        steps.append(f'在「{body}」上安排一次补烧')
    if credential_gap:
        steps.append('随补试补齐领用凭据')
    return RetestPlan(
        key=record.key, kind=RETEST_SAME_BODY, assignable=True, action=action,
        instruction=instruction, target_body=body, original_bodies=archive.bodies,
        tile_ref=archive.tile_ref, reuse_existing_tile=False,
        forbidden=(), steps=tuple(steps), closeness=closeness)
