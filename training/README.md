# training/ — Your Personal Learning Data

This directory holds the tool's continuous-learning data — **yours, private,
stored locally**. Nothing here is part of the repository, and nothing here
should ever be committed or shared (the `.gitignore` ignores the whole tree,
this README excepted). The tool never uploads it; note that lessons retrieved
during a session do enter the model context, like any file you ask Claude to
read.

| File | What it is |
|---|---|
| `corrections.jsonl` | Every correction you (or your appraiser) made, one JSON per line — the tool's memory. Source of truth. |
| `index/` | Optional derived vector index (only exists if you installed `requirements-ml.txt`). Rebuild any time: `python scripts/capture_correction.py --sync` |

## How the loop works

1. **Capture** — when a correction happens during a session, it is recorded via
   `scripts/capture_correction.py` (see `commands/capture.md`).
2. **Retrieve** — before drafting/editing, past lessons are queried via
   `scripts/correction_memory.py query --text "..."` and applied.
3. **Compound** — every project makes the next one better. Your accumulated
   corrections become the most valuable file on your machine. Back it up.

## Tiers

- **Tier 1 (default):** keyword retrieval straight from the JSONL. No extra
  installs. Highly effective below a few hundred lessons.
- **Tier 2 (optional):** semantic search. `pip install -r requirements-ml.txt`
  (installs chromadb + sentence-transformers; ~2 GB with PyTorch), then
  `python scripts/capture_correction.py --sync`. The tool auto-detects it.
