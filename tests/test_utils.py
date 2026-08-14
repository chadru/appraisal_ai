# -*- coding: utf-8 -*-
"""Smoke tests for scripts/utils.py — tracked-change integrity and layout safety.

Run:  python tests/test_utils.py
(or: pytest tests/ — each test_* function is pytest-compatible)
"""
import os
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'scripts'))

from lxml import etree  # noqa: E402
import utils  # noqa: E402
from utils import (W, tracked_replace_in_run, tracked_replace_across_runs,  # noqa: E402
                   tracked_replace_value, verify_tracking, is_file_locked,
                   get_paragraph_text, reset_change_id, save_docx,
                   sanitize_docx_xml, tracked_delete_paragraph)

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


def make_single_run_label_tab_value(label, value):
    """ONE run containing text→tab→text (how Word often stores field lines)."""
    p = etree.Element(f'{W}p')
    r = etree.SubElement(p, f'{W}r')
    t1 = etree.SubElement(r, f'{W}t')
    t1.text = label
    etree.SubElement(r, f'{W}tab')
    t2 = etree.SubElement(r, f'{W}t')
    t2.text = value
    return p


def count_tabs(p):
    return sum(1 for _ in p.iter(f'{W}tab'))


def accepted_text(p):
    """Simulate 'Accept All Changes': drop w:del content, keep w:ins content,
    render tabs as \\t — in document order."""
    out = []

    def walk(el):
        for c in el:
            if c.tag == f'{W}del':
                continue
            if c.tag == f'{W}t' and c.text:
                out.append(c.text)
            elif c.tag == f'{W}tab':
                out.append('\t')
            else:
                walk(c)

    walk(p)
    return ''.join(out)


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


def test_multi_text_node_run_replace_value():
    """Regression: a run holding text→tab→text (multiple <w:t> in ONE run)
    must still be replaceable, with label and tab untouched."""
    reset_change_id(0)
    p = make_single_run_label_tab_value('Location:', 'Denver CBD')
    assert tracked_replace_value(p, 'Location:', 'Aurora'), \
        'replacement failed on multi-w:t run'
    assert count_tabs(p) == 1, 'tab destroyed'
    assert accepted_text(p) == 'Location:\tAurora', \
        f'wrong accepted result: {accepted_text(p)!r}'


def test_accepted_order_preserved_with_trailing_content():
    """Regression: replacing text that precedes a tab+tail inside one run must
    keep document order NEW<TAB>TAIL, not <TAB>TAILNEW."""
    reset_change_id(0)
    p = make_single_run_label_tab_value('OLD', 'TAIL')
    run = p.find(f'{W}r')
    assert tracked_replace_in_run(run, 'OLD', 'NEW', p)
    assert accepted_text(p) == 'NEW\tTAIL', \
        f'ordering broken: {accepted_text(p)!r}'


def test_fail_closed_when_span_crosses_tab():
    """A match spanning a tab must be refused, leaving the paragraph intact."""
    reset_change_id(0)
    p = make_single_run_label_tab_value('OLD', 'TAIL')
    before = etree.tostring(p)
    assert tracked_replace_across_runs(p, 'OLDTAIL', 'NEW') is False
    assert etree.tostring(p) == before, 'paragraph mutated on refused replace'


def test_sanitize_preserves_paragraph_mark_deletion():
    """Regression: sanitize_docx_xml must not strip the empty <w:del/> marker
    inside pPr/rPr that marks a paragraph mark as deleted."""
    reset_change_id(0)
    body = etree.Element(f'{W}body')
    p = make_label_tab_value('Remove me:', 'entirely')
    body.append(p)
    tracked_delete_paragraph(p, body)
    marker = [d for d in p.iter(f'{W}del')
              if d.getparent().tag == f'{W}rPr']
    assert marker, 'tracked_delete_paragraph produced no paragraph-mark marker'
    sanitize_docx_xml(body)
    marker_after = [d for d in p.iter(f'{W}del')
                    if d.getparent().tag == f'{W}rPr']
    assert marker_after, 'sanitizer stripped the paragraph-mark deletion'
    run_dels = [d for d in p.iter(f'{W}del')
                if d.getparent().tag != f'{W}rPr']
    assert run_dels, 'run deletions were lost'


def test_demo_template_label_tab_value_rows_replaceable():
    """Regression against the SHIPPED template: rows stored as one run with
    text→tab→text must be replaceable via tracked_replace_value."""
    with zipfile.ZipFile(TEMPLATE) as z:
        root = etree.fromstring(z.read('word/document.xml'))
    tried = passed = 0
    for par in root.iter(f'{W}p'):
        runs = par.findall(f'{W}r')
        if len(runs) != 1:
            continue
        ts = [c for c in runs[0] if c.tag == f'{W}t']
        tabs = [c for c in runs[0] if c.tag == f'{W}tab']
        if len(ts) < 2 or len(tabs) != 1 or count_tabs(par) != 1:
            continue
        label = (ts[0].text or '')
        if not label.strip().endswith(':'):
            continue
        value = ''.join(t.text or '' for t in ts[1:]).strip()
        if not value:
            continue
        tried += 1
        reset_change_id(0)
        if tracked_replace_value(par, label, 'REGRESSION VALUE'):
            passed += 1
            assert count_tabs(par) == 1, f'tab destroyed on {label!r}'
            acc = accepted_text(par)
            assert acc.startswith(label), f'label damaged on {label!r}'
            assert acc.endswith('REGRESSION VALUE'), f'value wrong on {label!r}'
        if tried >= 10:
            break
    assert tried > 0, 'demo template has no single-run label<TAB>value rows'
    assert passed == tried, f'only {passed}/{tried} template rows replaceable'


def test_is_file_locked_true_when_flocked():
    """POSIX: a file exclusively flocked by another descriptor reports locked."""
    if sys.platform == 'win32':
        return  # covered by msvcrt path in real use
    import fcntl
    fd, path = tempfile.mkstemp()
    try:
        os.write(fd, b'x')
        fcntl.flock(fd, fcntl.LOCK_EX)
        assert is_file_locked(path) is True, \
            'flocked file not reported as locked'
        fcntl.flock(fd, fcntl.LOCK_UN)
        assert is_file_locked(path) is False
    finally:
        os.close(fd)
        os.remove(path)


def test_save_and_verify_tracking_roundtrip(tmp_out=None):
    if tmp_out is None:
        tmp_out = os.path.join(tempfile.gettempdir(), '_test_tracked.docx')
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
