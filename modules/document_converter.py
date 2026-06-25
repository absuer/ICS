"""Document converter -- convert DOCX/XLSX/XLS to unified text with position anchors.

Position key formats:
    p{N}        = paragraph N (0-indexed)
    t{T}_{R}_{C}= table cell (T=table index, R=row, C=col, 0-indexed)
    x{S}_{R}_{C}= Excel cell (S=sheet index, R=row, C=col, 0-indexed)

Output is a DocumentText containing the full anchored text and a position_map
that maps each position key to its metadata (type, indices, context).
"""
import logging
import os
import re
import tempfile
from dataclasses import dataclass, field
from typing import Dict, List

from docx import Document as DocxDocument
from openpyxl import load_workbook

from config import LLM_FIELD_DETECTION_MAX_CHARS

logger = logging.getLogger("intelligent-cs.document_converter")

# Patterns for slim-text filtering: identify paragraphs likely to be fillable
_COLON_EMPTY_PAT = re.compile(r"[:：]\s*$")          # text ending with colon + whitespace
_CHECKBOX_ANY = re.compile(r"[□⬜☐☑☒]")  # □ ⬜ ☐ ☑ ☒
_UNDERSCORE_PAT = re.compile(r"_{3,}")                # 3+ underscores
_PLACEHOLDER_PAT = re.compile(r"[【].*?[】]|\{\{.*?\}\}")  # 【】 or {{}}


def _collect_pos_keys(line: str, pos_map: Dict[str, dict], slim_map: Dict[str, dict]):
    """Copy position map entries for all position keys found in a line."""
    for match in re.finditer(r"\[([pxt][^\]]+)\]", line):
        key = match.group(1)
        if key in pos_map:
            slim_map[key] = pos_map[key]


@dataclass
class DocumentText:
    """Unified intermediate representation of a survey document.

    Attributes:
        text: Full text with position anchors.
        position_map: Dict mapping position key (e.g. "p6") to field metadata.
        file_type: Original file type (docx, xlsx, xls).
        file_path: Original file path (for reference).
    """
    text: str
    position_map: Dict[str, dict] = field(default_factory=dict)
    file_type: str = ""
    file_path: str = ""


class DocumentConverter:
    """Convert DOCX/XLSX/XLS to a unified anchored-text representation."""

    # ---- public API ----

    def convert(self, file_path: str, file_type: str) -> DocumentText:
        """Convert a survey file to DocumentText with position anchors.

        Args:
            file_path: Path to the document.
            file_type: One of "docx", "xlsx", "xls".

        Returns:
            DocumentText with anchored text and position_map.
        """
        if file_type == "docx":
            dt = self._convert_docx(file_path)
        elif file_type == "xlsx":
            dt = self._convert_xlsx(file_path)
        elif file_type == "xls":
            dt = self._convert_xls(file_path)
        else:
            raise ValueError(f"Unsupported file type: {file_type}")

        dt.file_type = file_type
        dt.file_path = file_path

        # Build a slim version: only keep lines likely to contain fillable fields
        original_chars = len(dt.text)
        original_keys = len(dt.position_map)
        slim_lines, slim_map = self._build_slim(dt.text, dt.position_map)
        dt.text = "\n".join(slim_lines)
        dt.position_map = slim_map
        logger.info(
            "Slim filter: %d → %d chars, %d → %d position keys",
            original_chars, len(dt.text),
            original_keys, len(dt.position_map),
        )

        # Truncate very long documents to keep LLM context manageable
        max_chars = LLM_FIELD_DETECTION_MAX_CHARS
        if len(dt.text) > max_chars:
            logger.warning(
                "Document text too long (%d chars), truncating to %d chars for LLM field detection",
                len(dt.text), max_chars,
            )
            truncated = dt.text[:max_chars]
            cutoff = truncated.rfind("\n")
            if cutoff > max_chars * 0.8:
                truncated = truncated[:cutoff]
            truncated += "\n\n... (文档过长，已截断剩余内容)"

            new_map = {}
            for key, meta in dt.position_map.items():
                escaped = re.escape(key)
                if re.search(rf"\[{escaped}\]", truncated):
                    new_map[key] = meta
            dt.position_map = new_map
            dt.text = truncated

        return dt

    # ---- Slim-text filter ----

    @staticmethod
    def _build_slim(full_text: str, pos_map: Dict[str, dict]) -> tuple:
        """Filter the full text to only include lines likely to have fillable fields.

        Filtering rules:
          - Paragraphs: keep only those with empty-after-colon, checkbox,
            underscore, or placeholder markers.
          - Table rows: keep only rows that contain at least one [EMPTY] cell,
            plus the first row (header).
          - Sheet rows: keep only rows that contain at least one [EMPTY] cell,
            plus the first row (header).
        """
        lines = full_text.split("\n")
        slim_lines = []
        slim_map: Dict[str, dict] = {}

        table_lines_buffer: List[str] = []  # collect lines within a table block
        sheet_lines_buffer: List[str] = []
        in_table = False
        in_sheet = False

        def flush_table():
            if table_lines_buffer:
                # Always keep header line
                slim_lines.append(table_lines_buffer[0])
                _collect_pos_keys(table_lines_buffer[0], pos_map, slim_map)
                # Keep rows with [EMPTY]
                for row_line in table_lines_buffer[1:]:
                    if "[EMPTY]" in row_line:
                        slim_lines.append(row_line)
                        _collect_pos_keys(row_line, pos_map, slim_map)
                table_lines_buffer.clear()

        def flush_sheet():
            if sheet_lines_buffer:
                slim_lines.append(sheet_lines_buffer[0])
                _collect_pos_keys(sheet_lines_buffer[0], pos_map, slim_map)
                for row_line in sheet_lines_buffer[1:]:
                    if "[EMPTY]" in row_line:
                        slim_lines.append(row_line)
                        _collect_pos_keys(row_line, pos_map, slim_map)
                sheet_lines_buffer.clear()

        for line in lines:
            stripped = line.strip()

            # Detect table/sheet block starts
            if stripped.startswith("TABLE ") or stripped.startswith("SHEET "):
                if in_table:
                    flush_table()
                if in_sheet:
                    flush_sheet()
                in_table = stripped.startswith("TABLE ")
                in_sheet = stripped.startswith("SHEET ")
                if in_table:
                    table_lines_buffer = [line]
                else:
                    sheet_lines_buffer = [line]
                continue

            if in_table:
                table_lines_buffer.append(line)
                continue

            if in_sheet:
                sheet_lines_buffer.append(line)
                continue

            # Paragraph line
            if not stripped:
                continue  # skip blank paragraphs

            # Extract text after the position key
            text_part = re.sub(r"^\[p\d+\]\s*", "", stripped)

            # Keep if it has a colon with nothing (or only spaces/checkboxes) after it,
            # or contains checkbox/underscore/placeholder markers
            if _COLON_EMPTY_PAT.search(text_part):
                slim_lines.append(line)
                _collect_pos_keys(line, pos_map, slim_map)
            elif _PLACEHOLDER_PAT.search(text_part):
                slim_lines.append(line)
                _collect_pos_keys(line, pos_map, slim_map)
            elif _CHECKBOX_ANY.search(text_part):
                slim_lines.append(line)
                _collect_pos_keys(line, pos_map, slim_map)
            elif _UNDERSCORE_PAT.search(text_part):
                slim_lines.append(line)
                _collect_pos_keys(line, pos_map, slim_map)
            # Otherwise skip this paragraph — it's already filled or not a field

        flush_table()
        flush_sheet()

        return slim_lines, slim_map

    # ---- DOCX ----

    def _convert_docx(self, file_path: str) -> DocumentText:
        doc = DocxDocument(file_path)
        lines: List[str] = []
        pos_map: Dict[str, dict] = {}

        # 1. Paragraphs
        for pi, para in enumerate(doc.paragraphs):
            text = para.text.strip()
            pos_key = f"p{pi}"
            lines.append(f"[{pos_key}] {text}")
            pos_map[pos_key] = {
                "type": "paragraph",
                "para_idx": pi,
                "text": text,
                "pos": pos_key,
            }

        # 2. Tables
        for ti, table in enumerate(doc.tables):
            nrows = len(table.rows)
            ncols = len(table.columns)
            lines.append(f"TABLE t{ti} ({ncols} col):")
            pos_map[f"t{ti}"] = {
                "type": "table",
                "tbl_idx": ti,
                "nrows": nrows,
                "ncols": ncols,
                "pos": f"t{ti}",
            }

            for ri, row in enumerate(table.rows):
                cells = row.cells
                cell_parts = []
                for ci, cell in enumerate(cells):
                    pos_key = f"t{ti}_r{ri}_c{ci}"
                    cell_text = cell.text.strip()
                    display = cell_text if cell_text else "[EMPTY]"
                    cell_parts.append(f"[{pos_key}] {display}")
                    pos_map[pos_key] = {
                        "type": "table_cell",
                        "tbl_idx": ti,
                        "row": ri,
                        "col": ci,
                        "text": cell_text,
                        "pos": pos_key,
                    }
                lines.append("  " + " | ".join(cell_parts))

        full_text = "\n".join(lines)
        logger.info("DOCX converted: %d paragraphs, %d tables, %d position keys",
                     len(doc.paragraphs), len(doc.tables), len(pos_map))
        return DocumentText(text=full_text, position_map=pos_map)

    # ---- XLSX ----

    def _convert_xlsx(self, file_path: str) -> DocumentText:
        wb = load_workbook(file_path, data_only=True)
        lines: List[str] = []
        pos_map: Dict[str, dict] = {}

        for si, sheet_name in enumerate(wb.sheetnames):
            ws = wb[sheet_name]
            lines.append(f"SHEET {si}: {sheet_name}")
            pos_map[f"x{si}"] = {
                "type": "sheet",
                "sheet_idx": si,
                "sheet_name": sheet_name,
                "pos": f"x{si}",
            }

            for row_rows in ws.iter_rows(min_row=1, max_row=ws.max_row, max_col=ws.max_column):
                row_num = row_rows[0].row
                cell_parts = []
                for cell in row_rows:
                    ci = cell.column - 1
                    ri = row_num - 1
                    pos_key = f"x{si}_r{ri}_c{ci}"
                    val = cell.value
                    if val is None or (isinstance(val, str) and not val.strip()):
                        display = "[EMPTY]"
                    else:
                        display = str(val).strip()
                    cell_parts.append(f"[{pos_key}] {display}")
                    pos_map[pos_key] = {
                        "type": "xlsx_cell",
                        "sheet": sheet_name,
                        "sheet_idx": si,
                        "row": row_num,
                        "col": ci + 1,
                        "text": str(val).strip() if val is not None else "",
                        "pos": pos_key,
                    }
                lines.append("  " + " | ".join(cell_parts))

        wb.close()
        full_text = "\n".join(lines)
        logger.info("XLSX converted: %d sheets, %d position keys",
                     len(wb.sheetnames), len(pos_map))
        return DocumentText(text=full_text, position_map=pos_map)

    # ---- XLS (binary) ----

    def _convert_xls(self, file_path: str) -> DocumentText:
        """Convert legacy .xls by first converting to .xlsx."""
        import xlrd
        from openpyxl import Workbook

        wb_xls = xlrd.open_workbook(file_path)
        wb_xlsx = Workbook()
        wb_xlsx.remove(wb_xlsx.active)

        for si, sheet_name in enumerate(wb_xls.sheet_names()):
            ws_xls = wb_xls.sheet_by_name(sheet_name)
            ws_xlsx = wb_xlsx.create_sheet(title=sheet_name[:31])
            for row_idx in range(ws_xls.nrows):
                for col_idx in range(ws_xls.ncols):
                    val = ws_xls.cell_value(row_idx, col_idx)
                    ws_xlsx.cell(row=row_idx + 1, column=col_idx + 1, value=val)

        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx")
        tmp.close()
        try:
            wb_xlsx.save(tmp.name)
            return self._convert_xlsx(tmp.name)
        finally:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
