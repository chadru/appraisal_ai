# -*- coding: utf-8 -*-
"""Smoke tests for scripts/utils.py — tracked-change integrity and layout safety.

Run:  python tests/test_utils.py
(or: pytest tests/ — each test_* function is pytest-compatible)
"""
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'scripts'))

from lxml import etree  # noqa: E402
import utils  # noqa: E402
from utils import (W, tracked_replace_in_run, tracked_replace_across_runs,  # noqa: E402
                   tracked_replace_value, verify_tracking, is_file_locked,
                   get_paragraph_text, reset_change_id, save_docx)

TEMPLATE = os.path.join(HERE, '..', 'templates', 'demo-land', 'narrative.docx')


def make_label_tab_value(label, value):
    p = etree.Element(f'{W}p')
    r1 = etree.SubElement(p, f'{W}r')
    t1 = etree.SubElement(r1, f'{W}t')
    t1.text = label
    r2 = etree.SubElement(p, f'{W}r')
    etree.SubElement(r2, f'{W}tab')
    t2 = etree.SubElement(r2, f'{W}t')
    t2.text = value
    return p


def count_tabs(p):
    return sum(1 for _ in p.iter(f'{W}tab'))


def test_single_run_replace_preserves_tab():
    reset_change_id(0)
    p = make_label_tab_value('Zoning:', 'PUD')
    run = p.findall(f'{W}r')[1]
    assert tracked_replace_in_run(run, 'PUD', 'MU', p)
    assert count_tabs(p) == 1, 'tab element was destroyed'
    assert sum(1 for _ in p.iter(f'{W}ins')) == 1
    assert sum(1 for _ in p.iter(f'{W}del')) == 1


def test_across_runs_value_replace_preserves_leading_tab():
    reset_change_id(0)
    p = make_label_tab_value('Traffic:', '9,475 vpd')
    assert tracked_replace_across_runs(p, '9,475 vpd', '13,048 vpd')
    assert count_tabs(p) == 1, 'leading tab was destroyed'


def test_tracked_replace_value_never_touches_label():
    reset_change_id(0)
    p = make_label_tab_value('Frontage:', 'Main Street')
    assert tracked_replace_value(p, 'Frontage:', 'E-470 right-of-way')
    assert count_tabs(p) == 1
    ins_text = ''.join(t.text or '' for i in p.iter(f'{W}ins')
                       for t in i.iter(f'{W}t'))
    assert ins_text == 'E-470 right-of-way'
    # the label run must be untouched
    assert get_paragraph_text(p).startswith('Frontage:')


def test_save_and_verify_tracking_roundtrip(tmp_out='/tmp/_test_tracked.docx'):
    reset_change_id(0)
    with zipfile.ZipFile(TEMPLATE) as z:
        tree = etree.ElementTree(etree.fromstring(z.read('word/document.xml')))
    root = tree.getroot()
    done = False
    for par in root.iter(f'{W}p'):
        t = get_paragraph_text(par)
        if len(t.strip()) > 20:
            if tracked_replace_across_runs(par, t.strip()[:10], 'TESTVALUE '):
                done = True
                break
    assert done, 'could not make a test replacement in the demo template'
    save_docx(tree, TEMPLATE, tmp_out)
    ins_n, del_n = verify_tracking(tmp_out, min_changes=1)
    assert ins_n >= 1 and del_n >= 1
    os.remove(tmp_out)


def test_verify_tracking_raises_on_untracked_file():
    try:
        verify_tracking(TEMPLATE, min_changes=1)
    except AssertionError:
        return
    raise AssertionError('verify_tracking should raise on an untracked file')


def test_is_file_locked_false_on_closed_file():
    assert is_file_locked(TEMPLATE) is False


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
