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
import contextlib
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


@contextlib.contextmanager
def _seed_lock():
    """Exclusive cross-process lock around the read-check-append sequence.

    Without this, N concurrent captures of the same lesson all pass the
    dedup check and all append (observed: 48 simultaneous captures → 48
    identical rows). POSIX uses flock; Windows uses msvcrt byte locking.
    """
    lock_path = SEED + '.lock'
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    f = open(lock_path, 'a+')
    try:
        try:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        except ImportError:
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        f.close()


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

    with _seed_lock():
        existing = load_seed()
        if any(r.get('id') == rec['id'] for r in existing):
            return {'id': rec['id'], 'seed_appended': False, 'indexed': False,
                    'note': 'duplicate — already captured'}
        with open(SEED, 'a', encoding='utf-8') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')

    indexed = False
    index_error = None
    try:
        import correction_memory
        indexed = correction_memory.index_one(rec)
    except ImportError:
        pass  # Tier 1: JSONL only — retrieval reads the file directly
    except Exception as e:  # real indexing failure — say so, don't hide it
        index_error = f'{e.__class__.__name__}: {e}'
        print(f'WARNING: vector indexing failed ({index_error}). The lesson IS '
              f'saved in the JSONL; run capture_correction.py --sync after '
              f'fixing the index.', file=sys.stderr)

    out = {'id': rec['id'], 'seed_appended': True, 'indexed': indexed}
    if index_error:
        out['index_error'] = index_error
    return out


def sync():
    """Transactionally reconcile the vector index with the JSONL: upsert every
    seed row AND prune index entries whose row was deleted (so removing a
    confidential lesson from the JSONL also removes its vector). No-op with a
    note when the ML tier is not installed."""
    with _seed_lock():
        rows = load_seed()
    try:
        import correction_memory
    except ImportError as e:
        return {'rows': len(rows), 'indexed': 0,
                'note': f'correction_memory not importable ({e})'}
    try:
        result = correction_memory.sync_index(rows)
    except Exception as e:
        return {'rows': len(rows), 'indexed': 0,
                'error': f'index sync failed — {e.__class__.__name__}: {e}'}
    return {'rows': len(rows), **result}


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
