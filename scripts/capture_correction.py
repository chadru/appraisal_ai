#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Capture a correction into your personal training log.

This is the write-path of the continuous-learning loop. EVERY correction —
a wrong number the appraiser fixed, a source error you caught, a methodology
instruction — should be captured through this script, as it happens.

    python scripts/capture_correction.py --stdin < correction.json
    python scripts/capture_correction.py --sync      # re-index all rows

Never append to training/corrections.jsonl by hand: this script dedupes on a
deterministic content id and, when the optional ML tier is installed
(requirements-ml.txt), also embeds the lesson into the local vector index so
retrieval sees it. A raw append silently skips indexing and the "get better
over time" loop breaks.

Your corrections are YOUR data. The training/ directory is gitignored — it
never leaves your machine and is never part of this repository.
"""
import argparse
import datetime
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SEED = os.path.join(ROOT, 'training', 'corrections.jsonl')

REQUIRED = ('case_id', 'section', 'issue_type', 'before', 'after')
ISSUE_TYPES = ('user_correction', 'extraction_error', 'source_error', 'methodology')
SEVERITIES = ('low', 'medium', 'high', 'critical')


def correction_id(rec):
    """Deterministic id: same lesson -> same id -> natural dedup."""
    basis = '|'.join(str(rec.get(k, '')) for k in ('case_id', 'section', 'before', 'after'))
    return f"{rec.get('case_id', '')}:{rec.get('section', '')}:" + \
        hashlib.sha256(basis.encode('utf-8')).hexdigest()[:16]


def validate(rec):
    missing = [k for k in REQUIRED if not str(rec.get(k, '')).strip()]
    if missing:
        raise ValueError(f'missing required field(s): {", ".join(missing)}')
    if rec.get('issue_type') not in ISSUE_TYPES:
        raise ValueError(f'issue_type must be one of {ISSUE_TYPES}')
    if rec.get('severity', 'medium') not in SEVERITIES:
        raise ValueError(f'severity must be one of {SEVERITIES}')


def load_seed():
    if not os.path.exists(SEED):
        return []
    rows = []
    with open(SEED, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def capture(rec):
    validate(rec)
    rec.setdefault('severity', 'medium')
    rec.setdefault('date', datetime.date.today().isoformat())
    rec.setdefault('tags', [])
    rec['id'] = correction_id(rec)

    existing = load_seed()
    if any(r.get('id') == rec['id'] for r in existing):
        return {'id': rec['id'], 'seed_appended': False, 'indexed': False,
                'note': 'duplicate — already captured'}

    os.makedirs(os.path.dirname(SEED), exist_ok=True)
    with open(SEED, 'a', encoding='utf-8') as f:
        f.write(json.dumps(rec, ensure_ascii=False) + '\n')

    indexed = False
    try:
        import correction_memory
        indexed = correction_memory.index_one(rec)
    except Exception:
        indexed = False  # Tier 1: JSONL only — retrieval reads the file directly
    return {'id': rec['id'], 'seed_appended': True, 'indexed': indexed}


def sync():
    """Idempotently (re)index every seed row — the vector index can never lag
    the JSONL. No-op (with a note) when the ML tier is not installed."""
    rows = load_seed()
    try:
        import correction_memory
        n = correction_memory.index_all(rows)
        return {'rows': len(rows), 'indexed': n}
    except Exception as e:
        return {'rows': len(rows), 'indexed': 0,
                'note': f'ML tier unavailable ({e.__class__.__name__}) — '
                        f'Tier 1 keyword retrieval reads the JSONL directly'}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--stdin', action='store_true',
                    help='read one correction as JSON from stdin')
    ap.add_argument('--sync', action='store_true',
                    help='re-index every seed row into the vector index')
    args = ap.parse_args()

    if args.sync:
        print(json.dumps(sync(), indent=2))
        return
    if args.stdin:
        rec = json.loads(sys.stdin.read())
        print(json.dumps(capture(rec), indent=2))
        return
    ap.print_help()


if __name__ == '__main__':
    sys.path.insert(0, HERE)
    main()
