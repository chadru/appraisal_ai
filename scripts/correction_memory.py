#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Retrieve past lessons before you repeat their mistakes.

Read-path of the continuous-learning loop. Query BEFORE drafting or editing a
section, so lessons learned on earlier projects get applied automatically:

    python scripts/correction_memory.py query --text "building the land grid" --n 5
    python scripts/correction_memory.py stats

Two tiers, auto-detected:

  Tier 1 (default, no extra dependencies)
      Keyword-overlap scoring over training/corrections.jsonl. Below a few
      hundred lessons this is genuinely effective — and when this tool runs
      inside Claude Code, the model itself reads the top matches and applies
      them with full understanding.

  Tier 2 (optional: pip install -r requirements-ml.txt)
      Semantic search — sentence-transformers embeddings in a local chromadb
      index at training/index/. The JSONL stays the source of truth; the
      index is a derived artifact (rebuild any time with capture_correction.py
      --sync).

Your corrections are YOUR data: stored locally, never uploaded by this tool.
(Retrieved lessons do enter the model context during a session, like any file
you ask Claude to read.)
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SEED = os.path.join(ROOT, 'training', 'corrections.jsonl')
INDEX_DIR = os.path.join(ROOT, 'training', 'index')
_COLLECTION = 'corrections'

# ── Tier detection ───────────────────────────────────────────────────────────
try:
    import chromadb  # noqa: F401
    from sentence_transformers import SentenceTransformer  # noqa: F401
    HAS_ML = True
except ImportError:
    HAS_ML = False

_model = None
_client = None


def _embedder():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2')
    return _model


def _collection():
    global _client
    if _client is None:
        import chromadb
        os.makedirs(INDEX_DIR, exist_ok=True)
        _client = chromadb.PersistentClient(path=INDEX_DIR)
    return _client.get_or_create_collection(_COLLECTION)


def _doc_text(rec):
    return ' | '.join(str(rec.get(k, '')) for k in
                      ('section', 'trigger_text', 'before', 'after', 'rationale')) + \
        ' | ' + ' '.join(rec.get('tags', []))


# ── Shared ───────────────────────────────────────────────────────────────────

def load_corrections():
    if not os.path.exists(SEED):
        return []
    rows = []
    with open(SEED, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _filter(rows, section=None, tags_any=None):
    out = rows
    if section:
        out = [r for r in out if r.get('section') == section]
    if tags_any:
        want = set(tags_any)
        out = [r for r in out if want & set(r.get('tags', []))]
    return out


# ── Tier 1: keyword retrieval ────────────────────────────────────────────────

_WORD = re.compile(r'[a-z0-9$%]+')


def _tokens(text):
    return set(_WORD.findall(text.lower()))


def keyword_query(text, n=5, section=None, tags_any=None):
    rows = _filter(load_corrections(), section, tags_any)
    q = _tokens(text)
    scored = []
    for r in rows:
        doc = _tokens(_doc_text(r))
        if not doc:
            continue
        overlap = len(q & doc)
        if overlap:
            scored.append((overlap / (len(q) ** 0.5), r))
    scored.sort(key=lambda t: -t[0])
    return [r for _, r in scored[:n]]


# ── Tier 2: semantic retrieval ───────────────────────────────────────────────

def index_one(rec):
    if not HAS_ML:
        return False
    col = _collection()
    emb = _embedder().encode([_doc_text(rec)]).tolist()
    col.upsert(ids=[rec['id']], embeddings=emb, documents=[_doc_text(rec)],
               metadatas=[{'section': rec.get('section', ''),
                           'severity': rec.get('severity', ''),
                           'date': rec.get('date', '')}])
    return True


def index_all(rows):
    if not HAS_ML:
        return 0
    n = 0
    for rec in rows:
        if rec.get('id') and index_one(rec):
            n += 1
    return n


def sync_index(rows):
    """Transactionally reconcile the index with the seed rows: upsert every
    row with an id AND delete index entries whose row no longer exists in the
    JSONL — deleting a confidential lesson must also delete its vector."""
    if not HAS_ML:
        return {'indexed': 0, 'pruned': 0,
                'note': 'ML tier not installed — Tier 1 keyword retrieval '
                        'reads the JSONL directly'}
    col = _collection()
    keep = {r['id'] for r in rows if r.get('id')}
    existing = set(col.get(include=[])['ids'])
    stale = sorted(existing - keep)
    if stale:
        col.delete(ids=stale)
    skipped = sum(1 for r in rows if not r.get('id'))
    out = {'indexed': index_all(rows), 'pruned': len(stale)}
    if skipped:
        out['skipped_no_id'] = skipped
    return out


def semantic_query(text, n=5, section=None, tags_any=None):
    if not HAS_ML:
        return keyword_query(text, n, section, tags_any)
    rows = load_corrections()
    col = _collection()
    if col.count() == 0:
        return keyword_query(text, n, section, tags_any)
    # STALENESS GUARD: if the index disagrees with the JSONL (rows added
    # without indexing, or rows deleted without pruning), the JSONL is the
    # source of truth — fall back to keyword retrieval and say so.
    n_ids = sum(1 for r in rows if r.get('id'))
    if col.count() != n_ids:
        print(f'NOTE: vector index out of sync with corrections.jsonl '
              f'({col.count()} indexed vs {n_ids} rows) — using keyword '
              f'retrieval. Run: python scripts/capture_correction.py --sync',
              file=sys.stderr)
        return keyword_query(text, n, section, tags_any)
    emb = _embedder().encode([text]).tolist()
    res = col.query(query_embeddings=emb, n_results=min(n * 3, max(col.count(), 1)))
    by_id = {r['id']: r for r in rows}
    hits = [by_id[i] for i in res['ids'][0] if i in by_id]
    return _filter(hits, section, tags_any)[:n]


def query(text, n=5, section=None, tags_any=None):
    """Best-available retrieval for the current install."""
    return semantic_query(text, n, section, tags_any) if HAS_ML else \
        keyword_query(text, n, section, tags_any)


# ── CLI ──────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest='cmd')

    q = sub.add_parser('query', help='retrieve relevant past lessons')
    q.add_argument('--text', required=True)
    q.add_argument('--n', type=int, default=5)
    q.add_argument('--section')
    q.add_argument('--tags-any', nargs='*')

    sub.add_parser('sync', help='(re)index all seed rows — ML tier only')
    sub.add_parser('stats', help='seed/index counts and active tier')

    args = ap.parse_args()
    if args.cmd == 'query':
        hits = query(args.text, args.n, args.section, args.tags_any)
        print(json.dumps(hits, indent=2, ensure_ascii=False))
    elif args.cmd == 'sync':
        out = sync_index(load_corrections())
        out['tier'] = 'ml' if HAS_ML else 'keyword'
        print(json.dumps(out, indent=2))
    elif args.cmd == 'stats':
        rows = load_corrections()
        print(json.dumps({'corrections': len(rows),
                          'tier': 'ml (semantic)' if HAS_ML else 'keyword (tier 1)',
                          'sections': sorted({r.get('section', '') for r in rows})},
                         indent=2))
    else:
        ap.print_help()


if __name__ == '__main__':
    sys.path.insert(0, HERE)
    main()
