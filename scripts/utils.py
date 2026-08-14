"""
Shared utilities for the appraisal drafting tool.
- Word tracked-change XML helpers (w:del + w:ins)
- Structured Markdown data loading/saving
"""

import copy
import datetime
import os
import re
import shutil
import tempfile
from lxml import etree


# ── Word XML namespaces ──────────────────────────────────────────────────────

NAMESPACES = {
    'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
    'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
    'wp': 'http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing',
    'w14': 'http://schemas.microsoft.com/office/word/2010/wordml',
}

# Register namespaces so lxml preserves prefixes on serialization
for prefix, uri in NAMESPACES.items():
    etree.register_namespace(prefix, uri)

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


# ── Tracked-change ID counter ────────────────────────────────────────────────

_change_id_counter = 0


def next_change_id():
    """Return an incrementing change ID for tracked-change markup."""
    global _change_id_counter
    _change_id_counter += 1
    return str(_change_id_counter)


def reset_change_id(start=0):
    """Reset the change ID counter (call at start of each document build)."""
    global _change_id_counter
    _change_id_counter = start


def get_author():
    return "Appraisal Tool"


def get_date():
    return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Tracked-change XML builders ──────────────────────────────────────────────

def make_run_with_rpr(text, rpr_element=None):
    """
    Create a <w:r> element containing <w:t> with the given text.
    If rpr_element is provided, clone it into the run to preserve formatting.
    """
    r = etree.SubElement(etree.Element('dummy'), f'{W}r')
    r.getparent().remove(r)
    r = etree.Element(f'{W}r')
    if rpr_element is not None:
        r.append(copy.deepcopy(rpr_element))
    t = etree.SubElement(r, f'{W}t')
    t.text = text
    # Preserve leading/trailing spaces
    if text and (text[0] == ' ' or text[-1] == ' '):
        t.set('{http://www.w3.org/XML/1998/namespace}space', 'preserve')
    return r


def make_tracked_delete(run_element):
    """
    Wrap a <w:r> inside a <w:del> tracked-change element.
    Returns the <w:del> element.
    """
    del_elem = etree.Element(f'{W}del')
    del_elem.set(f'{W}id', next_change_id())
    del_elem.set(f'{W}author', get_author())
    del_elem.set(f'{W}date', get_date())

    # Convert <w:t> children to <w:delText>
    r_copy = copy.deepcopy(run_element)
    for t in r_copy.findall(f'.//{W}t'):
        t.tag = f'{W}delText'

    del_elem.append(r_copy)
    return del_elem


def make_tracked_insert(run_element):
    """
    Wrap a <w:r> inside a <w:ins> tracked-change element.
    Returns the <w:ins> element.
    """
    ins_elem = etree.Element(f'{W}ins')
    ins_elem.set(f'{W}id', next_change_id())
    ins_elem.set(f'{W}author', get_author())
    ins_elem.set(f'{W}date', get_date())
    ins_elem.append(copy.deepcopy(run_element))
    return ins_elem


_LAYOUT_TAGS = (f'{W}tab', f'{W}br', f'{W}cr')


def _paragraph_text_map(paragraph):
    """Flat, document-ordered map of every direct-child run's <w:t> nodes.

    Returns (full_text, entries) where entries is a list of
    (run, t_node, start_offset, end_offset). Offsets index into full_text,
    which matches get_paragraph_text() exactly (all <w:t> nodes of direct
    <w:r> children — runs may contain several, e.g. text→tab→text).
    """
    entries = []
    off = 0
    for child in paragraph:
        if child.tag != f'{W}r':
            continue
        for node in child:
            if node.tag == f'{W}t' and node.text:
                entries.append((child, node, off, off + len(node.text)))
                off += len(node.text)
    full = ''.join(e[1].text for e in entries)
    return full, entries


def _partial_run(source_run, rpr, pre_children, text):
    """Build a <w:r> from cloned rPr, cloned children, and optional text."""
    r = etree.Element(f'{W}r')
    if rpr is not None:
        r.append(copy.deepcopy(rpr))
    for c in pre_children:
        r.append(copy.deepcopy(c))
    if text:
        t = etree.SubElement(r, f'{W}t')
        t.text = text
        if text[0] == ' ' or text[-1] == ' ':
            t.set('{http://www.w3.org/XML/1998/namespace}space', 'preserve')
    return r


def _tracked_replace_span(paragraph, entries, match_start, match_end,
                          old_text, new_text):
    """Core tracked replacement over a resolved [match_start, match_end) span.

    Rebuilds only the matched text as <w:del>+<w:ins>, preserving every
    non-text child (tabs, breaks) OUTSIDE the span in document order.
    FAILS CLOSED (returns False, paragraph untouched) if the span itself
    contains layout or unknown elements — flattening them would silently
    destroy template alignment.
    """
    affected = [e for e in entries if e[3] > match_start and e[2] < match_end]
    if not affected:
        return False

    first_run, first_node, first_start, _ = affected[0]
    last_run, last_node, last_start, _ = affected[-1]

    children = list(paragraph)
    i0, i1 = children.index(first_run), children.index(last_run)
    span_runs = [c for c in children[i0:i1 + 1] if c.tag == f'{W}r']

    # FAIL CLOSED: scan every node between the first and last matched text
    # node (document order). Tabs/breaks or anything unexpected inside the
    # span means a text-only rebuild would destroy layout — refuse.
    flat = [c for run in span_runs for c in run]
    fi, li = flat.index(first_node), flat.index(last_node)
    interior = [c for c in flat[fi + 1:li]
                if c.tag not in (f'{W}t', f'{W}rPr')]
    if interior:
        print(f"WARNING: tracked replacement span for {old_text!r} crosses "
              f"{len(interior)} tab/br/other element(s); refusing to flatten "
              f"layout. Use tracked_replace_value() on the value side of the "
              f"tab instead.")
        return False

    rpr_first = first_run.find(f'{W}rPr')
    rpr_last = last_run.find(f'{W}rPr')

    before_text = first_node.text[:match_start - first_start]
    after_text = last_node.text[match_end - last_start:]

    # kept-left: first run's children before the first matched node + partial text
    pre_left = []
    for c in first_run:
        if c is first_node:
            break
        if c.tag != f'{W}rPr':
            pre_left.append(c)
    kept_left = _partial_run(first_run, rpr_first, pre_left, before_text)

    # kept-right: partial text + last run's children after the last matched node
    post_right = []
    seen = False
    for c in last_run:
        if c is last_node:
            seen = True
            continue
        if seen and c.tag != f'{W}rPr':
            post_right.append(c)
    kept_right = _partial_run(last_run, rpr_last, [], after_text)
    for c in post_right:
        kept_right.append(copy.deepcopy(c))

    anchor = children.index(first_run)
    for run in span_runs:
        paragraph.remove(run)

    pos = anchor
    if any(c.tag != f'{W}rPr' for c in kept_left):
        paragraph.insert(pos, kept_left)
        pos += 1
    paragraph.insert(pos, make_tracked_delete(make_run_with_rpr(old_text, rpr_first)))
    pos += 1
    paragraph.insert(pos, make_tracked_insert(make_run_with_rpr(new_text, rpr_first)))
    pos += 1
    if any(c.tag != f'{W}rPr' for c in kept_right):
        paragraph.insert(pos, kept_right)

    return True


def tracked_replace_in_run(run, old_text, new_text, parent):
    """
    Replace `old_text` with `new_text` inside a single <w:r> element using
    tracked changes (w:del old, w:ins new).

    Handles runs with multiple <w:t> nodes (e.g. text→tab→text) and keeps
    every tab/break in document order. Fails closed (returns False) if the
    match would cross a layout element.

    `parent` is the paragraph (<w:p>) holding the run.
    Modifies the parent in-place. Returns True if a replacement was made.
    """
    _, entries = _paragraph_text_map(parent)
    run_entries = [e for e in entries if e[0] is run]
    if not run_entries:
        return False

    # Prefer a match inside a single text node (never crosses a tab)
    for _, node, start, _ in run_entries:
        idx = node.text.find(old_text)
        if idx != -1:
            ms = start + idx
            return _tracked_replace_span(parent, entries, ms,
                                         ms + len(old_text), old_text, new_text)

    # Fall back to a match across this run's own nodes; the span core
    # fail-closes if it would cross a tab/break.
    run_text = ''.join(e[1].text for e in run_entries)
    idx = run_text.find(old_text)
    if idx == -1:
        return False
    ms = run_entries[0][2] + idx
    return _tracked_replace_span(parent, entries, ms, ms + len(old_text),
                                 old_text, new_text)


def get_paragraph_text(paragraph):
    """Extract plain text from direct child <w:r> elements of a <w:p>.

    Skips runs nested inside <w:hyperlink> or other wrapper elements so that
    hyperlink text is handled separately by _replace_in_hyperlinks().
    """
    texts = []
    for child in paragraph:
        if child.tag == f'{W}r':
            for t in child.findall(f'{W}t'):
                if t.text:
                    texts.append(t.text)
    return ''.join(texts)


def _rpr_signature(run):
    """Return a hashable signature for a run's formatting properties."""
    rpr = run.find(f'{W}rPr')
    if rpr is None:
        return b''
    return etree.tostring(rpr, method='c14n2')


def merge_runs(paragraph):
    """
    Merge adjacent <w:r> elements that have identical formatting (rPr).
    This consolidates text that Word fragmented across multiple runs,
    making string matching reliable.
    """
    children = list(paragraph)
    i = 0
    while i < len(children) - 1:
        curr = children[i]
        nxt = children[i + 1]

        # Only merge if both are <w:r> elements
        if curr.tag != f'{W}r' or nxt.tag != f'{W}r':
            i += 1
            continue

        # Skip runs that contain non-text children (e.g. images, breaks)
        curr_has_special = any(
            child.tag not in (f'{W}t', f'{W}rPr')
            for child in curr
        )
        nxt_has_special = any(
            child.tag not in (f'{W}t', f'{W}rPr')
            for child in nxt
        )
        if curr_has_special or nxt_has_special:
            i += 1
            continue

        # Check if formatting matches
        if _rpr_signature(curr) != _rpr_signature(nxt):
            i += 1
            continue

        # Merge: append next run's text to current run's text
        curr_t = curr.find(f'{W}t')
        nxt_t = nxt.find(f'{W}t')

        curr_text = curr_t.text if curr_t is not None and curr_t.text else ''
        nxt_text = nxt_t.text if nxt_t is not None and nxt_t.text else ''

        merged_text = curr_text + nxt_text

        if curr_t is None:
            curr_t = etree.SubElement(curr, f'{W}t')
        curr_t.text = merged_text

        # Preserve spaces
        if merged_text and (merged_text[0] == ' ' or merged_text[-1] == ' '):
            curr_t.set('{http://www.w3.org/XML/1998/namespace}space', 'preserve')

        # Remove the next run from the paragraph
        paragraph.remove(nxt)
        children = list(paragraph)
        # Don't increment i — check if the next element can also be merged
    return paragraph


def merge_all_runs(tree):
    """Merge fragmented runs in every paragraph of the document."""
    root = tree.getroot()
    for para in root.iter(f'{W}p'):
        merge_runs(para)
    return tree


def tracked_replace_across_runs(paragraph, old_text, new_text):
    """
    Replace `old_text` with `new_text` across potentially multiple runs in a
    paragraph, using tracked changes. Handles Word splitting text across
    multiple <w:r> elements AND runs containing multiple <w:t> nodes.

    Layout elements (tabs/breaks) outside the matched span are preserved in
    document order. If the match itself would cross a layout element, the
    function FAILS CLOSED (returns False, paragraph unchanged) — use
    tracked_replace_value() for 'Label:<tab>value' lines.

    Returns True if a replacement was made.
    """
    full_text, entries = _paragraph_text_map(paragraph)
    if old_text not in full_text:
        return False
    ms = full_text.index(old_text)
    return _tracked_replace_span(paragraph, entries, ms, ms + len(old_text),
                                 old_text, new_text)


def tracked_delete_paragraph(paragraph, body):
    """
    Mark an entire paragraph as deleted using tracked changes.
    Wraps all runs in <w:del>, removes non-run inline elements
    (bookmarkStart, bookmarkEnd, proofErr) that cannot live inside w:del,
    and adds <w:pPr><w:rPr><w:del/></w:rPr></w:pPr> to mark the paragraph
    mark as deleted.
    """
    # Elements that must be removed (cannot be inside w:del, and are not
    # meaningful once the paragraph is deleted)
    remove_tags = {
        f'{W}bookmarkStart', f'{W}bookmarkEnd',
        f'{W}proofErr',
        f'{W}permStart', f'{W}permEnd',
    }

    children = list(paragraph)
    for child in children:
        if child.tag == f'{W}pPr':
            continue  # Keep paragraph properties
        if child.tag in remove_tags:
            paragraph.remove(child)
        elif child.tag == f'{W}r':
            idx = list(paragraph).index(child)
            paragraph.remove(child)
            del_elem = make_tracked_delete(child)
            paragraph.insert(idx, del_elem)
        else:
            # Any other unexpected element — remove it to avoid corruption
            paragraph.remove(child)

    # Mark the paragraph itself as deleted (paragraph mark)
    ppr = paragraph.find(f'{W}pPr')
    if ppr is None:
        ppr = etree.SubElement(paragraph, f'{W}pPr')
        paragraph.insert(0, ppr)

    rpr = ppr.find(f'{W}rPr')
    if rpr is None:
        rpr = etree.SubElement(ppr, f'{W}rPr')

    del_mark = etree.SubElement(rpr, f'{W}del')
    del_mark.set(f'{W}id', next_change_id())
    del_mark.set(f'{W}author', get_author())
    del_mark.set(f'{W}date', get_date())


# ── Structured Markdown data helpers ─────────────────────────────────────────

def _parse_value(v):
    """Parse a string value into appropriate Python type."""
    if v.lower() == 'true':
        return True
    if v.lower() == 'false':
        return False
    if v == '':
        return ''
    return v


def load_md(filepath):
    """Load a structured Markdown data file and return its contents as a dict.

    Format rules:
        # Title          → ignored
        > comment        → ignored
        key: value       → key-value pair in current context
        ## section       → starts a dict section
        ### item         → starts a list-of-dicts item within current section
        key:             → bare key, starts a list (next lines are - items)
        - item           → list item (string)
    """
    with open(filepath, 'r', encoding='utf-8') as f:
        lines = f.readlines()

    result = {}
    context = result          # dict we're currently adding key-values to
    current_section = None    # name of current ## section (or None for top-level)
    current_list_key = None   # bare "key:" waiting for - items
    current_h3 = None         # dict being built under a ### heading
    h3_target = None          # the list that h3 dicts get appended to

    def _flush_h3():
        nonlocal current_h3, h3_target
        if current_h3 is not None and h3_target is not None:
            h3_target.append(current_h3)
            current_h3 = None

    def _flush_list_key():
        """If a bare key: was set but got no - items, convert [] to ''."""
        nonlocal current_list_key
        if current_list_key and isinstance(context.get(current_list_key), list):
            if len(context[current_list_key]) == 0:
                context[current_list_key] = ''
        current_list_key = None

    for raw_line in lines:
        stripped = raw_line.strip()

        # Skip empty lines and comments
        if not stripped:
            continue
        if stripped.startswith('> '):
            continue

        # h1 title — skip
        if stripped.startswith('# ') and not stripped.startswith('## '):
            continue

        # h2 section
        if stripped.startswith('## ') and not stripped.startswith('### '):
            _flush_h3()
            if current_list_key:
                _flush_list_key()
            section_name = stripped[3:].strip()
            current_section = section_name
            result[section_name] = {}
            context = result[section_name]
            current_list_key = None
            current_h3 = None
            h3_target = None
            continue

        # h3 list-of-dicts item
        if stripped.startswith('### '):
            _flush_h3()
            if current_list_key:
                _flush_list_key()
            # Convert section from dict to list if this is the first h3
            if current_section and isinstance(result.get(current_section), dict) and not result[current_section]:
                result[current_section] = []
                h3_target = result[current_section]
            elif current_section and isinstance(result.get(current_section), list):
                h3_target = result[current_section]
            current_h3 = {}
            context = current_h3
            current_list_key = None
            continue

        # List item
        if stripped.startswith('- '):
            item_text = stripped[2:].strip()
            if current_list_key:
                target = context
                if isinstance(target, dict) and current_list_key in target:
                    target[current_list_key].append(item_text)
            continue

        # Key-value pair (contains ": " with space after colon)
        colon_pos = stripped.find(': ')
        if colon_pos > 0:
            if current_list_key:
                _flush_list_key()
            k = stripped[:colon_pos].strip()
            v = stripped[colon_pos + 2:].strip()
            context[k] = _parse_value(v)
            continue

        # Bare key ending with colon (starts a list)
        if stripped.endswith(':') and not stripped.startswith('#'):
            if current_list_key:
                _flush_list_key()
            key_name = stripped[:-1].strip()
            current_list_key = key_name
            context[key_name] = []
            continue

    # Flush any remaining state
    _flush_h3()
    if current_list_key:
        _flush_list_key()

    return result


def _format_value(v):
    """Format a Python value for Markdown output."""
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if v is None:
        return ''
    return str(v)


def _write_dict_to_lines(lines, d):
    """Write a flat dict's contents as key-value lines and list blocks."""
    for k, v in d.items():
        if isinstance(v, list):
            lines.append('')
            lines.append(f'{k}:')
            for item in v:
                lines.append(f'- {item}')
        else:
            lines.append(f'{k}: {_format_value(v)}')


def save_md(data, filepath, title=None):
    """Save a dict to a structured Markdown data file.

    Handles: top-level scalars, dict sections (## heading),
    list-of-dicts sections (## heading + ### items),
    and list-of-strings within dicts (key: + - items).
    """
    lines = []
    if title:
        lines.append(f'# {title}')
        lines.append('')

    # Top-level scalars first
    for k, v in data.items():
        if not isinstance(v, (dict, list)):
            lines.append(f'{k}: {_format_value(v)}')

    # Then sections (dict and list values)
    for k, v in data.items():
        if isinstance(v, dict):
            lines.append('')
            lines.append(f'## {k}')
            lines.append('')
            _write_dict_to_lines(lines, v)
        elif isinstance(v, list):
            lines.append('')
            lines.append(f'## {k}')
            lines.append('')
            if v and isinstance(v[0], dict):
                for i, item in enumerate(v, 1):
                    lines.append(f'### {i}')
                    lines.append('')
                    _write_dict_to_lines(lines, item)
                    lines.append('')
            else:
                for item in v:
                    lines.append(f'- {item}')

    with open(filepath, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')


# ── File discovery ───────────────────────────────────────────────────────────

def find_files(folder, extensions=None):
    """
    Recursively find files in a folder.
    If extensions is provided (e.g. ['.pdf', '.docx']), filter by those.
    Returns a list of absolute paths.
    """
    if extensions:
        extensions = [e.lower() for e in extensions]
    results = []
    for root, dirs, files in os.walk(folder):
        for f in files:
            if f.startswith('~$'):
                continue  # Skip Office temp files
            if extensions is None or os.path.splitext(f)[1].lower() in extensions:
                results.append(os.path.join(root, f))
    return sorted(results)


# ── docx text extraction (without python-docx to avoid dependency issues) ──

def extract_docx_text(filepath):
    """Extract plain text from a .docx file using ZIP + XML parsing."""
    import zipfile
    with zipfile.ZipFile(filepath) as z:
        with z.open('word/document.xml') as f:
            tree = etree.parse(f)
    root = tree.getroot()
    texts = []
    for t in root.iter(f'{W}t'):
        if t.text:
            texts.append(t.text)
    return ' '.join(texts)


# ── xlsx text extraction ────────────────────────────────────────────────────

def extract_xlsx_text(filepath):
    """Extract all cell values from an xlsx file as a flat string."""
    from openpyxl import load_workbook
    wb = load_workbook(filepath, read_only=True, data_only=True)
    texts = []
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            for cell in row:
                if cell is not None:
                    texts.append(str(cell))
    wb.close()
    return ' '.join(texts)


# ── PDF splitting for large files ────────────────────────────────────────────

def split_pdf(pdf_path, pages_per_chunk=5):
    """
    Split a PDF into smaller chunk files for reading large documents.

    Args:
        pdf_path: Absolute path to the PDF file.
        pages_per_chunk: Number of pages per chunk file (default 5).

    Returns:
        A tuple of (chunk_paths, chunk_dir) where chunk_paths is a list of
        absolute paths to the chunk PDFs and chunk_dir is the temporary
        directory containing them (pass to cleanup_pdf_chunks when done).
    """
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(pdf_path)
    total_pages = len(reader.pages)

    if total_pages == 0:
        return [], None

    # Create chunk directory next to the original file
    parent_dir = os.path.dirname(pdf_path)
    base_name = os.path.splitext(os.path.basename(pdf_path))[0]
    chunk_dir = os.path.join(parent_dir, f'_pdf_chunks_{base_name}')
    os.makedirs(chunk_dir, exist_ok=True)

    chunk_paths = []
    for start in range(0, total_pages, pages_per_chunk):
        end = min(start + pages_per_chunk, total_pages)
        writer = PdfWriter()
        for page_num in range(start, end):
            writer.add_page(reader.pages[page_num])

        chunk_filename = f'{base_name}_p{start + 1}-{end}.pdf'
        chunk_path = os.path.join(chunk_dir, chunk_filename)
        with open(chunk_path, 'wb') as f:
            writer.write(f)
        chunk_paths.append(chunk_path)

    return chunk_paths, chunk_dir


def cleanup_pdf_chunks(chunk_dir):
    """Remove a temporary chunk directory created by split_pdf()."""
    if chunk_dir and os.path.isdir(chunk_dir):
        shutil.rmtree(chunk_dir)


# ── Word table helpers ────────────────────────────────────────────────────────

def find_table_by_text(root, search_text):
    """Find a <w:tbl> element containing search_text. Returns the element or None."""
    for tbl in root.iter(f'{W}tbl'):
        for t in tbl.iter(f'{W}t'):
            if t.text and search_text in t.text:
                return tbl
    return None


def get_table_rows(table):
    """Return list of <w:tr> elements in a table."""
    return table.findall(f'{W}tr')


def get_row_cells(row):
    """Return list of <w:tc> elements in a table row."""
    return row.findall(f'{W}tc')


def get_cell_text(cell):
    """Extract all text from a <w:tc> element."""
    texts = []
    for t in cell.iter(f'{W}t'):
        if t.text:
            texts.append(t.text)
    return ''.join(texts)


def get_row_text(row):
    """Extract all text from a table row, returned as list of cell strings."""
    return [get_cell_text(tc) for tc in get_row_cells(row)]


def set_cell_text(cell, text):
    """Replace all text in a <w:tc> element with new text. Preserves first paragraph's formatting."""
    paras = cell.findall(f'{W}p')
    if not paras:
        p = etree.SubElement(cell, f'{W}p')
        r = etree.SubElement(p, f'{W}r')
        t = etree.SubElement(r, f'{W}t')
        t.text = text
        if text and (text[0] == ' ' or text[-1] == ' '):
            t.set('{http://www.w3.org/XML/1998/namespace}space', 'preserve')
        return

    # Use first paragraph, preserve its pPr and first run's rPr
    first_para = paras[0]
    ppr = first_para.find(f'{W}pPr')

    # Grab rPr from first run if available
    first_run = first_para.find(f'{W}r')
    rpr = first_run.find(f'{W}rPr') if first_run is not None else None

    # Clear all children except pPr
    for child in list(first_para):
        if child.tag != f'{W}pPr':
            first_para.remove(child)

    # Add new run with text
    r = etree.SubElement(first_para, f'{W}r')
    if rpr is not None:
        r.append(copy.deepcopy(rpr))
    t = etree.SubElement(r, f'{W}t')
    t.text = text
    if text and (text[0] == ' ' or text[-1] == ' '):
        t.set('{http://www.w3.org/XML/1998/namespace}space', 'preserve')

    # Remove extra paragraphs
    for p in paras[1:]:
        cell.remove(p)


def find_row_by_text(table, search_text):
    """Find first row containing search_text. Returns (index, row_element) or (None, None)."""
    for idx, row in enumerate(get_table_rows(table)):
        row_str = ''.join(get_row_text(row))
        if search_text in row_str:
            return idx, row
    return None, None


def remove_table_rows(table, start_idx, end_idx=None):
    """Remove rows from start_idx to end_idx (exclusive). If end_idx is None, removes to end."""
    rows = get_table_rows(table)
    if end_idx is None:
        end_idx = len(rows)
    for row in rows[start_idx:end_idx]:
        table.remove(row)
    return end_idx - start_idx


def add_table_row(table, cell_values, after_idx=None, clone_format_from=None):
    """
    Add a new row with the given cell text values.
    If clone_format_from is a <w:tr> element, clone its structure for formatting.
    Inserts after after_idx, or appends if None.
    """
    if clone_format_from is not None:
        new_tr = copy.deepcopy(clone_format_from)
        cells = get_row_cells(new_tr)
        for i, val in enumerate(cell_values):
            if i < len(cells):
                set_cell_text(cells[i], str(val))
    else:
        new_tr = etree.Element(f'{W}tr')
        for val in cell_values:
            tc = etree.SubElement(new_tr, f'{W}tc')
            p = etree.SubElement(tc, f'{W}p')
            r = etree.SubElement(p, f'{W}r')
            t = etree.SubElement(r, f'{W}t')
            t.text = str(val)
            if val and (str(val)[0] == ' ' or str(val)[-1] == ' '):
                t.set('{http://www.w3.org/XML/1998/namespace}space', 'preserve')

    if after_idx is not None:
        rows = get_table_rows(table)
        if after_idx < len(rows):
            ref_row = rows[after_idx]
            ref_row.addnext(new_tr)
        else:
            table.append(new_tr)
    else:
        table.append(new_tr)
    return new_tr


def remove_rows_by_text(table, search_text):
    """Remove all rows containing search_text. Returns count removed."""
    removed = 0
    for row in list(get_table_rows(table)):
        row_str = ''.join(get_row_text(row))
        if search_text in row_str:
            table.remove(row)
            removed += 1
    return removed


# ── Paragraph section helpers ────────────────────────────────────────────────

def find_paragraphs_between(body, start_text, end_text, inclusive_start=True, inclusive_end=False):
    """
    Find all <w:p> elements between paragraphs containing start_text and end_text.

    Args:
        body: The <w:body> element to search
        start_text: Text to match in the starting paragraph
        end_text: Text to match in the ending paragraph
        inclusive_start: Include the start paragraph in results (default True)
        inclusive_end: Include the end paragraph in results (default False)

    Returns:
        List of <w:p> elements in the range, or empty list if not found.
    """
    paragraphs = list(body.iter(f'{W}p'))
    start_idx = None
    end_idx = None

    for i, para in enumerate(paragraphs):
        text = get_paragraph_text(para)
        if start_idx is None and start_text in text:
            start_idx = i
        elif start_idx is not None and end_text in text:
            end_idx = i
            break

    if start_idx is None:
        return []

    if end_idx is None:
        end_idx = len(paragraphs)

    actual_start = start_idx if inclusive_start else start_idx + 1
    actual_end = end_idx + 1 if inclusive_end else end_idx

    return paragraphs[actual_start:actual_end]


def remove_paragraphs(body, paragraphs):
    """
    Remove a list of <w:p> elements from the body.
    Handles paragraphs inside table cells by replacing with empty <w:p>.

    Args:
        body: The <w:body> element
        paragraphs: List of <w:p> elements to remove

    Returns:
        Count of paragraphs removed.
    """
    TC_TAG = f'{W}tc'
    removed = 0
    for para in paragraphs:
        parent = para.getparent()
        if parent is None:
            continue
        if parent.tag == TC_TAG:
            # Inside a table cell — replace with empty paragraph
            idx = list(parent).index(para)
            parent.remove(para)
            empty_p = etree.Element(f'{W}p')
            parent.insert(idx, empty_p)
        else:
            parent.remove(para)
        removed += 1
    return removed


def make_paragraph(text, bold=False, font_size=None, clone_format_from=None):
    """
    Create a new <w:p> element with the given text.

    Args:
        text: The text content
        bold: Whether to make the text bold
        font_size: Font size in half-points (e.g., 24 = 12pt)
        clone_format_from: A <w:p> element to clone pPr and rPr from

    Returns:
        A new <w:p> element.
    """
    p = etree.Element(f'{W}p')

    if clone_format_from is not None:
        # Clone paragraph properties
        src_ppr = clone_format_from.find(f'{W}pPr')
        if src_ppr is not None:
            p.append(copy.deepcopy(src_ppr))
        # Get run properties from source
        src_run = clone_format_from.find(f'{W}r')
        src_rpr = src_run.find(f'{W}rPr') if src_run is not None else None
    else:
        src_rpr = None

    r = etree.SubElement(p, f'{W}r')

    if src_rpr is not None:
        r.append(copy.deepcopy(src_rpr))
    elif bold or font_size:
        rpr = etree.SubElement(r, f'{W}rPr')
        if bold:
            etree.SubElement(rpr, f'{W}b')
        if font_size:
            sz = etree.SubElement(rpr, f'{W}sz')
            sz.set(f'{W}val', str(font_size))

    t = etree.SubElement(r, f'{W}t')
    t.text = text
    if text and (text[0] == ' ' or text[-1] == ' '):
        t.set('{http://www.w3.org/XML/1998/namespace}space', 'preserve')

    return p


def insert_paragraphs_after(body, anchor_para, new_paragraphs):
    """
    Insert a list of <w:p> elements after a given anchor paragraph.

    Args:
        body: The <w:body> element
        anchor_para: The <w:p> element to insert after
        new_paragraphs: List of <w:p> elements to insert

    Returns:
        Count of paragraphs inserted.
    """
    for i, para in enumerate(new_paragraphs):
        anchor_para.addnext(para)
        anchor_para = para
    return len(new_paragraphs)


# ── Label-safe replacement ───────────────────────────────────────────────────

def tracked_replace_value(paragraph, label, new_value):
    """
    Replace ONLY the value portion of a 'Label:<tab>value' paragraph, as a
    tracked change. Never touches the label or the tab, so template
    label/value alignment is preserved.

    This is the CORRECT function for template field lines (e.g.
    'Zoning:<tab>PUD'). Replacing across the tab with
    tracked_replace_across_runs() destroys the tab element and flattens
    the layout.

    Returns True if a replacement was made.
    """
    full = get_paragraph_text(paragraph)
    if label not in full:
        return False
    value = full.split(label, 1)[1].strip()
    if not value:
        return False
    return tracked_replace_across_runs(paragraph, value, new_value)


# ── Word .docx sanitize and save ────────────────────────────────────────────

# Tags that count as "text content" inside a <w:r> run.
_TEXT_TAGS = {f'{W}{t}' for t in (
    't', 'delText', 'tab', 'br', 'cr', 'noBreakHyphen', 'softHyphen', 'sym',
)}


def sanitize_docx_xml(tree):
    """Clean up Word XML tree to prevent 'unreadable content' errors.

    Fixes applied (in order):
      1. Remove empty <w:t/> self-closing elements (no text content).
      2. Remove <w:del>/<w:ins> whose runs have only rPr, no text content.
      3. Remove <w:del>/<w:ins> that have no children at all.

    Call this AFTER all tracked changes are written and BEFORE serializing.
    Returns a dict with counts of fixes applied.
    """
    root = tree if isinstance(tree, etree._Element) else tree.getroot()
    fixes = {'empty_t': 0, 'empty_tc_runs': 0, 'empty_wrappers': 0}

    for t in list(root.iter(f'{W}t')):
        if t.text is None and len(t) == 0:
            t.getparent().remove(t)
            fixes['empty_t'] += 1

    # NOTE: <w:del/> / <w:ins/> inside <w:rPr> are paragraph-mark tracking
    # markers (e.g. tracked_delete_paragraph's pPr/rPr/del) — empty BY DESIGN.
    # Removing them makes accepting revisions leave an orphan empty paragraph
    # instead of deleting it.
    for tag in ('del', 'ins'):
        for elem in list(root.iter(f'{W}{tag}')):
            parent = elem.getparent()
            if parent is not None and parent.tag == f'{W}rPr':
                continue
            has_text = False
            for r in elem.findall(f'{W}r'):
                if any(c.tag in _TEXT_TAGS for c in r):
                    has_text = True
                    break
            if not has_text:
                parent.remove(elem)
                fixes['empty_tc_runs'] += 1

    for tag in ('del', 'ins'):
        for elem in list(root.iter(f'{W}{tag}')):
            parent = elem.getparent()
            if parent is not None and parent.tag == f'{W}rPr':
                continue
            if len(elem) == 0:
                parent.remove(elem)
                fixes['empty_wrappers'] += 1

    return fixes


def save_docx(tree, template_path, output_path):
    """Serialize a modified document.xml back into a .docx ZIP.

    This is the ONLY correct way to save a .docx after modifying XML.
    It applies sanitization, fixes the XML declaration, preserves \r\n
    line endings, and copies all non-document.xml parts as raw bytes from
    the template (never re-serializing settings.xml, etc.).
    """
    import zipfile

    fixes = sanitize_docx_xml(tree)
    total_fixes = sum(fixes.values())
    if total_fixes:
        parts = []
        if fixes['empty_t']:
            parts.append(f"{fixes['empty_t']} empty <w:t/>")
        if fixes['empty_tc_runs']:
            parts.append(f"{fixes['empty_tc_runs']} empty tracked changes")
        if fixes['empty_wrappers']:
            parts.append(f"{fixes['empty_wrappers']} empty wrappers")
        print(f"Sanitized: removed {', '.join(parts)}")

    root = tree if isinstance(tree, etree._Element) else tree.getroot()
    if isinstance(tree, etree._ElementTree):
        xml_bytes = etree.tostring(tree, xml_declaration=True,
                                   encoding='UTF-8', standalone=True)
    else:
        xml_bytes = etree.tostring(root, xml_declaration=True,
                                   encoding='UTF-8', standalone=True)

    xml_bytes = xml_bytes.replace(
        b"<?xml version='1.0' encoding='UTF-8' standalone='yes'?>",
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>')
    xml_bytes = xml_bytes.replace(
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n',
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n',
        1)

    temp_dir = tempfile.mkdtemp()
    temp_docx = os.path.join(temp_dir, 'output.docx')
    try:
        with zipfile.ZipFile(template_path, 'r') as zin:
            with zipfile.ZipFile(temp_docx, 'w', zipfile.ZIP_DEFLATED) as zout:
                for item in zin.infolist():
                    if item.filename == 'word/document.xml':
                        zout.writestr(item, xml_bytes)
                    else:
                        zout.writestr(item, zin.read(item.filename))
        shutil.move(temp_docx, output_path)
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    print(f"Saved: {output_path}")


# ── Delivery-integrity guards ────────────────────────────────────────────────

def verify_tracking(docx_path, min_changes=1):
    """Verify that a saved 'tracked changes' deliverable ACTUALLY contains
    tracked changes on disk. Call after EVERY save of a tracked draft.

    Why: multi-pass editing, sanitizer interaction, or an AutoSave overwrite
    (OneDrive/SharePoint!) can silently strip w:ins/w:del from the file while
    every in-memory check passes. A 'tracked' deliverable with zero tracked
    changes is a build failure — the reviewer cannot see what changed.

    Returns (ins_count, del_count). Raises AssertionError below min_changes.
    """
    import zipfile
    root = etree.fromstring(
        zipfile.ZipFile(docx_path).read('word/document.xml'))
    ins_n = sum(1 for _ in root.iter(f'{W}ins'))
    del_n = sum(1 for _ in root.iter(f'{W}del'))
    if ins_n + del_n < min_changes:
        raise AssertionError(
            f"TRACKING INTEGRITY FAILURE: {docx_path} contains only "
            f"{ins_n} insertions / {del_n} deletions (expected >= "
            f"{min_changes}). The tracked changes were lost — do NOT "
            f"deliver this file.")
    return ins_n, del_n


def is_file_locked(path):
    """True if the file is open in another program (e.g. Word/Excel).

    Check BEFORE writing to any deliverable. If the user has the file open:
      1. your write may fail, or worse,
      2. on OneDrive/SharePoint, the user's AutoSave can silently overwrite
         your saved version moments later, destroying your changes.
    Never write to a locked file — stage the output elsewhere and ask the
    user to close the document first.
    """
    if not os.path.exists(path):
        return False
    try:
        f = open(path, 'r+b')
    except (IOError, OSError, PermissionError):
        return True
    with f:
        # Windows: Word/Excel hold a sharing lock — probe a byte-range lock.
        # POSIX: open() always succeeds; probe an advisory flock instead
        # (detects other processes that flock the file — best effort, since
        # POSIX apps are not required to take advisory locks).
        try:
            import msvcrt
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                return True
        except ImportError:
            try:
                import fcntl
                try:
                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                except OSError:
                    return True
            except ImportError:
                pass
    return False
