"""Survey filler -- auto-fill surveys using knowledge base + LLM."""
import logging
import re
import uuid
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Optional, Callable

from docx import Document as DocxDocument
from docx.shared import Pt, RGBColor
from openpyxl import load_workbook
from langchain_openai import ChatOpenAI
from langchain_core.documents import Document

from config import (
    LLM_MODEL,
    LLM_API_KEY,
    LLM_BASE_URL,
    FILLED_DIR,
    FILL_KB_TOP_K,
    FILL_MAX_WORKERS,
)
from .document_converter import DocumentConverter, DocumentText
from .llm_field_detector import LLMFieldDetector

logger = logging.getLogger("intelligent-cs.survey_filler")

FILL_SYSTEM_PROMPT = (
    "你是一个专业的文档填写助手。请根据知识库内容，填写以下调查表字段。\n\n"
    "要求：\n"
    "1. 答案必须基于上方知识库内容，不得编造。\n"
    "2. 如果知识库中没有相关信息，填写空字符串。\n"
    '3. 严格返回 JSON 格式：{"label": "字段问题", "answer": "答案"}\n'
    "4. 答案应简洁、直接，不要加解释性前缀。\n"
    "5. 答案使用中文。\n\n"
    "请只输出 JSON："
)

FIELD_FILL_USER_TEMPLATE = (
    "## 待填写字段\n{fields_section}\n\n"
    "## 知识库相关内容\n{kb_section}\n\n"
    "请输出 JSON（包含 label 和 answer 字段）："
)

# Patterns for JSON response parsing
CODE_FENCE_PAT = re.compile(r"```(?:json)?\s*(.+?)\s*```", re.DOTALL)


# ---- module-level helpers (picklable for ThreadPoolExecutor) --------------

def _parse_json_response(raw):
    """Parse LLM JSON response returning (label, answer) tuple.

    New format:  {"label": "企业名称", "answer": "南通海一电子"}
    Old format:  {"1": "南通海一电子"}  → answer extracted from key "1"
    """
    import json as _json
    # Strategy 1: Direct JSON parse
    try:
        result = _json.loads(raw.strip())
        if isinstance(result, dict):
            label = result.get("label", "")
            answer = result.get("answer", "")
            # New format: both present
            if label and answer:
                return label, answer
            # Old format fallback: {"1": "answer"}
            if "1" in result:
                return "", result["1"]
            # Partial: only label or only answer
            return label or "", answer or ""
    except Exception:
        pass
    # Strategy 2: Extract from code fence
    m = CODE_FENCE_PAT.search(raw)
    if m:
        try:
            result = _json.loads(m.group(1).strip())
            if isinstance(result, dict):
                label = result.get("label", "")
                answer = result.get("answer", "")
                if label and answer:
                    return label, answer
                if "1" in result:
                    return "", result["1"]
                return label or "", answer or ""
        except Exception:
            pass
    # Strategy 3: Fallback — return raw text as answer
    stripped = raw.strip()
    return "", stripped if stripped else ""




class SurveyFiller:
    """Auto-fill survey / questionnaire using knowledge base + LLM."""

    def __init__(self, vector_store, llm=None):
        self.vector_store = vector_store
        self.llm = llm or ChatOpenAI(
            model=LLM_MODEL,
            openai_api_key=LLM_API_KEY,
            openai_api_base=LLM_BASE_URL,
            temperature=0.3,
            request_timeout=120,  # Increased from 60 — field fill with KB context may take longer
            max_retries=1,
            max_tokens=512,  # Safe now that thinking is disabled
            extra_body={"chat_template_kwargs": {"enable_thinking": False}},
        )

    # ---------------------------------------------------------------- analyze

    def analyze(self, file_path, file_type):
        """Parse a survey file using LLM field detection and return fields to fill.

        Uses DocumentConverter to produce a unified anchored-text representation,
        then LLMFieldDetector to identify fillable fields via a single LLM call.
        """
        import time as _time
        _t0 = _time.time()
        logger.info("=== analyze START: file=%s, type=%s ===", file_path, file_type)

        converter = DocumentConverter()
        doc_text = converter.convert(file_path, file_type)
        _t1 = _time.time()
        logger.info("analyze: document_converter took %.1fs (text_len=%d, position_keys=%d)",
                     _t1 - _t0, len(doc_text.text), len(doc_text.position_map))

        logger.info("analyze: creating LLMFieldDetector, LLM base_url=%s, model=%s",
                     LLM_BASE_URL, LLM_MODEL)
        detector = LLMFieldDetector()  # Creates its own LLM with max_tokens=4096 for JSON output
        logger.info("analyze: calling detector.detect()...")
        fields = detector.detect(doc_text, file_type)
        _t2 = _time.time()
        logger.info("analyze: detector.detect() took %.1fs", _t2 - _t1)

        logger.info("Survey analyze: %d fields detected via LLM (file: %s), total_time=%.1fs",
                     len(fields), os.path.basename(file_path), _t2 - _t0)
        return fields

    # ---------------------------------------------------------------- fill

    def fill(self, fields, supplier=None, progress_callback=None):
        """Fill fields independently with per-field KB search + supplier-scoped LLM.

        Each field is searched independently against the knowledge base,
        rather than all fields sharing a single combined query.
        When `supplier` is provided, it is appended to every search query
        to scope results to the target company.
        """
        total = len(fields)
        if total == 0:
            return []

        results = [None] * total

        def fill_one(idx, field):
            # 构造查询：字段标签 + 供应商限定
            parts = [field.get('label', ''), field.get('context', '')]
            if supplier:
                parts.append(supplier)
            query = " ".join(p.strip() for p in parts if p.strip())

            docs = self.vector_store.search(query, k=FILL_KB_TOP_K) if self.vector_store.count() > 0 else []
            kb_text = "\n\n".join(d.page_content for d in docs) if docs else "(知识库为空)"

            messages = [
                {"role": "system", "content": FILL_SYSTEM_PROMPT},
                {"role": "user", "content": FIELD_FILL_USER_TEMPLATE.format(
                    fields_section=f"1. {field.get('label', '')}  (context: {field.get('context', '')})",
                    kb_section=kb_text,
                )},
            ]
            logger.debug("fill[%d]: user_message (%d chars): %s",
                         idx, len(messages[1]["content"]), messages[1]["content"][:300])
            try:
                resp = self.llm.invoke(messages)
                raw = resp.content.strip()
                reasoning = getattr(resp, 'additional_kwargs', {}).get('reasoning_content', '')
                if not reasoning:
                    reasoning = getattr(resp, 'reasoning_content', '')
                logger.debug("fill[%d]: response (content=%d chars, reasoning=%d chars): %s",
                             idx, len(raw), len(reasoning) if reasoning else 0, raw[:200])
                label_from_llm, answer = _parse_json_response(raw)
                result = dict(field)
                result["label_from_llm"] = label_from_llm or field.get("label", "")
                result["answer"] = answer
                return idx, result
            except Exception as e:
                logger.error("Field %d fill error: %s", idx, e)
                return idx, dict(field, answer="")

        with ThreadPoolExecutor(max_workers=FILL_MAX_WORKERS) as executor:
            futures = {executor.submit(fill_one, i, f): i for i, f in enumerate(fields)}
            for future in as_completed(futures):
                idx, result = future.result(timeout=90)
                results[idx] = result
                if progress_callback:
                    done = sum(1 for r in results if r is not None)
                    progress_callback(done, total)

        return results

    # ---------------------------------------------------------------- generate

    def generate(self, file_path, file_type, filled_fields):
        """Generate a filled document and return the output path."""
        os.makedirs(FILLED_DIR, exist_ok=True)
        original_name = os.path.basename(file_path)
        short_id = uuid.uuid4().hex[:8]
        if file_type == "xls":
            base, _ = os.path.splitext(original_name)
            out_name = f"{short_id}_{base}.xlsx"
        else:
            out_name = f"{short_id}_{original_name}"
        out_path = os.path.join(FILLED_DIR, out_name)

        if file_type == "docx":
            self._generate_docx(file_path, out_path, filled_fields)
        elif file_type == "xlsx":
            self._generate_xlsx(file_path, out_path, filled_fields)
        elif file_type == "xls":
            self._generate_from_xls(file_path, out_path, filled_fields)
        else:
            raise ValueError(f"Unsupported file type: {file_type}")

        logger.info("Generated filled file: %s", out_path)
        return out_path

    def _generate_docx(self, src_path, out_path, filled_fields):
        """Write answers into a copy of the original DOCX, preserving formatting.

        Strategy:
          - Paragraph with ______: insert answer run BEFORE underscore run,
            copying its font formatting. Underscores are KEPT visible.
          - Paragraph without ______ (colon only): insert answer run after the
            colon run, copying its formatting.
          - Table cell [EMPTY]: replace with answer.
          - Table cell with existing text: keep as-is (answer goes to adjacent cell).
        """
        doc = DocxDocument(src_path)

        # Build lookup: para_idx -> answer (last answer wins for dedup)
        para_answers = {}
        table_answers = {}  # (tbl_idx, row, col) -> answer

        for f in filled_fields:
            tp = f.get("type", "")
            ans = f.get("answer", "")
            if not ans:
                continue
            if tp == "paragraph_colon":
                para_answers[f.get("para_idx")] = ans
            elif tp == "table_cell":
                table_answers[(f.get("tbl_idx"), f.get("row"), f.get("col"))] = ans

        # --- Fill paragraphs: insert answer before underscores, keep line ---
        for para_idx, para in enumerate(doc.paragraphs):
            ans = para_answers.get(para_idx)
            if not ans:
                continue

            filled = False

            # Strategy 1: Find underscore run, insert answer BEFORE it
            for run in para.runs:
                if "_" in run.text and len(run.text.strip("_ \t")) <= 2:
                    # This run is primarily underscores (blank placeholder)
                    self._insert_run_before(run, ans, para)
                    filled = True
                    break

            if filled:
                continue

            # Strategy 2: No underscore run → find colon run, insert answer AFTER it
            for run in para.runs:
                if re.search(r'[：:]\s*$', run.text):
                    self._insert_run_after(run, ans, para)
                    filled = True
                    break

            if filled:
                continue

            # Strategy 3: Last resort — append answer run at end of paragraph
            para.add_run(ans)

        # --- Fill table cells ---
        for (tbl_idx, row, col), ans in table_answers.items():
            try:
                cell = doc.tables[tbl_idx].rows[row].cells[col]
                cell_text = cell.text.strip()
                if cell_text == "[EMPTY]" or cell_text == "":
                    # Empty placeholder → fill with answer
                    cell.text = ans
                # else: cell has content — keep as-is (answer goes to adjacent cell)
            except (IndexError, KeyError) as e:
                logger.warning("Could not write to table cell (%d, %d, %d): %s",
                               tbl_idx, row, col, e)

        doc.save(out_path)

    @staticmethod
    def _insert_run_before(target_run, text, para):
        """Insert a new run with `text` directly before `target_run` in the paragraph.

        Copies font formatting from target_run. Returns the new Run.
        """
        # Create a new run at the end of the paragraph, then move its XML element
        new_run = para.add_run(text)
        target_run._element.addprevious(new_run._element)
        SurveyFiller._copy_run_font(target_run, new_run)
        return new_run

    @staticmethod
    def _insert_run_after(target_run, text, para):
        """Insert a new run with `text` directly after `target_run` in the paragraph.

        Copies font formatting from target_run. Returns the new Run.
        """
        # Create a new run at the end of the paragraph, then move its XML element
        new_run = para.add_run(text)
        target_run._element.addnext(new_run._element)
        SurveyFiller._copy_run_font(target_run, new_run)
        return new_run

    @staticmethod
    def _copy_run_font(src_run, dst_run):
        """Copy font formatting (name, size, bold, italic, color) from src to dst."""
        try:
            if src_run.font.name:
                dst_run.font.name = src_run.font.name
        except Exception:
            pass
        try:
            if src_run.font.size:
                dst_run.font.size = src_run.font.size
        except Exception:
            pass
        try:
            dst_run.font.bold = src_run.font.bold
        except Exception:
            pass
        try:
            dst_run.font.italic = src_run.font.italic
        except Exception:
            pass
        try:
            if src_run.font.color and src_run.font.color.rgb:
                dst_run.font.color.rgb = src_run.font.color.rgb
        except Exception:
            pass

    def _generate_xlsx(self, src_path, out_path, filled_fields):
        """Write answers into a copy of the original XLSX."""
        wb = load_workbook(src_path)
        for f in filled_fields:
            if f.get("type") != "xlsx_cell":
                continue
            sheet_name = f.get("sheet", "")
            row = f.get("row")
            col = f.get("col")
            ans = f.get("answer", "")
            if sheet_name and row and col:
                try:
                    wb[sheet_name].cell(row=row, column=col).value = ans
                except (KeyError, IndexError):
                    logger.warning("Could not write to cell (%s, %d, %d)", sheet_name, row, col)
        wb.save(out_path)
        wb.close()

    @staticmethod
    def _convert_xls_to_xlsx(xls_path, xlsx_path):
        """Convert legacy .xls to .xlsx so openpyxl can read it."""
        import xlrd
        from openpyxl import Workbook

        wb_xls = xlrd.open_workbook(xls_path)
        wb_xlsx = Workbook()
        wb_xlsx.remove(wb_xlsx.active)

        for sheet_name in wb_xls.sheet_names():
            ws_xls = wb_xls.sheet_by_name(sheet_name)
            ws_xlsx = wb_xlsx.create_sheet(title=sheet_name[:31])
            for row_idx in range(ws_xls.nrows):
                for col_idx in range(ws_xls.ncols):
                    val = ws_xls.cell_value(row_idx, col_idx)
                    ws_xlsx.cell(row=row_idx + 1, column=col_idx + 1, value=val)

        wb_xlsx.save(xlsx_path)

    def _generate_from_xls(self, src_path, out_path, filled_fields):
        """Fill an .xls survey by converting to .xlsx first."""
        import tempfile
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx")
        tmp.close()
        try:
            self._convert_xls_to_xlsx(src_path, tmp.name)
            self._generate_xlsx(tmp.name, out_path, filled_fields)
        finally:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass

    # ---------------------------------------------------------------- helpers

    @staticmethod
    def save_results_as_json(filled_fields, original_filename):
        """Save fill results as a JSON file alongside the original file name.

        The JSON records each field's label + answer, so users can inspect
        what the LLM produced without opening the document.

        Args:
            filled_fields: List of field dicts with 'label' and 'answer' keys.
            original_filename: The original survey file name (e.g. "供应商调查表.docx").
                              The JSON will be named "{original_name}.json".

        Returns:
            Path to the saved JSON file.
        """
        import json as _json
        os.makedirs(FILLED_DIR, exist_ok=True)
        json_name = f"{os.path.splitext(os.path.basename(original_filename))[0]}.json"
        out_path = os.path.join(FILLED_DIR, json_name)

        # Only keep label + answer entries
        records = []
        for f in filled_fields:
            records.append({
                "label": f.get("label_from_llm", f.get("label", "")),
                "label_original": f.get("label", ""),
                "answer": f.get("answer", ""),
                "pos": f.get("pos", ""),
            })

        with open(out_path, "w", encoding="utf-8") as f:
            _json.dump(records, f, ensure_ascii=False, indent=2)
        logger.info("Results saved as JSON: %s (%d records)", out_path, len(records))
        return out_path

    @staticmethod
    def save_fields(fields, file_path):
        """Save detected fields to a JSON file for inspection."""
        import json as _json
        base = os.path.splitext(os.path.basename(file_path))[0]
        out_name = f"_fields_{base}.json"
        out_path = os.path.join(FILLED_DIR, out_name)
        with open(out_path, "w", encoding="utf-8") as f:
            _json.dump(fields, f, ensure_ascii=False, indent=2)
        logger.info("Fields saved to: %s (%d fields)", out_path, len(fields))
        return out_path

    # ---------------------------------------------------------------- process

    def process(self, file_path, file_type, supplier=None, progress_callback=None, original_filename=None):
        """One-shot: analyze -> fill -> generate."""
        import time as _time
        _t0 = _time.time()
        logger.info("=== process START: file=%s, type=%s, supplier=%s ===",
                     file_path, file_type, supplier)

        fields = self.analyze(file_path, file_type)
        _t1 = _time.time()
        logger.info("process: analyze took %.1fs, fields=%d", _t1 - _t0, len(fields))

        if not fields:
            raise ValueError("No fillable fields found in the document.")

        logger.info("process: starting fill (%d fields, max_workers=%d)...",
                     len(fields), FILL_MAX_WORKERS)
        filled_fields = self.fill(fields, supplier=supplier, progress_callback=progress_callback)
        _t2 = _time.time()
        logger.info("process: fill took %.1fs", _t2 - _t1)

        # Save results as JSON for inspection
        json_path = self.save_results_as_json(filled_fields, original_filename or file_path)
        logger.info("process: JSON saved to %s", json_path)

        out_path = self.generate(file_path, file_type, filled_fields)
        _t3 = _time.time()
        logger.info("=== process DONE in %.1fs: %s ===", _t3 - _t0, out_path)
        return out_path
