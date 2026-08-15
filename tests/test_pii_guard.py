# -*- coding: utf-8 -*-
"""The PII folder is hidden from the assistant. That's the whole rule.

Run:  python tests/test_pii_guard.py
(or:  pytest tests/test_pii_guard.py)
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HERE, "..", "hooks", "pii_guard.py")


def _hook(tool, **tool_input):
    payload = json.dumps({"tool_name": tool, "tool_input": tool_input})
    return subprocess.run(
        [sys.executable, HOOK], input=payload, capture_output=True, text=True
    ).returncode


def _project(root, with_pii=True):
    """A project laid out the way the tool expects."""
    os.makedirs(os.path.join(root, "Subject"), exist_ok=True)
    with open(os.path.join(root, "Subject", "assessor card.pdf"), "w") as f:
        f.write("public record")
    if with_pii:
        pii = os.path.join(root, "5. PII")
        os.makedirs(pii, exist_ok=True)
        with open(os.path.join(pii, "order form.pdf"), "w") as f:
            f.write("LENDER-CONFIDENTIAL")
    return root


def test_refuses_calls_that_name_a_pii_folder():
    tmp = tempfile.mkdtemp()
    try:
        proj = _project(tmp)
        assert _hook("Read", file_path=f"{proj}/5. PII/order form.pdf") == 2
        assert _hook("Bash", command="cat PII/lender.md") == 2
        assert _hook("Glob", pattern="PII/**/*.pdf") == 2
        assert _hook("Bash", command="cat 'order form.pdf'",
                     cwd=f"{proj}/5. PII") == 2
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_refuses_tree_searches_that_would_read_pii():
    """A recursive search never names the folder — but reads its files."""
    tmp = tempfile.mkdtemp()
    try:
        proj = _project(tmp)
        assert _hook("Grep", path=proj, pattern="LENDER") == 2
        assert _hook("Glob", path=proj, pattern="**/*.pdf") == 2
        assert _hook("Bash", command=f'grep -r LENDER "{proj}"') == 2
        assert _hook("Bash", command=f'find "{proj}" -name "*.pdf"') == 2
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_allows_ordinary_appraisal_work():
    tmp = tempfile.mkdtemp()
    try:
        proj = _project(tmp)
        clean = _project(os.path.join(tmp, "clean"), with_pii=False)

        # public-record documents
        assert _hook("Read", file_path=f"{proj}/Subject/assessor card.pdf") == 0
        # searching a subfolder that holds no PII
        assert _hook("Grep", path=f"{proj}/Subject", pattern="record") == 0
        assert _hook("Bash", command=f'grep -r record "{proj}/Subject"') == 0
        # a whole project with no PII folder at all
        assert _hook("Grep", path=clean, pattern="record") == 0
        assert _hook("Bash", command=f'grep -r record "{clean}"') == 0
        # documents may discuss PII; a Grep pattern is a search term
        assert _hook("Write", file_path=f"{clean}/notes.md",
                     content="never read PII") == 0
        assert _hook("Grep", pattern="PII", path=f"{clean}/Subject") == 0
        assert _hook("Bash", command="echo discussing PII policy") == 0
        # pii.pdf is a file, PIIX is a different word
        os.makedirs(os.path.join(clean, "PIIX"), exist_ok=True)
        open(os.path.join(clean, "PIIX", "x.pdf"), "w").close()
        open(os.path.join(clean, "Subject", "pii.pdf"), "w").close()
        assert _hook("Read", file_path=f"{clean}/PIIX/x.pdf") == 0
        assert _hook("Read", file_path=f"{clean}/Subject/pii.pdf") == 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_variants_of_the_folder_name():
    tmp = tempfile.mkdtemp()
    try:
        for name in ("PII", "pii", "5. PII", "_PII", "1. pii"):
            folder = os.path.join(tmp, name)
            os.makedirs(folder, exist_ok=True)
            open(os.path.join(folder, "secret.pdf"), "w").close()
            assert _hook("Read", file_path=os.path.join(folder, "secret.pdf")) == 2, name
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as e:  # noqa: BLE001
                print(f"FAIL {name}: {e}")
                failures += 1
    print("---")
    sys.exit(1 if failures else 0)
