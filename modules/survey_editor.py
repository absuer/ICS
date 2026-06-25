"""Survey editor — convert DOCX/XLSX to interactive HTML and write edits back.

This module connects the existing document pipeline (DocumentConverter,
LLMFieldDetector, SurveyFiller, vector_store) with an OnlyOffice frontend
rendered via st.components.html.
"""
import html
import logging
import os
import re
import tempfile
from typing import Optional

from docx import Document as DocxDocument
from docx.shared import Pt, RGBColor
from openpyxl import load_workbook

from config import FILLED_DIR

logger = logging.getLogger("intelligent-cs.survey_editor")

# ── helpers ─────────────────────────────────────────────────────────────────

def _hex_to_rgb(hex_str: str):
    """Convert '#FF0000' or 'FF0000' to (255, 0, 0)."""
    h = hex_str.lstrip("#")
    try:
        return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))
    except (ValueError, IndexError):
        return (0, 0, 0)


def _rgb_to_hex(r, g, b):
    """Convert (255, 0, 0) to '#FF0000'."""
    return f"#{r:02X}{g:02X}{b:02X}"


def _escape_data_pos(text: str) -> str:
    """Escape text for safe use inside HTML data attributes."""
    return html.escape(text, quote=True)


# ── SurveyEditor ────────────────────────────────────────────────────────────

class SurveyEditor:
    """Convert survey documents to interactive OnlyOffice editor and write edits back."""

    def __init__(self, vector_store):
        self.vector_store = vector_store

    # ── public API ──────────────────────────────────────────────────────────

    def load_and_analyze(self, file_path: str, file_type: str, supplier: str = None) -> dict:
        """Load a survey file, detect fields, and produce editor HTML.

        Returns:
            dict with keys:
                html          - Full editor HTML for st.components.html
                fields        - List of field dicts from LLMFieldDetector
                kb_results    - Dict mapping pos -> list of KB doc snippets
                content_html  - The inner HTML body (with data-pos attributes)
                file_type     - Original file type
                file_path     - Original file path
        """
        from modules.document_converter import DocumentConverter
        from modules.llm_field_detector import LLMFieldDetector
        from modules.survey_filler import SurveyFiller

        logger.info("=== load_and_analyze START: %s (%s, supplier=%s) ===",
                    os.path.basename(file_path), file_type, supplier)

        # 1. Convert document to anchored text
        converter = DocumentConverter()
        doc_text = converter.convert(file_path, file_type)
        logger.info("Document converted: %d chars, %d position keys",
                    len(doc_text.text), len(doc_text.position_map))

        # 2. Detect fillable fields
        detector = LLMFieldDetector()
        fields = detector.detect(doc_text, file_type)
        logger.info("Field detection: %d fields found", len(fields))

        # 3. Search KB for each field
        kb_results = {}
        for f in fields:
            pos = f.get("pos", "")
            label = f.get("label", "")
            query = label
            if supplier:
                query = f"{label} {supplier}"
            docs = self.vector_store.search(query, k=5)
            if docs:
                kb_results[pos] = [
                    {"content": d.page_content[:500], "source": d.metadata.get("source", "")}
                    for d in docs
                ]
        logger.info("KB search: %d fields have results", len(kb_results))

        # 4. Generate content HTML for field reference
        content_html = self._make_fallback_html(file_path, doc_text.position_map, file_type)

        # 5. Save file for OnlyOffice and generate editor HTML
        from modules.onlyoffice_templates import make_editor_html as make_oo_html
        from modules.onlyoffice_server import ensure_server, save_for_editing

        server_url = ensure_server()
        with open(file_path, "rb") as f:
            file_data = f.read()
        stored_name = save_for_editing(file_data, os.path.basename(file_path))
        editor_html = make_oo_html(server_url, stored_name, file_type)

        return {
            "html": editor_html,
            "fields": fields,
            "kb_results": kb_results,
            "content_html": content_html,
            "file_type": file_type,
            "file_path": file_path,
            "stored_name": stored_name,
            "server_url": server_url,
        }

    # ── DOCX → HTML ───────────────────────────────────────────────────────

    def _make_fallback_html(self, file_path, position_map, file_type):
        """Generate reference HTML (for field detection, not editing)."""
        if file_type == "docx":
            return self.docx_to_html(file_path, position_map)
        elif file_type in ("xlsx", "xls"):
            return self.xlsx_to_html(file_path, position_map)
        return ""

    def docx_to_html(self, file_path: str, position_map: dict) -> str:
        """Convert a DOCX file to HTML with data-pos attributes.

        Preserves font, size, bold/italic/underline/strike, color, background.
        """
        parts = []
        doc = DocxDocument(file_path)

        # Track paragraphs and tables in document order
        para_idx = 0
        table_idx = 0

        for block in doc.element.body:
            tag = block.tag.split("}")[-1] if "}" in block.tag else block.tag

            if tag == "p":
                para = doc.paragraphs[para_idx]
                p_html = self._paragraph_to_html(para, para_idx)
                parts.append(p_html)
                para_idx += 1

            elif tag == "tbl":
                # Get current table
                if table_idx < len(doc.tables):
                    table = doc.tables[table_idx]
                    t_html = self._table_to_html(table, table_idx)
                    parts.append(t_html)
                table_idx += 1

        content = "\n".join(parts)
        logger.info("DOCX → HTML: %d chars", len(content))
        return content

    def _get_table_col_widths(self, table) -> list:
        widths = []
        import re as _re
        ns = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
        tbl_grid = table._tbl.find(f'{{{ns}}}tblGrid')
        if tbl_grid is not None:
            for col in tbl_grid:
                w = col.get(f'{{{ns}}}w')
                if w:
                    widths.append(int(w))
        return widths

    def _cell_bg_color(self, tc):
        ns = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
        tc_pr = tc.find(f'{{{ns}}}tcPr')
        if tc_pr is not None:
            shd = tc_pr.find(f'{{{ns}}}shd')
            if shd is not None:
                fill = shd.get(f'{{{ns}}}fill')
                if fill and fill not in ('auto', 'FFFFFF'):
                    return ''.join(('#', fill))
                bg = shd.get(f'{{{ns}}}bgColor')
                if bg and bg not in ('auto', 'FFFFFF'):
                    return ''.join(('#', bg))
        return None

    def _tc_cell_obj(self, row, tc):
        ns = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
        tcs = row._tr.findall(f'{{{ns}}}tc')
        for i, ti in enumerate(tcs):
            if ti is tc and i < len(row.cells):
                return row.cells[i]
        return None

    def _cell_to_html(self, cell, tbl_idx, r_idx, c_grid, colspan=1, rowspan=1):
        parts = []
        for pi, para in enumerate(cell.paragraphs):
            if pi > 0:
                parts.append('<br>')
            inner = ''.join(self._run_to_html(r) for r in para.runs)
            if not inner:
                inner = html.escape(para.text)
            parts.append(inner)
        return ''.join(parts)

    def _paragraph_to_html(self, para, idx: int) -> str:
        """Convert to HTML, preserving spacing & whitespace."""
        pos_key = ''.join(('p', str(idx)))
        style = para.style.name if para.style else ''
        is_heading = style.lower().startswith('heading') if style else False
        tag = ''.join(('h', style[-1])) if is_heading and style[-1].isdigit() else 'p'
        inner = ''.join(self._run_to_html(r) for r in para.runs)
        if not inner:
            inner = html.escape(para.text)
        sp = []
        if para.alignment is not None:
            amap = {0: 'left', 1: 'center', 2: 'right', 3: 'justify'}
            sp.append(f'text-align:{amap.get(para.alignment, chr(108)+chr(101)+chr(102)+chr(116))}')
        sp.append('white-space:pre-wrap')
        pf = para.paragraph_format
        if pf.space_before and pf.space_before.pt > 0:
            sp.append(f'margin-top:{pf.space_before.pt:.1f}pt')
        if pf.space_after and pf.space_after.pt > 0:
            sp.append(f'margin-bottom:{pf.space_after.pt:.1f}pt')
        if pf.left_indent and pf.left_indent.pt > 0:
            sp.append(f'margin-left:{pf.left_indent.pt:.1f}pt')
        if pf.first_line_indent and pf.first_line_indent.pt:
            sp.append(f'text-indent:{pf.first_line_indent.pt:.1f}pt')
        if pf.line_spacing:
            sp.append(f'line-height:{pf.line_spacing}')
        sstr = ' style="{}"'.format(';'.join(sp)) if sp else ''
        data_original = html.escape(para.text, quote=True)
        return f'<{tag} data-pos="{pos_key}" data-original="{data_original}"{sstr}>' + inner + f'</{tag}>'


    def _table_to_html(self, table, idx: int) -> str:
        """Convert a python-docx Table to HTML, handling merged cells & shading."""
        ns = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
        rows_html = []
        num_rows = len(table.rows)
        col_widths = self._get_table_col_widths(table)
        total_w = sum(col_widths) if col_widths else 1
        vmerge_active = {}
        for r_idx, row in enumerate(table.rows):
            tcs = row._tr.findall(f'{{{ns}}}tc')
            cols_html = []
            grid_col = 0
            for tc in tcs:
                while grid_col in vmerge_active and vmerge_active[grid_col] > 0:
                    vmerge_active[grid_col] -= 1
                    if vmerge_active[grid_col] <= 0:
                        del vmerge_active[grid_col]
                    grid_col += 1
                tc_pr = tc.find(f'{{{ns}}}tcPr')
                colspan = 1
                vmerge = None
                if tc_pr is not None:
                    gs = tc_pr.find(f'{{{ns}}}gridSpan')
                    if gs is not None:
                        colspan = int(gs.get(f'{{{ns}}}val', 1))
                    vm = tc_pr.find(f'{{{ns}}}vMerge')
                    if vm is not None:
                        vmerge = vm.get(f'{{{ns}}}val', 'continue')
                if vmerge == 'continue':
                    for c in range(colspan):
                        vmerge_active[grid_col + c] = vmerge_active.get(grid_col + c, 0) + 1
                    grid_col += colspan
                    continue
                rowspan = 1
                if vmerge == 'restart':
                    for chk_r in range(r_idx + 1, num_rows):
                        ctcs = table.rows[chk_r]._tr.findall(f'{{{ns}}}tc')
                        cc = 0
                        found = False
                        for ctc in ctcs:
                            if cc == grid_col:
                                cpr = ctc.find(f'{{{ns}}}tcPr')
                                if cpr is not None:
                                    cvm = cpr.find(f'{{{ns}}}vMerge')
                                    if cvm is not None:
                                        cv = cvm.get(f'{{{ns}}}val', 'continue')
                                        if cv == 'continue':
                                            rowspan += 1
                                            found = True
                                            break
                            cpr2 = ctc.find(f'{{{ns}}}tcPr')
                            cs = 1
                            if cpr2 is not None:
                                cgs = cpr2.find(f'{{{ns}}}gridSpan')
                                if cgs is not None:
                                    cs = int(cgs.get(f'{{{ns}}}val', 1))
                            cc += cs
                        if not found:
                            break
                bg = self._cell_bg_color(tc)
                w_pct = 0
                for c in range(colspan):
                    if grid_col + c < len(col_widths):
                        w_pct += col_widths[grid_col + c]
                w_pct = max(1, w_pct / total_w * 100) if total_w > 0 else 100
                cell_obj = self._tc_cell_obj(row, tc)
                cell_html = self._cell_to_html(cell_obj, idx, r_idx, grid_col, colspan, rowspan) if cell_obj else ''
                xattr = ''
                if colspan > 1: xattr += f' colspan="{colspan}"'
                if rowspan > 1: xattr += f' rowspan="{rowspan}"'
                sp = []
                if w_pct < 100: sp.append(f'width:{w_pct:.1f}%')
                if bg: sp.append(f'background-color:{bg}')
                sstr = f' style="{chr(59).join(sp)}"' if sp else ''
                tag = 'th' if r_idx == 0 else 'td'
                pk = f't{idx}_r{r_idx}_c{grid_col}'
                og = html.escape((cell_obj.text.strip() if cell_obj else ''), quote=True)
                cols_html.append(f'<{tag} data-pos="{pk}" data-original="{og}"{sstr}{xattr}>{cell_html}</{tag}>')
                grid_col += colspan
            rows_html.append('<tr>' + ''.join(cols_html) + '</tr>')
        wpct = min(100, total_w / 15) if col_widths else 100
        return f'<table style="width:{wpct:.0f}%">' + ''.join(rows_html) + '</table>'


    def _run_to_html(self, run) -> str:
        """Convert a python-docx Run to HTML span with inline styles."""
        text = html.escape(run.text)
        if not text:
            return ""

        styles = {}
        f = run.font

        if f.bold:
            styles["font-weight"] = "bold"
        if f.italic:
            styles["font-style"] = "italic"
        if f.underline:
            styles["text-decoration"] = "underline"
        if f.strike:
            styles["text-decoration"] = "line-through"
        if f.size:
            pt = f.size.pt
            styles["font-size"] = f"{pt:.0f}pt" if pt == int(pt) else f"{pt:.1f}pt"
        if f.name:
            styles["font-family"] = f.name
        if f.color and f.color.rgb:
            styles["color"] = str(f.color.rgb)
        if f.highlight_color:
            styles["background-color"] = f.highlight_color.name.lower().replace("_", "")
        if f.superscript:
            styles["vertical-align"] = "super"
            styles["font-size"] = "smaller"
        if f.subscript:
            styles["vertical-align"] = "sub"
            styles["font-size"] = "smaller"

        if not styles:
            return text

        style_str = ";".join(f"{k}:{v}" for k, v in styles.items())
        return f'<span style="{style_str}">{text}</span>'

    # ── XLSX → HTML ───────────────────────────────────────────────────────

    def xlsx_to_html(self, file_path: str, position_map: dict) -> str:
        """Convert an XLSX file to HTML tables with data-pos attributes."""
        parts = []
        wb = load_workbook(file_path, read_only=True, data_only=True)

        for s_idx, sheet_name in enumerate(wb.sheetnames):
            ws = wb[sheet_name]

            sheet_title = html.escape(sheet_name)
            parts.append(f'<h3 data-pos="x{s_idx}_sheet" data-original="{sheet_title}">📊 {sheet_title}</h3>')

            rows_html = []
            for r_idx, row in enumerate(ws.iter_rows(values_only=False)):
                cols_html = []
                for c_idx, cell in enumerate(row):
                    pos_key = f"x{s_idx}_r{r_idx}_c{c_idx}"
                    val = str(cell.value) if cell.value is not None else ""
                    escaped_val = html.escape(val)
                    data_original = _escape_data_pos(val)

                    # Check if this cell looks like a header
                    tag = "th" if r_idx == 0 else "td"
                    cols_html.append(
                        f'<{tag} data-pos="{pos_key}" data-original="{data_original}">'
                        f'{escaped_val}</{tag}>'
                    )
                if cols_html:
                    rows_html.append("<tr>" + "".join(cols_html) + "</tr>")

            if rows_html:
                parts.append("<table>" + "".join(rows_html) + "</table>")

            parts.append("<br>")

        wb.close()
        content = "\n".join(parts)
        logger.info("XLSX → HTML: %d chars, %d sheets", len(content), len(wb.sheetnames))
        return content

    # ── Finalize: write edits back ─────────────────────────────────────────

    def _apply_formats_to_run(self, run, formats: dict):
        """Apply Quill.js format dict to a python-docx Run."""
        if formats.get("bold"):
            run.font.bold = True
        if formats.get("italic"):
            run.font.italic = True
        if formats.get("underline"):
            run.font.underline = True
        if formats.get("strike"):
            run.font.strike = True
        if formats.get("color"):
            try:
                r, g, b = _hex_to_rgb(formats["color"])
                run.font.color.rgb = RGBColor(r, g, b)
            except Exception:
                pass
        if formats.get("size"):
            try:
                # Size may be like "16px" or "12pt" or just "16"
                sz = formats["size"]
                if isinstance(sz, str):
                    sz = sz.replace("px", "").replace("pt", "").strip()
                run.font.size = Pt(int(float(sz)) * 3 // 4)  # px→pt approximation
            except (ValueError, TypeError):
                pass
        if formats.get("font"):
            run.font.name = formats["font"]
        if formats.get("background"):
            run.font.highlight_color = formats["background"]

    def _set_run_text(self, run, text: str):
        """Set text on a run, clearing existing content first."""
        run.text = ""
        run._r.text = text if text else ""

    def finalize(self, original_path: str, file_type: str, edited_fields: list[dict],
                 suffix: str = "_edited") -> str:
        """Apply edited fields to a copy of the original document.

        Args:
            original_path: Path to the original DOCX/XLSX.
            file_type: 'docx', 'xlsx', or 'xls'.
            edited_fields: List of {pos, text, formats} dicts.
            suffix: Suffix for output filename.

        Returns:
            Path to the output file.
        """
        import shutil

        # Create output path
        os.makedirs(FILLED_DIR, exist_ok=True)
        base = os.path.basename(original_path)
        name, ext = os.path.splitext(base)
        out_path = os.path.join(FILLED_DIR, f"{name}{suffix}{ext}")

        # Copy original to output
        shutil.copy2(original_path, out_path)
        logger.info("finalize: writing to %s", out_path)

        if file_type == "docx":
            self._finalize_docx(out_path, edited_fields)
        elif file_type in ("xlsx", "xls"):
            self._finalize_xlsx(out_path, edited_fields)

        return out_path

    def _finalize_docx(self, path: str, edited_fields: list[dict]):
        """Apply edits to a DOCX file in-place."""
        doc = DocxDocument(path)

        # Build lookup: pos -> edited field
        edits = {f["pos"]: f for f in edited_fields if f.get("edited")}
        if not edits:
            logger.info("finalize_docx: no edited fields, skipping")
            return

        para_idx = 0
        table_idx = 0

        for block in doc.element.body:
            tag = block.tag.split("}")[-1] if "}" in block.tag else block.tag
            if tag == "p":
                para = doc.paragraphs[para_idx]
                pos_key = f"p{para_idx}"
                if pos_key in edits:
                    self._apply_para_edit(para, edits[pos_key])
                para_idx += 1
            elif tag == "tbl":
                if table_idx < len(doc.tables):
                    table = doc.tables[table_idx]
                    self._apply_table_edits(table, table_idx, edits)
                table_idx += 1

        doc.save(path)
        logger.info("finalize_docx: saved %d edits to %s", len(edits), path)

    def _apply_para_edit(self, para, edit: dict):
        """Apply edit to a paragraph."""
        text = edit.get("text", "")
        formats = edit.get("formats", {})

        # Clear existing runs and write new text with format
        for run in para.runs:
            run.text = ""

        # Use first run or add new one
        if para.runs:
            target_run = para.runs[0]
            target_run.text = text
        else:
            target_run = para.add_run(text)

        self._apply_formats_to_run(target_run, formats)

    def _apply_table_edits(self, table, tbl_idx: int, edits: dict):
        """Apply edits to table cells."""
        for r_idx, row in enumerate(table.rows):
            for c_idx, cell in enumerate(row.cells):
                pos_key = f"t{tbl_idx}_r{r_idx}_c{c_idx}"
                if pos_key not in edits:
                    continue
                edit = edits[pos_key]
                text = edit.get("text", "")
                formats = edit.get("formats", {})

                # Clear and set first paragraph of cell
                if cell.paragraphs:
                    first_para = cell.paragraphs[0]
                    # Clear all runs
                    for run in first_para.runs:
                        run.text = ""
                    # Set text on first run or add new
                    if first_para.runs:
                        first_para.runs[0].text = text
                    else:
                        new_run = first_para.add_run(text)
                        self._apply_formats_to_run(new_run, formats)

    def _finalize_xlsx(self, path: str, edited_fields: list[dict]):
        """Apply edits to XLSX file in-place."""
        from openpyxl import load_workbook as lw_xlsx

        edits = {f["pos"]: f for f in edited_fields if f.get("edited")}
        if not edits:
            return

        wb = lw_xlsx(path)
        pos_pat = re.compile(r"^x(\d+)_r(\d+)_c(\d+)$")

        for pos_key, edit in edits.items():
            m = pos_pat.match(pos_key)
            if not m:
                continue
            s_idx, r_idx, c_idx = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if s_idx >= len(wb.sheetnames):
                continue
            ws = wb[wb.sheetnames[s_idx]]
            cell = ws.cell(row=r_idx + 1, column=c_idx + 1)
            cell.value = edit.get("text", "")

        wb.save(path)
        wb.close()
        logger.info("finalize_xlsx: saved %d edits to %s", len(edits), path)

    # ── AI fill integration ─────────────────────────────────────────────────

    def ai_fill_field(self, field: dict, supplier: str = None) -> str:
        """Use the existing SurveyFiller to fill a single field.

        Returns the filled text string.
        """
        from modules.survey_filler import SurveyFiller
        filler = SurveyFiller(self.vector_store)
        results = filler.fill(
            fields=[field],
            supplier=supplier,
        )
        if results:
            return results[0].get("filled_value", "")
        return ""

    def ai_fill_all(self, fields: list[dict], supplier: str = None) -> list[dict]:
        """Fill all fields using the existing SurveyFiller.

        Returns the list of edits (same format as edited_fields).
        """
        from modules.survey_filler import SurveyFiller
        filler = SurveyFiller(self.vector_store)
        results = filler.fill(
            fields=fields,
            supplier=supplier,
        )
        # Convert to edit format
        edits = []
        for r in results:
            edits.append({
                "pos": r.get("pos", ""),
                "text": r.get("filled_value", ""),
                "original": r.get("original", ""),
                "edited": bool(r.get("filled_value")),
                "formats": {},
            })
        return edits
