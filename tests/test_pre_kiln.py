"""Acceptance tests for the pre-kiln substitution suggestion list.

Covers the brief's operating rules:

* shift slots are allocated by the system with claim protection plus one
  experimental reserve seat (多给一份可领替釉 / 留一格);
* retrieval truncation can never push a qualified order to manual-review when
  experimental cards dominate the candidate grid;
* clay / glaze-surface / atmosphere mismatch, expired tiles and missing
  credentials are refused for claim;
* body-change tiles are routed to a new tile on the target body and are never
  re-fired on the original body; cards without sample archives wait for
  archiving (留待补档).
"""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler
import json
import unittest

from glazebench.api import PRE_KILN_ENDPOINT, ROUTES, credentials, server
from glazebench.domain import FiringSnapshot, GlazeReplacement, GlazeSample, KilnRelease
from glazebench.engine import FiringDesk, fixture_at, sample_actor
from glazebench.glaze_notation.service import prepare
from glazebench.pre_kiln import (
    RETEST_BODY_CHANGE,
    RETEST_PENDING_ARCHIVE,
    STATUS_MANUAL,
    STATUS_READY,
    PreKilnConfig,
    build_pre_kiln_list,
    compose_plan,
)
from glazebench.pre_kiln.contracts import (
    CLAY_MISMATCH,
    FINISH_MISMATCH,
    MISSING_CREDENTIALS,
    ARCHIVE_INCOMPLETE,
    TRIAL_EXPIRED,
)
from glazebench.prekiln.service import build_pre_kiln_list as shim_build


FIXTURE_DIR = Path(__file__).resolve().parents[1] / 'sample_data'


def load_fixture(name):
    return fixture_at(FIXTURE_DIR / name)


class PreKilnCase(unittest.TestCase):
    fixture_name = 'prekiln_specs.json'

    def setUp(self):
        self.scratch = TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.demo = load_fixture(self.fixture_name)
        self.path = Path(self.scratch.name) / 'desk.sqlite'
        self.desk = FiringDesk(self.path, lambda: self.demo['clock'])
        self.desk.seed(self.demo)
        self.actor = sample_actor(self.demo)
        self.request = deepcopy(self.demo['request'])
        self.frame, _ = self.desk.store.frame(self.demo['clock'])
        self.query = prepare(self.request, self.actor, self.frame, self.demo['clock'])

    def plan(self, request=None, actor=None):
        return self.desk.pre_kiln_list(deepcopy(request or self.request), actor or self.actor)

    def by_id(self, document, section):
        return {item['id']: item for item in document[section]}

    def slot_by_id(self, document, key):
        return next(slot for slot in document['slots'] if slot['id'] == key)


class TestShiftListOnDedicatedFixture(PreKilnCase):
    def test_list_is_ready_with_primary_and_one_extra_backup(self):
        plan = self.plan()
        self.assertEqual(plan['status'], STATUS_READY)
        self.assertEqual(plan['summary']['claimable_matches'], 2)
        lanes = [(slot['position'], slot['lane'], slot['role'], slot['id']) for slot in plan['slots']]
        self.assertEqual(lanes[0], (1, 'claim', 'primary', 'pk-claim-primary'))
        self.assertEqual(lanes[1], (2, 'claim', 'backup', 'pk-claim-backup'))
        # The extra backup is a distinct physical lot, not a duplicate row.
        primary = self.by_id(plan, 'claimable')['pk-claim-primary']
        backup = self.by_id(plan, 'claimable')['pk-claim-backup']
        self.assertTrue(primary['claimable'] and backup['claimable'])
        self.assertNotEqual(primary['dimensions']['credentials']['evidence'],
                            backup['dimensions']['credentials']['evidence'])
        self.assertEqual(plan['allocation']['claim_seats'], 2)
        self.assertTrue(plan['allocation']['qualified_match_protected'])

    def test_one_slot_is_reserved_for_the_closest_experimental(self):
        plan = self.plan()
        reserve_slots = [slot for slot in plan['slots'] if slot['lane'] == 'reserve']
        self.assertEqual(len(reserve_slots), 1)
        self.assertEqual(reserve_slots[0]['role'], 'experimental-reserve')
        # The overdue-but-same-body experiment is the closest one-refire lead.
        self.assertEqual(reserve_slots[0]['id'], 'pk-exp-refire')
        self.assertEqual(reserve_slots[0]['retest']['kind'], 'retest-on-matching-body')
        self.assertEqual(plan['allocation']['reserve_seats'], 1)
        self.assertIn('留一格', ''.join(plan['shift_checklist']))

    def test_clay_finish_and_atmosphere_mismatches_are_refused(self):
        plan = self.plan()
        rejected = self.by_id(plan, 'rejected')
        self.assertIn(CLAY_MISMATCH, rejected['pk-clay-mismatch']['reasons'])
        self.assertIn(FINISH_MISMATCH, rejected['pk-finish-mismatch']['reasons'])
        # Refused cards can never occupy a claim slot.
        self.assertFalse(any(slot['id'] == 'pk-clay-mismatch' and slot['lane'] == 'claim'
                             for slot in plan['slots']))
        self.assertFalse(any(slot['id'] == 'pk-finish-mismatch' for slot in plan['slots']))
        # Atmosphere mismatch is enforced by the firing gate before recall.
        self.assertEqual(plan['gate_exclusions'].get('fit-profile-missing'), 1)
        self.assertNotIn('pk-atmos-mismatch', self.by_id(plan, 'rejected'))

    def test_expired_tile_is_refused_for_claim(self):
        plan = self.plan()
        review = self.by_id(plan, 'rejected')['pk-exp-refire']
        self.assertIn(TRIAL_EXPIRED, review['reasons'])
        self.assertFalse(review['claimable'])
        self.assertGreater(review['dimensions']['trial']['age'],
                            plan['policy']['max_trial_age'])

    def test_missing_credentials_are_refused(self):
        plan = self.plan()
        body_swap = self.by_id(plan, 'rejected')['pk-exp-bodychange']
        self.assertIn(MISSING_CREDENTIALS, body_swap['reasons'])
        self.assertFalse(body_swap['claimable'])
        # Strict policy refuses even inspection-only evidence.
        strict_frame = FiringSnapshot(
            self.frame.recipe_revision,
            {**self.frame.data, 'config': {**self.frame.data.get('config', {}),
                                           'pre_kiln': {'credential_policy': 'strict'}}})
        strict = build_pre_kiln_list(self.query, strict_frame,
                                    self._source(), self._admitted(), self._denials(), self._offers())
        primary = self.by_id(strict, 'rejected').get('pk-claim-primary')
        self.assertIsNone(primary)  # primary carries explicit credentials, stays claimable
        body = self.by_id(strict, 'rejected')['pk-exp-refire']
        self.assertIn(MISSING_CREDENTIALS, body['reasons'])

    def test_body_change_tile_is_never_rerouted_to_original_body(self):
        plan = self.plan()
        plans = {item['id']: item for item in plan['retest_suggestions']}
        plan_doc = plans['pk-exp-bodychange']
        self.assertEqual(plan_doc['kind'], RETEST_BODY_CHANGE)
        self.assertTrue(plan_doc['assignable'])
        self.assertEqual(plan_doc['target_body'], 'smooth-stoneware')
        self.assertEqual(plan_doc['original_bodies'], ['paper-clay'])
        self.assertEqual(plan_doc['tile_ref'], 'T-EXP-BODY')
        self.assertFalse(plan_doc['reuse_existing_tile'])
        self.assertIn('refire-existing-tile-on-original-body', plan_doc['forbidden'])
        self.assertIn('T-EXP-BODY', plan_doc['instruction'])
        self.assertIn('paper-clay', plan_doc['instruction'])
        self.assertIn('smooth-stoneware', plan_doc['instruction'])
        # The seated reserve (same-body case) is explicitly allowed a re-fire.
        seated = self.slot_by_id(plan, 'pk-exp-refire')['retest']
        self.assertEqual(seated['kind'], 'retest-on-matching-body')
        self.assertEqual(seated['target_body'], 'smooth-stoneware')
        self.assertEqual(seated['forbidden'], [])

    def test_missing_sample_archive_waits_for_archiving(self):
        plan = self.plan()
        pending = self.by_id(plan, 'pending_archive')
        card = pending['pk-exp-noarchive']
        self.assertEqual(card['kind'], RETEST_PENDING_ARCHIVE)
        self.assertFalse(card['assignable'])
        self.assertIn('tile_ref', card['missing_archive_fields'])
        self.assertIn('lot', card['missing_archive_fields'])
        self.assertIn('trial_at', card['missing_archive_fields'])
        self.assertNotIn('pk-exp-noarchive', self.by_id(plan, 'retest_suggestions'))
        self.assertFalse(any(slot['id'] == 'pk-exp-noarchive' for slot in plan['slots']))
        self.assertTrue(any('留待补档' in line for line in plan['shift_checklist']))

    def test_receipt_from_existing_substitute_entry_carries_the_list(self):
        receipt = self.desk.decide(deepcopy(self.request), self.actor)
        self.assertEqual(receipt['status'], 'substitute-tested-glaze')
        self.assertIn('pre_kiln', receipt)
        self.assertEqual(receipt['pre_kiln']['status'], STATUS_READY)
        self.assertEqual([item['id'] for item in receipt['items']],
                         ['pk-claim-primary', 'pk-claim-backup'])

    def test_shim_import_path_exposes_same_builder(self):
        self.assertIs(shim_build, build_pre_kiln_list)

    # Pipeline stage helpers for the strict-policy test.
    def _source(self):
        from glazebench.kiln_readings.service import resolve
        return resolve(self.frame, self.query)

    def _admitted(self):
        from glazebench.firing_match.service import filter_records
        admitted, _ = filter_records(self.query, self._source(), self.frame)
        return admitted

    def _denials(self):
        from glazebench.firing_match.service import filter_records
        _, denials = filter_records(self.query, self._source(), self.frame)
        return denials

    def _offers(self):
        from glazebench.pigment_channels.service import retrieve
        return retrieve(self.query, self._source(), self._admitted(), self.frame)


class TestShippedSamplePlantsBodyChangeScenario(PreKilnCase):
    fixture_name = 'glaze_specs.json'

    def test_glz03_is_claim_and_glz05_reserve_with_body_change_routing(self):
        plan = self.plan()
        self.assertEqual(plan['status'], STATUS_READY)
        self.assertEqual([(s['id'], s['lane'], s['role']) for s in plan['slots']],
                         [('glz-03', 'claim', 'primary'),
                          ('glz-05', 'reserve', 'experimental-reserve')])
        glz03 = self.slot_by_id(plan, 'glz-03')
        self.assertEqual(glz03['claim']['reasons'], [])
        glz05_retest = self.slot_by_id(plan, 'glz-05')['retest']
        self.assertEqual(glz05_retest['kind'], RETEST_BODY_CHANGE)
        self.assertEqual(glz05_retest['target_body'], 'smooth-stoneware')
        self.assertEqual(glz05_retest['original_bodies'], ['paper-clay'])
        self.assertEqual(glz05_retest['tile_ref'], 'S-40')
        self.assertFalse(glz05_retest['reuse_existing_tile'])
        self.assertIn('refire-existing-tile-on-original-body', glz05_retest['forbidden'])
        # Gate-attributed mismatches still conserve the funnel counts.
        self.assertEqual(plan['gate_exclusions']['range-insufficient'], 1)
        self.assertEqual(plan['gate_exclusions']['fit-profile-missing'], 1)


def synthetic_record(key, **meta):
    raw = {'id': key, 'label': f'Celadon satin {key}', 'group': 'green',
           'text': f'Celadon satin {key}', 'tags': ['celadon', 'satin'],
           'begin': 0, 'until': 2 ** 52, 'updated': 0, 'meta': meta}
    return GlazeSample.parse(raw)


def synthetic_offer(record, score=0.2):
    return GlazeReplacement(record, score, ('name-match', 'attribute-match'),
                           {'matched': ('celadon', 'satin')})


class TestAllocationInvariant(unittest.TestCase):
    def setUp(self):
        self.scratch = TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        demo = load_fixture('prekiln_specs.json')
        desk = FiringDesk(Path(self.scratch.name) / 'a.sqlite', lambda: demo['clock'])
        desk.seed(demo)
        actor = sample_actor(demo)
        frame, _ = desk.store.frame(demo['clock'])
        self.query = prepare(deepcopy(demo['request']), actor, frame, demo['clock'])
        self.frame = FiringSnapshot(KilnRelease(7, 7, 'synthetic'), {'config': {}})

    def claim_record(self, key='qualified-claim'):
        return synthetic_record(key, profiles=['oxidation'], range=[1180, 1240],
                                clay_bodies=['smooth-stoneware'], finish='satin',
                                tile_ref=f'T-{key}', lot=f'L-{key}', trial_at=19900,
                                quality=0.9, checks=10, credentials=['CRED-OK'],
                                zone='shared-kiln', distance=1)

    def experiment_record(self, key):
        return synthetic_record(key, experimental=True, profiles=['oxidation'],
                                 range=[1130, 1290], clay_bodies=['paper-clay'],
                                 finish='satin', tile_ref=f'T-{key}', lot=f'FX-{key}',
                                 trial_at=19900, zone='shared-kiln', distance=5)

    def pool_with_experiments_first(self, experiment_count=5):
        pool = [synthetic_offer(self.experiment_record(f'exp-{i}'), 0.3 - i * 0.01)
                for i in range(experiment_count)]
        pool.append(synthetic_offer(self.claim_record(), 0.05))
        return pool

    def test_experiments_cannot_fill_slots_ahead_of_qualified_claim(self):
        config = PreKilnConfig(slot_capacity=3, claim_quota=2, reserve_quota=1)
        plan = compose_plan(self.query, self.frame, config,
                           self.pool_with_experiments_first(), denials={})
        self.assertEqual(plan['status'], STATUS_READY)
        self.assertEqual(plan['slots'][0]['lane'], 'claim')
        self.assertEqual(plan['slots'][0]['id'], 'qualified-claim')
        self.assertTrue(plan['allocation']['qualified_match_protected'])
        self.assertTrue(plan['allocation']['quota_claims_before_reserves'])
        self.assertEqual([s['lane'] for s in plan['slots']],
                         ['claim', 'reserve', 'reserve'])
        self.assertEqual(plan['summary']['claimable_matches'], 1)

    def test_tight_capacity_still_seats_the_qualified_claim(self):
        config = PreKilnConfig(slot_capacity=1, claim_quota=2, reserve_quota=1)
        plan = compose_plan(self.query, self.frame, config,
                           self.pool_with_experiments_first(), denials={})
        self.assertEqual(plan['status'], STATUS_READY)
        self.assertEqual(len(plan['slots']), 1)
        self.assertEqual(plan['slots'][0]['id'], 'qualified-claim')
        self.assertEqual(plan['allocation']['reserve_seats'], 0)

    def test_no_qualified_match_returns_manual_with_retest_route(self):
        config = PreKilnConfig(slot_capacity=3, claim_quota=2, reserve_quota=1)
        pool = [synthetic_offer(self.experiment_record('only-exp'), 0.2)]
        plan = compose_plan(self.query, self.frame, config, pool, denials={})
        self.assertEqual(plan['status'], STATUS_MANUAL)
        self.assertEqual(plan['manual_reasons'][0], 'no-claimable-match')
        self.assertEqual(plan['slots'][0]['lane'], 'reserve')
        self.assertEqual(plan['retest_suggestions'][0]['kind'], RETEST_BODY_CHANGE)

    def test_truncated_retrieval_trace_is_reported_but_claim_survives(self):
        # The engine entry's recall budget slices the returned offers; the list
        # builder traces the full pool and keeps the qualified claim.
        config = PreKilnConfig(slot_capacity=3)
        trace = {'budget': 1, 'total': 6, 'returned': 1, 'truncated': True}
        plan = compose_plan(self.query, self.frame, config,
                            self.pool_with_experiments_first(), denials={}, trace=trace,
                            entry_offers=[self.pool_with_experiments_first()[0]])
        self.assertTrue(plan['retrieval']['truncated'])
        self.assertEqual(plan['retrieval']['budget'], 1)
        self.assertEqual(plan['status'], STATUS_READY)
        self.assertIn('qualified-claim', [s['id'] for s in plan['slots']])

    def test_invalid_pre_kiln_config_fails_clearly(self):
        with self.assertRaisesRegex(Exception, 'slot capacity|credential_policy|configuration'):
            PreKilnConfig.parse({'slot_capacity': 999})
        with self.assertRaisesRegex(Exception, 'credential_policy'):
            PreKilnConfig.parse({'credential_policy': 'whatever'})


class TestTruncationAtEngineEntry(PreKilnCase):
    def test_small_recall_budget_does_not_force_manual_with_qualified_match(self):
        publication = {
            'expected_cursor': 1,
            'effective': self.demo['clock'],
            'patch': {'config': {
                'retrieval': {'budget': 1, 'per_channel': 20, 'fusion_rank': 12},
                'ranking': {'minimum_score': 0, 'fresh_seconds': 86400, 'group_cap': 2},
                'pre_kiln': {'slot_capacity': 3, 'claim_quota': 2, 'reserve_quota': 1,
                             'max_trial_age': 5000, 'credential_policy': 'evidence'},
            }},
        }
        receipt = self.desk.publish(publication)
        self.assertEqual(receipt['cursor'], 2)
        plan = self.plan()
        self.assertTrue(plan['retrieval']['truncated'])
        self.assertEqual(plan['retrieval']['budget'], 1)
        self.assertEqual(plan['retrieval']['entry_returned'], 1)
        self.assertEqual(plan['status'], STATUS_READY)
        seated = [(slot['id'], slot['lane']) for slot in plan['slots']]
        self.assertIn(('pk-claim-primary', 'claim'), seated)
        self.assertIn(('pk-claim-backup', 'claim'), seated)


class TestPreKilnHttpRoute(PreKilnCase):
    def start(self):
        instance = server(self.desk, credentials({}, self.demo), '127.0.0.1', 0)
        worker = Thread(target=instance.serve_forever, kwargs={'poll_interval': .02}, daemon=True)
        worker.start()
        self.addCleanup(instance.server_close)
        self.addCleanup(worker.join, 3)
        self.addCleanup(instance.shutdown)
        return instance

    def call(self, service, suffix, body=None, key='field-demo-local'):
        content = None if body is None else json.dumps(body).encode()
        target = Request(f'http://127.0.0.1:{service.server_port}{suffix}', data=content,
                        headers={'Content-Type': 'application/json',
                                 'Authorization': f'Bearer {key}'})
        opener = build_opener(ProxyHandler({}))
        try:
            response = opener.open(target, timeout=3)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)

    def test_route_registered_and_authorized(self):
        self.assertIn(PRE_KILN_ENDPOINT, ROUTES['POST'])
        service = self.start()
        status, routes = self.call(service, '/routes')
        self.assertEqual(status, 200)
        self.assertIn(PRE_KILN_ENDPOINT, routes['POST'])

        ok, plan = self.call(service, PRE_KILN_ENDPOINT, self.request)
        self.assertEqual(ok, 200)
        self.assertEqual(plan['status'], STATUS_READY)
        self.assertEqual(plan['slots'][0]['id'], 'pk-claim-primary')

        unauthorized, error = self.call(service, PRE_KILN_ENDPOINT, self.request, key='bad-token')
        self.assertEqual(unauthorized, 401)
        self.assertIn('credentials', error['error'])

        # A reader identity (non-operator) may read the shift list, same as /substitute.
        reader_status, reader_plan = self.call(service, PRE_KILN_ENDPOINT, self.request,
                                               key='field-reader-local')
        self.assertEqual(reader_status, 200)
        self.assertEqual(reader_plan['status'], STATUS_READY)

        # The existing decision endpoint now also returns the list section.
        decision_status, decision = self.call(service, '/substitute', self.request)
        self.assertEqual(decision_status, 200)
        self.assertIn('pre_kiln', decision)
        self.assertEqual(decision['pre_kiln']['slots'][0]['id'], 'pk-claim-primary')

    def test_validation_error_is_bad_request(self):
        service = self.start()
        bad = dict(self.request, limit=0)
        status, body = self.call(service, PRE_KILN_ENDPOINT, bad)
        self.assertEqual(status, 400)
        self.assertIn('limit', body['error'])


if __name__ == '__main__':
    unittest.main()
