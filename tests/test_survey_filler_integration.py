"""Integration test: Simulate a complete survey filling pipeline.

Covers the full flow with LLM-based field detection (mocked).
    1. Create a realistic supplier survey DOCX
    2. Populate a mock knowledge base with company information
    3. Run SurveyFiller with mocked analyze (LLM-based field detection)
    4. Run SurveyFiller.fill() -> capture the LLM prompt and response
    5. Run SurveyFiller.generate() -> verify the filled document
"""
import json
import os
import sys
import tempfile
from copy import deepcopy
from unittest.mock import MagicMock, patch

import pytest
from docx import Document as DocxDocument
from langchain_core.documents import Document

from modules.survey_filler import (
    SurveyFiller,
    FILL_SYSTEM_PROMPT,
    FIELD_FILL_USER_TEMPLATE,
    FILL_KB_TOP_K,
    _parse_json_response,
)


# ==========================================================================
# Fixtures: Company knowledge base
# ==========================================================================

@pytest.fixture
def company_knowledge_base():
    return [
        Document(
            page_content=(
                "公司基本信息：\n"
                "供应方名称：南通海一电子有限公司\n"
                "供应方代号：NT-HY-001\n"
                "统一社会信用代码：91320600MA1XXXXXX\n"
                "法定代表人：张伟\n"
                "成立日期：2010年6月15日\n"
                "注册资本：5000万元人民币\n"
                "企业类型：有限责任公司\n"
                "所属行业：电子元器件制造"
            ),
            metadata={"source": "公司基本信息.md"},
        ),
        Document(
            page_content=(
                "联系信息：\n"
                "联系人：李芳（采购部经理）\n"
                "联系电话：0513-85551234\n"
                "手机：13862812345\n"
                "传真：0513-85551235\n"
                "电子邮箱：lifang@nthaizi.com\n"
                "公司地址：江苏省南通市崇川区人民中路88号\n"
                "邮政编码：226001\n"
                "公司网址：www.nthaizi.com"
            ),
            metadata={"source": "联系信息.md"},
        ),
        Document(
            page_content=(
                "财务与经营信息：\n"
                "2024年营业收入：3.2亿元人民币\n"
                "2024年净利润：4850万元\n"
                "固定资产总额：1.5亿元\n"
                "职工总数：420人\n"
                "其中技术研发人员：85人\n"
                "质量管理人员：12人\n"
                "主要产品：铝电解电容器用电极箔、化成箔\n"
                "年产能：电极箔300万平方米、化成箔500万平方米\n"
                "主要客户：格力电器、美的集团、海尔集团"
            ),
            metadata={"source": "经营信息.md"},
        ),
        Document(
            page_content=(
                "质量体系与认证：\n"
                "已通过ISO 9001:2015质量管理体系认证（认证机构：SGS，有效期至2027年6月）\n"
                "已通过ISO 14001:2015环境管理体系认证\n"
                "已通过IATF 16949:2016汽车行业质量管理体系认证\n"
                "产品通过RoHS、REACH检测\n"
                "是否进行来料检验：是\n"
                "是否进行过程检验：是\n"
                "是否进行出库检验：是\n"
                "2024年产品合格率：99.7%\n"
                "上一年批次不合格率：0.15%\n"
                "拥有专利数量：28项（其中发明专利6项）\n"
                "退货原因：偶有外观不良，已建立改进措施"
            ),
            metadata={"source": "质量体系.md"},
        ),
    ]


# ==========================================================================
# Fixture: Supplier survey DOCX
# ==========================================================================

@pytest.fixture
def supplier_survey_docx_path():
    doc = DocxDocument()
    doc.add_paragraph("供应方调查表")
    doc.add_paragraph("")
    doc.add_paragraph("一、基本信息")
    doc.add_paragraph("供应方名称（全称及代号）：")
    doc.add_paragraph("统一社会信用代码：")
    doc.add_paragraph("法定代表人：")
    doc.add_paragraph("成立日期：")
    doc.add_paragraph("注册资本：")
    doc.add_paragraph("企业类型：")
    doc.add_paragraph("联系人：    电话：")
    doc.add_paragraph("手机：    传真：")
    doc.add_paragraph("电子邮箱：")
    doc.add_paragraph("公司地址：")
    doc.add_paragraph("公司网址：")
    doc.add_paragraph("二、经营信息")
    doc.add_paragraph("2.1 主要产品及产能：")
    doc.add_paragraph("2.2 上一年度营业收入（万元）：")
    doc.add_paragraph("2.3 固定资产（万元）：")
    doc.add_paragraph("2.4 职工总数：")
    doc.add_paragraph("2.5 技术研发人员数量：")
    doc.add_paragraph("2.6 主要客户：")
    doc.add_paragraph("三、质量信息")
    doc.add_paragraph("3.1 质量管理体系认证情况：")
    doc.add_paragraph("3.2 环境管理体系认证情况：")
    doc.add_paragraph("3.3 是否进行来料检验：")
    doc.add_paragraph("3.4 是否进行过程检验：")
    doc.add_paragraph("3.5 上一年产品合格率：")
    doc.add_paragraph("3.6 专利数量：")

    table = doc.add_table(rows=4, cols=5)
    table.style = "Table Grid"
    headers = ["评审项目", "评审内容", "满分", "得分", "评审意见"]
    for i, h in enumerate(headers):
        table.rows[0].cells[i].text = h
    for i, val in enumerate(["资质审查", "", "10", "", ""]):
        table.rows[1].cells[i].text = val
    for i, val in enumerate(["质量体系", "", "15", "", ""]):
        table.rows[2].cells[i].text = val
    for i, val in enumerate(["生产能力", "", "15", "", ""]):
        table.rows[3].cells[i].text = val

    doc.add_paragraph("")
    doc.add_paragraph("供应方（盖章）：                           日期：")

    tmp = tempfile.NamedTemporaryFile(suffix=".docx", delete=False)
    doc.save(tmp.name)
    return tmp.name


# ==========================================================================
# Helpers
# ==========================================================================

class CapturingMockLLM:
    def __init__(self, response_text: str):
        self.response_text = response_text
        self.captured_messages: list = []
        self.call_count = 0

    def invoke(self, messages):
        self.call_count += 1
        self.captured_messages.append(deepcopy(messages))
        resp = MagicMock()
        resp.content = self.response_text
        return resp


def _make_mock_fields():
    """Return realistic mock fields for the supplier survey."""
    return [
        {"type": "paragraph_colon", "label": "供应方名称", "para_idx": 3,
         "context": "[p3] 供应方名称（全称及代号）：", "pos": "p3"},
        {"type": "paragraph_colon", "label": "统一社会信用代码", "para_idx": 4,
         "context": "[p4] 统一社会信用代码：", "pos": "p4"},
        {"type": "paragraph_colon", "label": "法定代表人", "para_idx": 5,
         "context": "[p5] 法定代表人：", "pos": "p5"},
        {"type": "paragraph_colon", "label": "成立日期", "para_idx": 6,
         "context": "[p6] 成立日期：", "pos": "p6"},
        {"type": "paragraph_colon", "label": "注册资本", "para_idx": 7,
         "context": "[p7] 注册资本：", "pos": "p7"},
        {"type": "paragraph_colon", "label": "企业类型", "para_idx": 8,
         "context": "[p8] 企业类型：", "pos": "p8"},
        {"type": "paragraph_colon", "label": "联系人", "para_idx": 9,
         "context": "[p9] 联系人：    电话：", "pos": "p9"},
        {"type": "paragraph_colon", "label": "传真", "para_idx": 10,
         "context": "[p10] 手机：    传真：", "pos": "p10"},
        {"type": "paragraph_colon", "label": "电子邮箱", "para_idx": 11,
         "context": "[p11] 电子邮箱：", "pos": "p11"},
        {"type": "paragraph_colon", "label": "公司地址", "para_idx": 12,
         "context": "[p12] 公司地址：", "pos": "p12"},
        {"type": "paragraph_colon", "label": "公司网址", "para_idx": 13,
         "context": "[p13] 公司网址：", "pos": "p13"},
    ]


# ==========================================================================
# Test: Fill stage
# ==========================================================================

class TestSurveyFillIntegration:
    def test_fill_prompt_contains_fields_and_kb(self, supplier_survey_docx_path, company_knowledge_base):
        """Verify the LLM prompt includes field label and knowledge base content."""
        vs = MagicMock()
        vs.search.return_value = company_knowledge_base
        vs.count.return_value = len(company_knowledge_base)

        filler = SurveyFiller(vs)
        fields = _make_mock_fields()

        response = json.dumps({"1": "南通海一电子有限公司"}, ensure_ascii=False)
        capturing_llm = CapturingMockLLM(response)
        filler.llm = capturing_llm

        results = filler.fill(fields)

        assert capturing_llm.call_count >= 1
        first_call_msgs = capturing_llm.captured_messages[0]
        system_msg = first_call_msgs[0]["content"]
        user_msg = first_call_msgs[1]["content"]

        assert "文档填写助手" in system_msg
        assert "JSON" in system_msg
        assert "待填写字段" in user_msg
        assert "知识库" in user_msg or "knowledge base" in user_msg.lower()
        assert "南通海一电子" in user_msg

        assert len(results) == len(fields)

    def test_fill_prompt_with_empty_kb(self, supplier_survey_docx_path):
        """When KB is empty, the prompt should indicate so."""
        vs = MagicMock()
        vs.search.return_value = []
        vs.count.return_value = 0

        filler = SurveyFiller(vs)
        fields = _make_mock_fields()

        empty_json = json.dumps({str(i+1): "" for i in range(len(fields))})
        capturing_llm = CapturingMockLLM(empty_json)
        filler.llm = capturing_llm

        results = filler.fill(fields)

        user_msg = capturing_llm.captured_messages[0][1]["content"]
        assert "知识库为空" in user_msg or "empty" in user_msg.lower()

        for r in results:
            assert r.get("answer") == ""


# ==========================================================================
# Test: Generate stage
# ==========================================================================

class TestSurveyGenerateIntegration:
    def test_generated_docx_contains_answers(self, supplier_survey_docx_path, company_knowledge_base):
        """After fill+generate, the output DOCX should contain the filled answers."""
        vs = MagicMock()
        vs.search.return_value = company_knowledge_base
        vs.count.return_value = len(company_knowledge_base)

        filler = SurveyFiller(vs)
        fields = _make_mock_fields()

        filled_fields = []
        for f in fields:
            ff = dict(f)
            if "供应方名称" in f["label"]:
                ff["answer"] = "南通海一电子有限公司"
            elif "法定代表人" in f["label"]:
                ff["answer"] = "张伟"
            elif "公司地址" in f["label"]:
                ff["answer"] = "江苏省南通市崇川区"
            else:
                ff["answer"] = ""
            filled_fields.append(ff)

        out_path = filler.generate(supplier_survey_docx_path, "docx", filled_fields)

        try:
            out_doc = DocxDocument(out_path)
            full_text = "\n".join(p.text for p in out_doc.paragraphs)

            assert "南通海一电子有限公司" in full_text
            assert "张伟" in full_text
            assert "江苏省南通市崇川区" in full_text
        finally:
            if os.path.exists(out_path):
                os.unlink(out_path)


# ==========================================================================
# Test: process() E2E
# ==========================================================================

class TestSurveyProcessE2E:
    @patch("modules.survey_filler.LLMFieldDetector")
    @patch("modules.survey_filler.DocumentConverter")
    def test_process_full_pipeline(self, mock_conv_cls, mock_det_cls,
                                   supplier_survey_docx_path, company_knowledge_base):
        """Run the complete process() pipeline and verify output."""
        mock_det = MagicMock()
        mock_det.detect.return_value = _make_mock_fields()
        mock_det_cls.return_value = mock_det
        mock_conv = MagicMock()
        mock_conv_cls.return_value = mock_conv

        vs = MagicMock()
        vs.search.return_value = company_knowledge_base
        vs.count.return_value = len(company_knowledge_base)

        filler = SurveyFiller(vs)

        response = json.dumps({"1": "南通海一电子有限公司"}, ensure_ascii=False)
        capturing_llm = CapturingMockLLM(response)
        filler.llm = capturing_llm

        out_path = filler.process(supplier_survey_docx_path, "docx", supplier="南通海一电子有限公司")

        try:
            assert os.path.exists(out_path)
            out_doc = DocxDocument(out_path)
            full_text = "\n".join(p.text for p in out_doc.paragraphs)
            assert "南通海一电子有限公司" in full_text
        finally:
            if os.path.exists(out_path):
                os.unlink(out_path)


# ==========================================================================
# Test: Prompt structure
# ==========================================================================

class TestPromptStructure:
    def test_system_prompt_structure(self):
        assert "文档填写助手" in FILL_SYSTEM_PROMPT
        assert "知识库" in FILL_SYSTEM_PROMPT
        assert "JSON" in FILL_SYSTEM_PROMPT
        assert "不得编造" in FILL_SYSTEM_PROMPT

    def test_user_template_structure(self):
        assert "{fields_section}" in FIELD_FILL_USER_TEMPLATE
        assert "{kb_section}" in FIELD_FILL_USER_TEMPLATE

    def test_response_parsing_json(self):
        label, answer = _parse_json_response('{"label": "企业名称", "answer": "南通海一电子"}')
        assert label == "企业名称"
        assert answer == "南通海一电子"

    def test_response_parsing_code_fenced(self):
        raw = '```json\n{"label": "企业名称", "answer": "南通海一电子"}\n```'
        label, answer = _parse_json_response(raw)
        assert label == "企业名称"
        assert answer == "南通海一电子"

    def test_response_parsing_fallback(self):
        label, answer = _parse_json_response("南通海一电子有限公司")
        assert label == ""
        assert answer == "南通海一电子有限公司"

    def test_response_parsing_invalid(self):
        label, answer = _parse_json_response("{}")
        assert label == ""
        assert answer == ""


# ==========================================================================
# Cleanup
# ==========================================================================

@pytest.fixture(autouse=True)
def cleanup_docx(supplier_survey_docx_path):
    yield
    if os.path.exists(supplier_survey_docx_path):
        os.unlink(supplier_survey_docx_path)
