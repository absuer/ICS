"""Test: Use Claude API (files-api + code-execution) to fill a survey DOCX.

Claude reads the blank DOCX via files-api, then uses code-execution to
run a Python script (python-docx) that fills in the document, preserving
all original formatting. The result is base64-encoded and returned.

Usage:
  set ANTHROPIC_API_KEY=sk-ant-...
  pip install anthropic
  python tests/test_claude_fill_docx.py
"""
import base64
import json
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ── 1. File paths ─────────────────────────────────────────────────────────
BLANK_SURVEY = Path(__file__).parents[1] / "2_供应商调查表(1).docx"
KB_MD = Path(__file__).parents[1] / "公司基本信息.md"
SUPPLIER = "南通海一电子有限公司"

# ── 2. Read & encode blank survey ─────────────────────────────────────────
survey_bytes = BLANK_SURVEY.read_bytes()
survey_b64 = base64.standard_b64encode(survey_bytes).decode()

# ── 3. Read KB content ───────────────────────────────────────────────────
kb_text = KB_MD.read_text(encoding="utf-8")

# ── 4. Build a mapping of the DOCX structure for Claude ───────────────────
from docx import Document

doc = Document(str(BLANK_SURVEY))

paragraphs_info = []
for i, p in enumerate(doc.paragraphs):
    txt = p.text.strip()
    if txt:
        paragraphs_info.append({"idx": i, "text": txt})

tables_info = []
for ti, t in enumerate(doc.tables):
    rows = []
    for ri, row in enumerate(t.rows):
        cells = []
        for ci, cell in enumerate(row.cells):
            cells.append({"col": ci, "text": cell.text.strip()})
        rows.append({"row": ri, "cells": cells})
    tables_info.append({"table_idx": ti, "nrows": len(t.rows), "ncols": len(t.columns), "rows": rows})

doc_structure = json.dumps({"paragraphs": paragraphs_info, "tables": tables_info}, ensure_ascii=False, indent=2)
print(f"DOCX structure: {len(paragraphs_info)} paragraphs, {len(tables_info)} tables")
print(f"Structure JSON: {len(doc_structure)} chars")

# ── 5. Build the prompt that asks Claude to write+run a fill script ───────
#     The script uses python-docx (which we instruct Claude to pip install)
user_prompt = f"""你是一个文档填写助手。

请完成以下任务：
1. 分析附件中的空白供应商调查表 DOCX 文件结构
2. 根据下方企业信息，编写一个 Python 脚本使用 python-docx 填写该调查表
3. 在沙箱中执行该脚本，生成填写完成的 DOCX 文件
4. 将生成的 DOCX 文件以 base64 格式输出

## 填写规则

- 企业名称：{SUPPLIER}
- 填写内容必须严格基于下方"企业基本信息"，不得编造
- 如果某个字段在企业信息中找不到对应内容，则留空不填
- 保留原有的全部格式，只填写答案内容
- 表格中有空单元格才填写，已有内容不要覆盖
- 调查表中全部 4 家子公司都要填写表格，但企业基本信息部分只需填写 {SUPPLIER} 的信息

## 企业基本信息

{kb_text}

## 输出要求

脚本最后应输出 base64 编码的 DOCX 文件内容。"""

print(f"\nPrompt to Claude: ~{len(user_prompt)} chars")

# ── 6. Call Claude API ────────────────────────────────────────────────────
from anthropic import Anthropic

client = Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

print("\nCalling Claude API (this may take 1-3 minutes)...")

response = client.messages.create(
    model="claude-sonnet-4-20250514",
    max_tokens=64000,
    betas=[
        "code-execution-2025-08-25",
        "skills-2025-10-02",
        "files-api-2025-04-14",
    ],
    messages=[
        {
            "role": "user",
            "content": [
                {
                    "type": "file",
                    "source": {
                        "type": "base64",
                        "media_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        "data": survey_b64,
                    },
                },
                {"type": "text", "text": user_prompt},
            ],
        }
    ],
)

# ── 7. Extract results ───────────────────────────────────────────────────
print(f"\nStop reason: {response.stop_reason}")
print(f"Usage: {response.usage}")

# Look through response for base64 docx data
output_dir = Path(__file__).parents[1] / "data" / "filled"
output_dir.mkdir(parents=True, exist_ok=True)

output_path = output_dir / "claude_filled_survey.docx"

# Collect all text output for analysis
all_text = ""
base64_data = None

for block in response.content:
    if block.type == "text":
        all_text += block.text
        # Look for base64 data in text
        # python-docx files start with "UEsDBBQ..." or similar
        b64_match = re.search(
            r'(UEsDBBQ[A-Za-z0-9+/=]+={0,2})',
            block.text,
        )
        if b64_match:
            candidate = b64_match.group(1)
            # A valid DOCX base64 should be at least ~10KB
            if len(candidate) > 10000:
                base64_data = candidate
                print(f"Found base64 DOCX data in text block: {len(candidate)} chars")

    elif block.type == "tool_use":
        print(f"\nTool use: {block.name}")
        inp = block.input if hasattr(block, 'input') else {}
        if isinstance(inp, dict):
            for k, v in inp.items():
                if isinstance(v, str) and len(v) > 100:
                    preview = v[:200]
                    # Check for base64 docx
                    b64_match = re.search(r'(UEsDBBQ[A-Za-z0-9+/=]+={0,2})', v)
                    if b64_match and len(b64_match.group(1)) > 10000:
                        base64_data = b64_match.group(1)
                        print(f"  Found base64 DOCX in {k}: {len(base64_data)} chars")

# Save text response for inspection
text_path = output_dir / "claude_response.txt"
text_path.write_text(all_text, encoding="utf-8")
print(f"\nResponse text saved to: {text_path}")

# Save DOCX if found
if base64_data:
    try:
        filled_bytes = base64.standard_b64decode(base64_data)
        output_path.write_bytes(filled_bytes)
        print(f"\n✅ Filled DOCX saved to: {output_path} ({len(filled_bytes)} bytes)")

        # Verify it's a valid DOCX
        verify_doc = Document(str(output_path))
        print(f"   Verification: {len(verify_doc.paragraphs)} paragraphs, {len(verify_doc.tables)} tables")
        for p in verify_doc.paragraphs[:15]:
            if p.text.strip():
                print(f"   p: {p.text.strip()[:80]}")
    except Exception as e:
        print(f"\n❌ Failed to decode/save DOCX: {e}")
else:
    print(f"\n❌ No base64 DOCX data found in response")
    print(f"   Full response text (first 3000 chars):\n{all_text[:3000]}")
