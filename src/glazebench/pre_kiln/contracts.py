"""Contracts for the pre-kiln substitution suggestion list (开窑前替釉建议清单).

The list is the shift-facing planning layer that sits on top of the existing
retrieval funnel (intake -> edition -> gate -> recall -> ordering).  It splits
retrieved cards into two protected lanes:

* ``claim``   - glazes that pass every hard claim rule and can be handed to the
                master as 可领替釉 (the first is the primary pick, the next one
                is the extra backup that guards against a stock-out);
* ``reserve`` - the closest experimental glazes that are one re-firing away and
                keep a reserved slot so the lead is not lost for next shift.

Slot allocation is claim-protected first: experimental cards may only fill
seats left after every qualified claim has been seated.
"""

from dataclasses import dataclass, field

from ..domain import InputError, integer, wording


# Hard claim rejection codes (stable wire vocabulary).
ATMOSPHERE_MISMATCH = 'atmosphere-mismatch'   # 气氛不符 (oxidation/reduction/...)
CLAY_MISMATCH = 'clay-mismatch'               # 胎土不符
FINISH_MISMATCH = 'finish-mismatch'           # 釉面（质感/光泽）不符
TRIAL_EXPIRED = 'trial-expired'              # 试片过期
MISSING_CREDENTIALS = 'missing-credentials'   # 缺凭据
ARCHIVE_INCOMPLETE = 'sample-archive-incomplete'  # 缺样片档案
RANGE_INSUFFICIENT = 'range-insufficient'    # 烧成温域不能覆盖委托区间
HOLD_BLOCKED = 'active-withdrawal'            # 当班控制暂停（来自 gate）

REASON_TEXT = {
    ATMOSPHERE_MISMATCH: '烧成气氛与委托不符，拒绝领用',
    CLAY_MISMATCH: '胎土与委托不符，拒绝领用',
    FINISH_MISMATCH: '釉面质感与委托不符，拒绝领用',
    TRIAL_EXPIRED: '样片已超过核验有效期，拒绝领用',
    MISSING_CREDENTIALS: '缺少领用凭据，拒绝领用',
    ARCHIVE_INCOMPLETE: '缺样片档案，不能作为已核验替釉领用',
    RANGE_INSUFFICIENT: '烧成温域不能覆盖目标温区，拒绝领用',
    HOLD_BLOCKED: '当班控制台暂停该釉领用',
}

# Lane / status vocabulary.
LANE_CLAIM = 'claim'
LANE_RESERVE = 'reserve'

ROLE_PRIMARY = 'primary'
ROLE_BACKUP = 'backup'
ROLE_EXTRA_CLAIM = 'extra-claim'
ROLE_EXPERIMENTAL = 'experimental-reserve'
ROLE_EXPERIMENTAL_EXTRA = 'experimental-extra'

STATUS_READY = 'pre-kiln-ready'
STATUS_MANUAL = 'manual-review'

# Retest routing kinds (补试建议).
RETEST_BODY_CHANGE = 'retest-on-target-body'   # 需换胎：在目标胎上新制试片
RETEST_SAME_BODY = 'retest-on-matching-body'  # 胎土匹配：同胎补烧一次
RETEST_PENDING_ARCHIVE = 'pending-archive'    # 缺样片档案：留待补档

CREDENTIAL_POLICIES = ('evidence', 'strict', 'off')

# Meta keys that carry explicit claim credentials / clearance documents.
CREDENTIAL_MARKER_KEYS = (
    'credentials', 'credential', 'credential_ref', 'credential_id',
    'credential_ok', 'has_credentials', 'credentialed',
    'certificate', 'cert_ref', 'certification', 'certified', 'verified',
    'clearance', 'approved', 'approval', 'documentation', 'docs',
    'evidence_ref', 'warranty', 'qc_certificate',
)
CREDENTIAL_STATUS_VALID = {'valid', 'verified', 'current', 'ok', 'confirmed', 'cleared'}
CREDENTIAL_STATUS_INVALID = {'missing', 'invalid', 'expired', 'none', 'revoked', 'denied'}

EXPERIMENTAL_META_FLAGS = ('experimental', 'is_experimental', 'pilot', 'trial_formula')
EXPERIMENTAL_KIND_VALUES = {'experimental', 'experiment', 'pilot', 'research', 'lab'}
EXPERIMENTAL_TAG_WORDS = ('experiment', 'experimental', '实验', '试验釉')
EXPERIMENTAL_LOT_PREFIXES = ('FX', 'EXP', 'EX')


@dataclass(frozen=True)
class PreKilnConfig:
    """Resolved ``config.pre_kiln`` policy for one published edition."""

    slot_capacity: int = 3
    claim_quota: int = 2
    reserve_quota: int = 1
    max_trial_age: int = 2592000
    credential_policy: str = 'evidence'
    experimental_tags: tuple[str, ...] = EXPERIMENTAL_TAG_WORDS
    experimental_lot_prefixes: tuple[str, ...] = EXPERIMENTAL_LOT_PREFIXES

    @classmethod
    def parse(cls, raw):
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise InputError('pre_kiln: expected configuration mapping')
        capacity = integer(raw.get('slot_capacity', 3), 'pre-kiln slot capacity', 1, 20)
        claim_quota = integer(raw.get('claim_quota', 2), 'pre-kiln claim quota', 0, 20)
        reserve_quota = integer(raw.get('reserve_quota', 1), 'pre-kiln reserve quota', 0, 20)
        max_age = integer(raw.get('max_trial_age', 2592000), 'pre-kiln max trial age', 1, 315360000)
        policy = wording(raw.get('credential_policy', 'evidence'), 'credential policy', 16).casefold()
        if policy not in CREDENTIAL_POLICIES:
            raise InputError('credential_policy must be one of evidence, strict, off')
        tags = tuple(raw.get('experimental_tags', EXPERIMENTAL_TAG_WORDS))
        if not all(isinstance(item, str) and item.strip() for item in tags) or len(tags) > 24:
            raise InputError('experimental_tags: expected up to 24 strings')
        prefixes = tuple(raw.get('experimental_lot_prefixes', EXPERIMENTAL_LOT_PREFIXES))
        if not all(isinstance(item, str) and item.strip() for item in prefixes) or len(prefixes) > 24:
            raise InputError('experimental_lot_prefixes: expected up to 24 strings')
        return cls(capacity, claim_quota, reserve_quota, max_age, policy,
                   tuple(item.strip().casefold() for item in tags),
                   tuple(item.strip().casefold() for item in prefixes))

    def to_dict(self):
        return {
            'slot_capacity': self.slot_capacity,
            'claim_quota': self.claim_quota,
            'reserve_quota': self.reserve_quota,
            'max_trial_age': self.max_trial_age,
            'credential_policy': self.credential_policy,
            'experimental_tags': list(self.experimental_tags),
            'experimental_lot_prefixes': list(self.experimental_lot_prefixes),
        }


@dataclass(frozen=True)
class ArchiveState:
    """The sample-piece archive (样片档案) behind one glaze card."""

    complete: bool
    missing: tuple[str, ...]
    tile_ref: str = ''
    lot: str = ''
    bodies: tuple[str, ...] = ()
    finish: str = ''
    trial_at: int | None = None

    def to_dict(self):
        return {'complete': self.complete, 'missing': list(self.missing),
                'tile_ref': self.tile_ref, 'lot': self.lot,
                'clay_bodies': list(self.bodies), 'finish': self.finish,
                'trial_at': self.trial_at}


@dataclass(frozen=True)
class ClaimReview:
    key: str
    label: str
    claimable: bool
    reasons: tuple[str, ...]
    dimensions: dict = field(default_factory=dict)
    score: float = 0.0
    experimental: bool = False

    def to_dict(self):
        return {'id': self.key, 'label': self.label, 'decision': 'claimable' if self.claimable else 'rejected',
                'claimable': self.claimable, 'reasons': list(self.reasons),
                'reason_text': {code: REASON_TEXT.get(code, code) for code in self.reasons},
                'dimensions': self.dimensions, 'score': round(self.score, 6),
                'experimental': self.experimental}


@dataclass(frozen=True)
class RetestPlan:
    key: str
    kind: str
    assignable: bool
    action: str
    instruction: str
    target_body: str = ''
    original_bodies: tuple[str, ...] = ()
    tile_ref: str = ''
    reuse_existing_tile: bool = False
    forbidden: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    steps: tuple[str, ...] = ()
    closeness: float = 0.0

    def to_dict(self):
        return {'id': self.key, 'kind': self.kind, 'assignable': self.assignable,
                'action': self.action, 'instruction': self.instruction,
                'target_body': self.target_body, 'original_bodies': list(self.original_bodies),
                'tile_ref': self.tile_ref, 'reuse_existing_tile': self.reuse_existing_tile,
                'forbidden': list(self.forbidden), 'missing_archive_fields': list(self.missing),
                'steps': list(self.steps), 'closeness': round(self.closeness, 6)}


@dataclass(frozen=True)
class SlotAssignment:
    position: int
    key: str
    lane: str
    role: str
    label: str
    score: float
    review: dict
    retest: dict | None = None

    def to_dict(self):
        return {'position': self.position, 'lane': self.lane, 'role': self.role,
                'id': self.key, 'label': self.label, 'score': round(self.score, 6),
                'claim': self.review, 'retest': self.retest}
