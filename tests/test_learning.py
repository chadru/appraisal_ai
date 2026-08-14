# -*- coding: utf-8 -*-
"""Smoke tests for the continuous-learning loop (Tier 1 — no ML deps required).

Run:  python tests/test_learning.py
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'scripts'))

import capture_correction  # noqa: E402
import correction_memory  # noqa: E402

# Force Tier 1 so tests never touch a real vector index (or download a model)
# even on machines where requirements-ml.txt happens to be installed.
correction_memory.HAS_ML = False

SAMPLE = {
    'case_id': 'demo-project',
    'section': 'land_grid',
    'issue_type': 'source_error',
    'severity': 'high',
    'before': 'Used aggregator land area of 48,787 SF for the comp.',
    'after': 'Always recompute $/SF from the assessor parcel area; aggregator '
             'area fields are unreliable.',
    'trigger_text': 'comp land area aggregator assessor square feet',
    'rationale': 'Aggregator area errors up to 4x observed.',
    'evidence_source': 'county assessor card',
    'tags': ['comps', 'verification'],
}


def _sandbox():
    tmp = tempfile.mkdtemp()
    seed = os.path.join(tmp, 'corrections.jsonl')
    capture_correction.SEED = seed
    correction_memory.SEED = seed
    return tmp


def test_capture_and_dedup():
    tmp = _sandbox()
    try:
        r1 = capture_correction.capture(dict(SAMPLE))
        assert r1['seed_appended'] is True
        r2 = capture_correction.capture(dict(SAMPLE))
        assert r2['seed_appended'] is False, 'duplicate was not deduped'
        assert r1['id'] == r2['id'], 'deterministic id changed between captures'
        rows = capture_correction.load_seed()
        assert len(rows) == 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_validation_rejects_incomplete():
    tmp = _sandbox()
    try:
        bad = dict(SAMPLE)
        bad['before'] = ''
        try:
            capture_correction.capture(bad)
        except ValueError:
            return
        raise AssertionError('capture accepted a record with empty before')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_keyword_retrieval_finds_relevant_lesson():
    tmp = _sandbox()
    try:
        capture_correction.capture(dict(SAMPLE))
        other = dict(SAMPLE)
        other['section'] = 'narrative_dates'
        other['before'] = 'Report date matched effective date.'
        other['after'] = 'Set date of report independently of the DOV.'
        other['trigger_text'] = 'report date effective date DOV'
        other['tags'] = ['dates']
        capture_correction.capture(other)

        hits = correction_memory.keyword_query(
            'building the comp grid, need land area for a comparable', n=3)
        assert hits, 'no hits returned'
        assert hits[0]['section'] == 'land_grid', \
            f"wrong top hit: {hits[0]['section']}"

        dated = correction_memory.keyword_query('date of report', n=3,
                                                tags_any=['dates'])
        assert dated and dated[0]['section'] == 'narrative_dates'
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_concurrent_captures_write_one_row():
    """Regression: N simultaneous captures of the same lesson must dedupe to
    ONE row (previously an unlocked read/check/append wrote N copies)."""
    import threading
    tmp = _sandbox()
    try:
        errors = []

        def worker():
            try:
                capture_correction.capture(dict(SAMPLE))
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors, f'capture raised under concurrency: {errors[:3]}'
        rows = capture_correction.load_seed()
        assert len(rows) == 1, f'race produced {len(rows)} rows, expected 1'
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_sync_is_safe_without_ml_tier():
    tmp = _sandbox()
    try:
        capture_correction.capture(dict(SAMPLE))
        result = capture_correction.sync()
        assert result['rows'] == 1
        # indexed may be 0 (tier 1) or 1 (ml installed) — both are valid
        assert result['indexed'] in (0, 1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith('test_') and callable(fn):
            try:
                fn()
                print(f'PASS {name}')
            except Exception as e:  # noqa: BLE001
                print(f'FAIL {name}: {e}')
                failures += 1
    print('---')
    sys.exit(1 if failures else 0)
