"""Tests for survey_filler module (updated for LLM-based field detection)."""
import json
import os
import tempfile
from unittest.mock import MagicMock, patch

import pytest
from docx import Document as DocxDocument
from openpyxl import Workbook
from langchain_core.documents import Document

from modules.survey_filler import SurveyFiller, _parse_json_response


# -- helpers ----------------------------------------------------------------

def _make_docx(paragraphs=None, table_rows=None):
    doc = DocxDocument()
    if paragraphs:
        for text in paragraphs:
            doc.add_paragraph(text)
    if table_rows:
        tbl = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
        for i, row_cells in enumerate(table_rows):
            for j, val in enumerate(row_cells):
                tbl.rows[i].cells[j].text = val
    tmp = tempfile.NamedTemporaryFile(suffix=".docx", delete=False)
    doc.save(tmp.name)
    return tmp.name


def _make_xlsx(sheet_name="Sheet1", rows=None):
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name
    if rows:
        for row_data in rows:
            ws.append(row_data)
    tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
    wb.save(tmp.name)
    wb.close()
    return tmp.name


def _mock_vector_store(docs):
    vs = MagicMock()
    vs.search.return_value = docs
    vs.count.return_value = len(docs)
    return vs


def _mock_llm(response_text):
    llm = MagicMock()
    resp = MagicMock()
    resp.content = response_text
    llm.invoke.return_value = resp
    return llm


# -- analyze: LLM-based detection --------------------------------------------

class TestAnalyze:
    """Tests for analyze() using mock LLMFieldDetector."""

    @patch("modules.survey_filler.LLMFieldDetector")
    @patch("modules.survey_filler.DocumentConverter")
    def test_analyze_docx_returns_fields(self, mock_conv_cls, mock_det_cls):
        """analyze() should return fields from LLMFieldDetector.detect()."""
        mock_det = MagicMock()
        mock_det.detect.return_value = [
            {"type": "paragraph_colon", "label": "供应商名称", "para_idx": 0,
             "context": "[p0] 供应商名称：", "pos": "p0"},
            {"type": "paragraph_colon", "label": "法定代表人", "para_idx": 1,
             "context": "[p1] 法定代表人：", "pos": "p1"},
        ]
        mock_det_cls.return_value = mock_det

        mock_conv = MagicMock()
        mock_conv_cls.return_value = mock_conv

        path = _make_docx(paragraphs=["供应商名称：", "法定代表人："])
        try:
            filler = SurveyFiller(_mock_vector_store([]))
            fields = filler.analyze(path, "docx")
            assert len(fields) == 2
            assert fields[0]["type"] == "paragraph_colon"
            assert fields[0]["label"] == "供应商名称"
            assert fields[1]["label"] == "法定代表人"
        finally:
            os.unlink(path)

    @patch("modules.survey_filler.LLMFieldDetector")
    @patch("modules.survey_filler.DocumentConverter")
    def test_analyze_xlsx_returns_fields(self, mock_conv_cls, mock_det_cls):
        """analyze() should handle xlsx files via LLM detection."""
        mock_det = MagicMock()
        mock_det.detect.return_value = [
            {"type": "xlsx_cell", "label": "供应商名称", "sheet": "Sheet1",
             "row": 2, "col": 2, "context": "[x0_r1_c1] [EMPTY]", "pos": "x0_r1_c1"},
        ]
        mock_det_cls.return_value = mock_det

        mock_conv = MagicMock()
        mock_conv_cls.return_value = mock_conv

        path = _make_xlsx(rows=[["Item", "Content"], ["Supplier Name", None]])
        try:
            filler = SurveyFiller(_mock_vector_store([]))
            fields = filler.analyze(path, "xlsx")
            assert len(fields) == 1
            assert fields[0]["type"] == "xlsx_cell"
        finally:
            os.unlink(path)

    @patch("modules.survey_filler.LLMFieldDetector")
    @patch("modules.survey_filler.DocumentConverter")
    def test_analyze_empty_result(self, mock_conv_cls, mock_det_cls):
        """analyze() should return empty list when no fields detected."""
        mock_det = MagicMock()
        mock_det.detect.return_value = []
        mock_det_cls.return_value = mock_det

        mock_conv = MagicMock()
        mock_conv_cls.return_value = mock_conv

        path = _make_docx(paragraphs=["Just plain text."])
        try:
            filler = SurveyFiller(_mock_vector_store([]))
            fields = filler.analyze(path, "docx")
            assert len(fields) == 0
        finally:
            os.unlink(path)


# -- fill -------------------------------------------------------------------

class TestFill:
    def test_fill_single_field_json(self):
        """Mock LLM returns valid JSON for a single field."""
        vs = _mock_vector_store([
            Document(page_content="Zhejiang Haixing was founded in 2005.", metadata={"source": "test.md"}),
        ])
        fields = [
            {"label": "Company Name", "context": "Supplier name:"},
        ]
        llm = _mock_llm('{"1": "Zhejiang Haixing"}')
        filler = SurveyFiller(vs, llm=llm)

        results = filler.fill(fields)
        assert len(results) == 1
        assert results[0]["answer"] == "Zhejiang Haixing"

    def test_fill_single_field_json_fallback(self):
        """Mock LLM returns plain text (not JSON) — returned as-is."""
        vs = _mock_vector_store([
            Document(page_content="Company located in Zhejiang.", metadata={"source": "test.md"}),
        ])
        fields = [{"label": "Address", "context": ""}]
        llm = _mock_llm("Zhejiang")
        filler = SurveyFiller(vs, llm=llm)
        results = filler.fill(fields)
        assert results[0]["answer"] == "Zhejiang"

    def test_fill_no_knowledge_base(self):
        """Should set answer to empty string when KB has no info."""
        vs = _mock_vector_store([])
        fields = [{"label": "Unknown", "context": ""}]
        llm = _mock_llm("{}")
        filler = SurveyFiller(vs, llm=llm)
        results = filler.fill(fields)
        assert results[0]["answer"] == ""

    def test_fill_empty_fields(self):
        """No fields means no fill."""
        filler = SurveyFiller(_mock_vector_store([]))
        results = filler.fill([])
        assert results == []

    def test_fill_with_supplier(self):
        """fill() with supplier parameter should scope search."""
        vs = _mock_vector_store([
            Document(page_content="Nantong Haizi founded in 2010.", metadata={"source": "test.md"}),
        ])
        fields = [{"label": "Company Name", "context": ""}]

        # Capture search query to verify supplier was included
        search_calls = []
        def capture_search(query, k):
            search_calls.append(query)
            return [Document(page_content="Nantong Haizi", metadata={"source": "test.md"})]
        vs.search = capture_search
        vs.count.return_value = 1

        llm = _mock_llm('{"1": "Nantong Haizi"}')
        filler = SurveyFiller(vs, llm=llm)
        results = filler.fill(fields, supplier="南通海一电子有限公司")

        assert len(results) == 1
        # Verify supplier appeared in search query
        assert any("南通海一电子有限公司" in q for q in search_calls)

    def test_fill_code_fenced_json(self):
        """LLM returns JSON inside code fence -- per-field calls."""
        vs = _mock_vector_store([
            Document(page_content="Contact: Zhang San, Phone: 123456789", metadata={"source": "test.md"}),
        ])

        # Per-field fill: each field gets its own LLM call via fill()
        # Use a call-count-aware mock
        call_count = [0]
        def multi_resp(*args, **kwargs):
            call_count[0] += 1
            resp = MagicMock()
            if call_count[0] == 1:
                resp.content = '```json\n{"1": "Zhang San"}\n```'
            else:
                resp.content = '{"1": "123456789"}'
            return resp

        llm = MagicMock()
        llm.invoke = multi_resp

        fields = [{"label": "Contact", "context": ""}, {"label": "Phone", "context": ""}]
        filler = SurveyFiller(vs, llm=llm)
        results = filler.fill(fields)
        assert results[0]["answer"] == "Zhang San"
        assert results[1]["answer"] == "123456789"


# -- generate ---------------------------------------------------------------

class TestGenerateDocx:
    def test_fill_colon_paragraph(self):
        """Answers are written after colon paragraphs."""
        path = _make_docx(paragraphs=["Supplier Name:", "Supplier Address:"])
        try:
            filler = SurveyFiller(_mock_vector_store([]))
            fields = [
                {"type": "paragraph_colon", "label": "name", "para_idx": 0, "answer": "Zhejiang Haixing"},
                {"type": "paragraph_colon", "label": "addr", "para_idx": 1, "answer": "Hangzhou"},
            ]
            out = filler.generate(path, "docx", fields)
            doc = DocxDocument(out)
            full = "".join(p.text for p in doc.paragraphs)
            assert "Zhejiang Haixing" in full
            assert "Hangzhou" in full
            os.unlink(out)
        finally:
            os.unlink(path)

    def test_fill_table_cell(self):
        """Answers are written into table cells."""
        path = _make_docx(table_rows=[
            ["Item", "Content"],
            ["Supplier Name", ""],
        ])
        try:
            filler = SurveyFiller(_mock_vector_store([]))
            fields = [{"type": "table_cell", "tbl_idx": 0, "row": 1, "col": 1, "answer": "Zhejiang Haixing"}]
            out = filler.generate(path, "docx", fields)
            doc = DocxDocument(out)
            cell_text = doc.tables[0].rows[1].cells[1].text.strip()
            assert cell_text == "Zhejiang Haixing"
            os.unlink(out)
        finally:
            os.unlink(path)


class TestGenerateXlsx:
    def test_write_to_empty_cells(self):
        """Answers are written into the right cells."""
        path = _make_xlsx(rows=[
            ["Item", "Content"],
            ["Supplier Name", None],
        ])
        try:
            filler = SurveyFiller(_mock_vector_store([]))
            fields = [{"type": "xlsx_cell", "sheet": "Sheet1", "row": 2, "col": 2, "answer": "Zhejiang Haixing"}]
            out = filler.generate(path, "xlsx", fields)
            from openpyxl import load_workbook
            wb = load_workbook(out)
            assert wb["Sheet1"].cell(2, 2).value == "Zhejiang Haixing"
            wb.close()
            os.unlink(out)
        finally:
            os.unlink(path)


# -- process ----------------------------------------------------------------

class TestProcessIntegration:
    @patch("modules.survey_filler.LLMFieldDetector")
    @patch("modules.survey_filler.DocumentConverter")
    def test_process_raises_on_no_fields(self, mock_conv_cls, mock_det_cls):
        """process() raises ValueError when no fillable fields found."""
        mock_det = MagicMock()
        mock_det.detect.return_value = []
        mock_det_cls.return_value = mock_det

        mock_conv = MagicMock()
        mock_conv_cls.return_value = mock_conv

        path = _make_docx(paragraphs=["Just plain text, no labels."])
        try:
            filler = SurveyFiller(_mock_vector_store([]))
            with pytest.raises(ValueError, match="No fillable fields"):
                filler.process(path, "docx")
        finally:
            os.unlink(path)


class TestParallel:
    def test_fill_parallel_progress(self):
        """Parallel fill via ThreadPoolExecutor with progress callback."""
        vs = _mock_vector_store([
            Document(page_content=f"line-{i}", metadata={"source": "test.md"})
            for i in range(20)
        ])
        fields = [{"label": f"field-{i}", "context": ""} for i in range(10)]

        # Per-field fill: each field gets its own LLM call; return distinct answers
        call_count = [0]
        def multi_resp(*args, **kwargs):
            call_count[0] += 1
            resp = MagicMock()
            resp.content = json.dumps({"1": f"answer-{call_count[0] - 1}"}, ensure_ascii=False)
            return resp

        llm = MagicMock()
        llm.invoke = multi_resp
        filler = SurveyFiller(vs, llm=llm)

        progress = []
        def cb(done, total):
            progress.append((done, total))
        results = filler.fill(fields, progress_callback=cb)
        assert len(results) == len(fields)
        assert len(progress) >= 1
        assert progress[-1][0] > 0
        # Verify each field got its own distinct answer
        answers = {r["answer"] for r in results}
        assert len(answers) == 10, f"Expected 10 distinct answers, got {len(answers)}"


class TestEdgeCases:
    def test_unsupported_file_type(self):
        filler = SurveyFiller(_mock_vector_store([]))
        with pytest.raises(ValueError):
            filler.analyze("dummy.pdf", "pdf")

    def test_parse_json_response(self):
        """Test _parse_json_response — direct JSON (new format)."""
        label, answer = _parse_json_response('{"label": "企业名称", "answer": "南通海一电子"}')
        assert label == "企业名称"
        assert answer == "南通海一电子"

    def test_parse_json_response_old_format(self):
        """Test _parse_json_response — old format {'1': 'answer'}."""
        label, answer = _parse_json_response('{"1": "A"}')
        assert label == ""
        assert answer == "A"

    def test_parse_json_response_empty(self):
        """Test _parse_json_response — empty JSON."""
        label, answer = _parse_json_response('{}')
        assert label == ""
        assert answer == ""

    def test_parse_json_response_fallback(self):
        """Fallback — returns raw text as answer, no label."""
        label, answer = _parse_json_response("Just some plain answer text")
        assert label == ""
        assert answer == "Just some plain answer text"

    def test_parse_json_code_fence(self):
        """Code-fenced JSON parsing."""
        raw = '```json\n{"label": "name", "answer": "Zhejiang"}\n```'
        label, answer = _parse_json_response(raw)
        assert label == "name"
        assert answer == "Zhejiang"
