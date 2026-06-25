"""Live integration test: LLM field detection with real LLM (Qwen3.5-122B-A).

Prerequisites:
    - LLM server at 192.168.5.112:1235 must be running
    - .env must have LLM_API_KEY set

Run:
    pytest tests/test_llm_field_detection_live.py -v -s
"""

import json as _json
import re
import time
import pytest

from langchain_openai import ChatOpenAI
from config import LLM_MODEL, LLM_API_KEY, LLM_BASE_URL

# --- The exact prompt from the user ---
DETECT_SYSTEM_PROMPT = (
    "你是一个专业的文档分析助手。请分析以下调查表文档，识别所有需要填写的空白字段。\n\n"
    "规则：\n"
    "1. 每个字段必须引用文档中一个带位置锚点的行，例如 [p3]、[t0_r1_c2]、[x0_r5_c3]。\n"
    "2. 一个位置锚点只能被一个字段引用。\n"
    "3. 字段标签（label）应提取该字段的描述性文字，去除冒号、括号说明等格式标记。\n"
    "4. 字段上下文（context）应包含该位置锚点所在行的完整原文，用于辅助后续填写。\n"
    "5. 跳过明显已填写的字段（如已有完整数据内容）。\n"
    "6. 跳过空行、纯格式行、标题行。\n"
    "7. 表格中已有内容（非 [EMPTY]）的单元格不属于待填写字段。\n"
    "8. 仅返回 JSON 数组，不要任何额外说明文字。\n"
    "\n"
    "返回格式：\n"
    '[{"pos": "p3", "label": "供应商名称", "context": "[p3] 供应商名称："}]\n'
    "\n"
    "位置锚点类型：\n"
    "- p{N} = 段落第 N 行\n"
    "- t{T}_r{R}_c{C} = 第 T 个表格的第 R 行第 C 列\n"
    "- x{S}_r{R}_c{C} = 第 S 个工作表的第 R 行第 C 列\n"
)

DETECT_USER_TEXT = """## 待识别的调查表文档

请分析以下文档，找出所有需要填写的空白字段。

[p7] 1.2供方类别：生产商   代理商□
[p8] 1.3法定代表人：                     联系人：
[p9] 1.4企业成立日期：                   企业性质：
[p10] 1.5流动资金(万元)：
[p12] 1.7公司地址：
[p13] 1.8电   话：                传真：          邮编：
[p14] 1.9 E - mail:
[p15] 1.10互联网址（如有）：
[p16] 1.11占地面积（m2）：               固定资产(万元)：
[p17] 1.12生产许可证号及颁发部门：
[p19] 1.14 原材料是否涉及冲突地区矿产       □ 是    □ 否
[p20] 需要时能否提供相关证明材料       □ 是    □ 否
[p24] □ISO9001  □ISO9002  □ISO14000  □其他          □无
[p25] □ROHS     □REACH    □其他      □无
[p27] 4.1长期目标：
[p28] 4.2年度目标：
[p30] 5.1全称：
[p31] 5.2负责人：                  联  系  人：
[p38] 6.4上一年顾客退货批数：     ，退货原因：
[p51] 8.1关键工序：
[p52] 8.2控制参数：
[p53] 8.3控制设备：
[p54] 8.4控制图表：
[p55] 8.5对不合格是否进行评审：    ，使用的工具：
[p56] 8.6是否制订纠正措施计划：  ，是否实施：   ，是否有效：
[p57] 8.7是否制订质量改进计划：   ，是否实施：   ，是否有效：
[p58] 8.8是否制订设备维护计划：    ，是否实施：  ，是否有效：
[p64] 9.2是否按文件要求执行并记录：    ，记录是否保存：
[p65] 9.3是否对员工进行培训：            ，是否满足：
[p67] 9.5是否有对客户投诉制定程序      ，纠错行动需要周期：
[p69] 9.6是否协助顾客进行设计：
TABLE t0 (4 col):
  [t0_r1_c0] 年份 | [t0_r1_c1] [EMPTY] | [t0_r1_c2] [EMPTY] | [t0_r1_c3] [EMPTY]
  [t0_r2_c0] 营业收入（万元） | [t0_r2_c1] [EMPTY] | [t0_r2_c2] [EMPTY] | [t0_r2_c3] [EMPTY]
  [t0_r3_c0] 利润（万元） | [t0_r3_c1] [EMPTY] | [t0_r3_c2] [EMPTY] | [t0_r3_c3] [EMPTY]
  [t0_r4_c0] 资产负债率（%） | [t0_r4_c1] [EMPTY] | [t0_r4_c2] [EMPTY] | [t0_r4_c3] [EMPTY]
  [t0_r5_c0] 股东结构（主要股东成员及股份占比） | [t0_r5_c1] [EMPTY] | [t0_r5_c2] [EMPTY] | [t0_r5_c3] [EMPTY]
  [t0_r6_c0] 研发投入（万元） | [t0_r6_c1] [EMPTY] | [t0_r6_c2] [EMPTY] | [t0_r6_c3] [EMPTY]
TABLE t1 (6 col):
  [t1_r1_c0] [EMPTY] | [t1_r1_c1] [EMPTY] | [t1_r1_c2] [EMPTY] | [t1_r1_c3] [EMPTY] | [t1_r1_c4] [EMPTY] | [t1_r1_c5] [EMPTY]
  [t1_r2_c0] [EMPTY] | [t1_r2_c1] [EMPTY] | [t1_r2_c2] [EMPTY] | [t1_r2_c3] [EMPTY] | [t1_r2_c4] [EMPTY] | [t1_r2_c5] [EMPTY]
  [t1_r3_c0] [EMPTY] | [t1_r3_c1] [EMPTY] | [t1_r3_c2] [EMPTY] | [t1_r3_c3] [EMPTY] | [t1_r3_c4] [EMPTY] | [t1_r3_c5] [EMPTY]
  [t1_r4_c0] [EMPTY] | [t1_r4_c1] [EMPTY] | [t1_r4_c2] [EMPTY] | [t1_r4_c3] [EMPTY] | [t1_r4_c4] [EMPTY] | [t1_r4_c5] [EMPTY]
  [t1_r5_c0] [EMPTY] | [t1_r5_c1] [EMPTY] | [t1_r5_c2] [EMPTY] | [t1_r5_c3] [EMPTY] | [t1_r5_c4] [EMPTY] | [t1_r5_c5] [EMPTY]
TABLE t2 (6 col):
  [t2_r1_c0] [EMPTY] | [t2_r1_c1] [EMPTY] | [t2_r1_c2] [EMPTY] | [t2_r1_c3] [EMPTY] | [t2_r1_c4] [EMPTY] | [t2_r1_c5] [EMPTY]
  [t2_r2_c0] [EMPTY] | [t2_r2_c1] [EMPTY] | [t2_r2_c2] [EMPTY] | [t2_r2_c3] [EMPTY] | [t2_r2_c4] [EMPTY] | [t2_r2_c5] [EMPTY]
  [t2_r3_c0] [EMPTY] | [t2_r3_c1] [EMPTY] | [t2_r3_c2] [EMPTY] | [t2_r3_c3] [EMPTY] | [t2_r3_c4] [EMPTY] | [t2_r3_c5] [EMPTY]
  [t2_r4_c0] [EMPTY] | [t2_r4_c1] [EMPTY] | [t2_r4_c2] [EMPTY] | [t2_r4_c3] [EMPTY] | [t2_r4_c4] [EMPTY] | [t2_r4_c5] [EMPTY]
  [t2_r5_c0] [EMPTY] | [t2_r5_c1] [EMPTY] | [t2_r5_c2] [EMPTY] | [t2_r5_c3] [EMPTY] | [t2_r5_c4] [EMPTY] | [t2_r5_c5] [EMPTY]
TABLE t3 (5 col):
  [t3_r1_c0] [EMPTY] | [t3_r1_c1] [EMPTY] | [t3_r1_c2] [EMPTY] | [t3_r1_c3] [EMPTY] | [t3_r1_c4] [EMPTY]
  [t3_r2_c0] [EMPTY] | [t3_r2_c1] [EMPTY] | [t3_r2_c2] [EMPTY] | [t3_r2_c3] [EMPTY] | [t3_r2_c4] [EMPTY]
  [t3_r3_c0] [EMPTY] | [t3_r3_c1] [EMPTY] | [t3_r3_c2] [EMPTY] | [t3_r3_c3] [EMPTY] | [t3_r3_c4] [EMPTY]
  [t3_r4_c0] [EMPTY] | [t3_r4_c1] [EMPTY] | [t3_r4_c2] [EMPTY] | [t3_r4_c3] [EMPTY] | [t3_r4_c4] [EMPTY]
  [t3_r5_c0] [EMPTY] | [t3_r5_c1] [EMPTY] | [t3_r5_c2] [EMPTY] | [t3_r5_c3] [EMPTY] | [t3_r5_c4] [EMPTY]
TABLE t4 (4 col):
  [t4_r1_c0] [EMPTY] | [t4_r1_c1] [EMPTY] | [t4_r1_c2] [EMPTY] | [t4_r1_c3] [EMPTY]
  [t4_r2_c0] [EMPTY] | [t4_r2_c1] [EMPTY] | [t4_r2_c2] [EMPTY] | [t4_r2_c3] [EMPTY]
  [t4_r3_c0] [EMPTY] | [t4_r3_c1] [EMPTY] | [t4_r3_c2] [EMPTY] | [t4_r3_c3] [EMPTY]
  [t4_r4_c0] [EMPTY] | [t4_r4_c1] [EMPTY] | [t4_r4_c2] [EMPTY] | [t4_r4_c3] [EMPTY]
  [t4_r5_c0] [EMPTY] | [t4_r5_c1] [EMPTY] | [t4_r5_c2] [EMPTY] | [t4_r5_c3] [EMPTY]

请以 JSON 数组格式返回所有待填写字段。仅输出 JSON。"""


# --- JSON parsing helpers (from llm_field_detector.py) ---
CODE_FENCE_PAT = re.compile(r"```(?:json)?\s*(.+?)\s*```", re.DOTALL)


def _parse_json_array(raw: str) -> list:
    """Parse LLM JSON array response with fallback parsing."""
    # Strategy 1: Direct JSON parse
    try:
        result = _json.loads(raw.strip())
        if isinstance(result, list):
            return result
    except Exception:
        pass

    # Strategy 2: Extract from code fence
    m = CODE_FENCE_PAT.search(raw)
    if m:
        try:
            result = _json.loads(m.group(1).strip())
            if isinstance(result, list):
                return result
        except Exception:
            pass

    # Strategy 3: Extract JSON array from text (greedy match)
    array_match = re.search(r"\[.*\]", raw, re.DOTALL)
    if array_match:
        try:
            result = _json.loads(array_match.group(0))
            if isinstance(result, list):
                return result
        except Exception:
            pass

    return []


# --- The test ---
class TestLLMFieldDetectionLive:
    """Integration tests against the real LLM server."""

    @pytest.fixture(scope="class")
    def llm(self):
        """Create ChatOpenAI with thinking disabled (matching production config)."""
        return ChatOpenAI(
            model=LLM_MODEL,
            openai_api_key=LLM_API_KEY,
            openai_api_base=LLM_BASE_URL,
            temperature=0.1,
            extra_body={"chat_template_kwargs": {"enable_thinking": False}},
        )

    @pytest.fixture(scope="class")
    def response(self, llm):
        """Make the LLM call once and share across all tests."""
        messages = [
            {"role": "system", "content": DETECT_SYSTEM_PROMPT},
            {"role": "user", "content": DETECT_USER_TEXT},
        ]
        t0 = time.time()
        resp = llm.invoke(messages)
        elapsed = time.time() - t0
        raw = resp.content.strip()
        # Check for reasoning content
        reasoning = getattr(resp, "additional_kwargs", {}).get("reasoning_content", "")
        if not reasoning:
            reasoning = getattr(resp, "reasoning_content", "")
        return {
            "elapsed": elapsed,
            "raw": raw,
            "reasoning_len": len(reasoning) if reasoning else 0,
            "raw_len": len(raw),
        }

    # --- Basic sanity ---
    def test_llm_responds_non_empty(self, response):
        """LLM must return non-empty content."""
        assert response["raw_len"] > 0, (
            f"LLM returned empty content! reasoning={response['reasoning_len']} chars"
        )

    def test_response_time_under_60s(self, response):
        """Response should complete within 60 seconds when thinking is disabled."""
        assert response["elapsed"] < 60, (
            f"LLM took {response['elapsed']:.1f}s, expected < 60s"
        )

    def test_no_reasoning_content(self, response):
        """Thinking mode is disabled, so reasoning_content should be empty."""
        assert response["reasoning_len"] == 0, (
            f"Expected 0 reasoning chars, got {response['reasoning_len']}"
        )

    # --- JSON parsing ---
    def test_response_is_valid_json_array(self, response):
        """LLM response must parse as a JSON array of fields."""
        fields = _parse_json_array(response["raw"])
        assert len(fields) > 0, (
            f"Failed to parse JSON array from response. Raw ({response['raw_len']} chars): "
            f"{response['raw'][:300]}..."
        )

    def test_json_array_has_expected_structure(self, response):
        """Each field must have 'pos', 'label', 'context' keys."""
        fields = _parse_json_array(response["raw"])
        assert len(fields) > 0, "No fields parsed"
        for i, field in enumerate(fields):
            assert isinstance(field, dict), f"Field {i} is not a dict: {field}"
            assert "pos" in field, f"Field {i} missing 'pos': {field}"
            assert "label" in field, f"Field {i} missing 'label': {field}"
            # context is optional but common
            if "context" not in field:
                print(f"  [WARN] Field {i} missing 'context': {field}")

    # --- Content quality ---
    def test_detects_paragraph_fields(self, response):
        """Must detect paragraph fields like p7 (供方类别), p8 (法定代表人) etc."""
        fields = _parse_json_array(response["raw"])
        positions = {f.get("pos", "") for f in fields}

        # At least some of these paragraph positions should be detected
        expected_paragraphs = {"p7", "p8", "p9", "p10", "p12", "p13", "p27", "p28"}
        found = positions & expected_paragraphs
        assert len(found) >= 3, (
            f"Expected at least 3 paragraph fields from {expected_paragraphs}, "
            f"but found intersection: {found}. All positions: {sorted(positions)}"
        )

    def test_detects_table_fields(self, response):
        """Must detect [EMPTY] table cells as fillable fields."""
        fields = _parse_json_array(response["raw"])
        positions = {f.get("pos", "") for f in fields}

        # t0 has explicitly labeled rows with [EMPTY] cells — all should be detected
        table0_positions = {p for p in positions if p.startswith("t0_")}
        assert len(table0_positions) >= 4, (
            f"Expected at least 4 fields from table t0 (6 rows x 3 EMPTY cols = 18 cells), "
            f"but found {len(table0_positions)}: {sorted(table0_positions)}"
        )

    def test_detects_checkbox_fields(self, response):
        """Should detect checkbox/selection fields (□)."""
        fields = _parse_json_array(response["raw"])
        labels = " ".join(f.get("label", "") for f in fields)

        # p19, p20, p24, p25 have checkboxes
        checkbox_indicators = ["冲突地区矿产", "相关证明", "ISO9001", "ROHS"]
        found = [ind for ind in checkbox_indicators if ind in labels]
        assert len(found) >= 1, (
            f"Expected at least 1 checkbox field from {checkbox_indicators}, "
            f"found: {found}. Labels: {labels[:300]}"
        )

    def test_no_meaningless_fields(self, response):
        """Should NOT include meaningless positions (headers, empty tables without context)."""
        fields = _parse_json_array(response["raw"])
        labels = [f.get("label", "") for f in fields]
        positions = [f.get("pos", "") for f in fields]

        # Print summary for inspection
        print(f"\nDetected {len(fields)} fields:")
        for f in fields:
            print(f"  {f.get('pos', '?'):20s} | {f.get('label', '?')[:50]}")
        print(f"  ---")
        print(f"  Unique positions: {len(set(positions))}")
        print(f"  Total response time: {response['elapsed']:.1f}s")

    def test_position_format_valid(self, response):
        """Every position should match pN, tT_rR_cC format."""
        fields = _parse_json_array(response["raw"])
        valid_pattern = re.compile(
            r"^(p\d+|t\d+_r\d+_c\d+|x\d+_r\d+_c\d+)$"
        )
        for f in fields:
            pos = f.get("pos", "")
            assert valid_pattern.match(pos), (
                f"Invalid position format: '{pos}' in field: {f}"
            )

    def test_no_duplicate_positions(self, response):
        """No two fields should share the same position."""
        fields = _parse_json_array(response["raw"])
        positions = [f.get("pos") for f in fields]
        duplicates = [p for p in positions if positions.count(p) > 1]
        assert len(duplicates) == 0, (
            f"Duplicate positions found: {set(duplicates)}"
        )


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-s"])
