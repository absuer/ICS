"""Test: Use local LLM (OpenAI-compatible) to generate a DOCX fill script.

Approach: Send the document structure + KB content to the LLM, let it
generate a Python script that fills the DOCX using python-docx, then
execute the script locally to produce a format-preserved filled document.

Usage:
  python tests/test_llm_fill_docx.py
"""
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import LLM_MODEL, LLM_API_KEY, LLM_BASE_URL
from langchain_openai import ChatOpenAI

# ── 1. File paths ─────────────────────────────────────────────────────────
BLANK_SURVEY = Path(__file__).parents[1] / "2_供应商调查表(1).docx"
KB_MD = Path(__file__).parents[1] / "公司基本信息.md"
SUPPLIER = "南通海一电子有限公司"

# ── 2. Extract document structure ─────────────────────────────────────────
from docx import Document
from docx.oxml.ns import qn

doc = Document(str(BLANK_SURVEY))

# Build detailed document structure with formatting info
paragraphs_info = []
for i, p in enumerate(doc.paragraphs):
    txt = p.text.strip()
    if txt:
        fmt = p.paragraph_format
        runs_info = []
        for r in p.runs:
            runs_info.append({
                "text": r.text,
                "bold": r.font.bold,
                "font_name": r.font.name,
                "font_size": str(r.font.size) if r.font.size else None,
            })
        paragraphs_info.append({
            "idx": i,
            "text": txt,
            "alignment": str(fmt.alignment) if fmt.alignment else None,
            "runs": runs_info,
        })

tables_info = []
for ti, t in enumerate(doc.tables):
    rows = []
    for ri, row in enumerate(t.rows):
        cells = []
        for ci, cell in enumerate(row.cells):
            cells.append({
                "col": ci,
                "text": cell.text.strip(),
                "paragraphs": [p.text.strip() for p in cell.paragraphs if p.text.strip()],
            })
        rows.append({"row": ri, "cells": cells})
    tables_info.append({
        "table_idx": ti,
        "nrows": len(t.rows),
        "ncols": len(t.columns),
        "rows": rows,
    })

doc_structure = json.dumps({
    "paragraphs": paragraphs_info,
    "tables": tables_info,
}, ensure_ascii=False, indent=2)

print(f"DOCX structure: {len(paragraphs_info)} paragraphs with content, {len(tables_info)} tables")
print(f"Structure JSON: {len(doc_structure)} chars")

# ── 3. Read KB content ───────────────────────────────────────────────────
kb_text = KB_MD.read_text(encoding="utf-8")

# ── 4. Build prompt: ask LLM to generate a fill script ────────────────────
system_prompt = """你是一个 Python 脚本生成助手。你的任务是根据文档结构和企业信息，生成一个 python-docx 脚本。

要求：
1. 生成完整的 Python 脚本，使用 python-docx 库
2. 脚本读取原始 DOCX，填写内容，另存为新文件
3. 填入的内容必须基于企业信息，不得编造
4. 填写时保留原格式（不要替换整格内容，而是在空位置插入答案）
5. 表格单元格有内容的不覆盖，只填空单元格
6. 调查表中有文字描述的地方（如段落中的空白处），根据上下文填入企业信息
7. 只输出 Python 代码，用 ```python 包裹，不要其他解释文字"""

user_prompt = f"""请根据以下文档结构和企业信息，编写一个 python-docx 脚本。

## 文档结构（调查表）

```json
{doc_structure}
```

## 企业基本信息

{kb_text}

## 重点填写说明

- 仅需填写 {SUPPLIER} 的信息
- 调查表第 1 部分（1.1-1.14）是"供应商基本信息"，填入 {SUPPLIER} 的对应内容
- 调查表第 3 部分是"质量体系认证"，填入已获得的认证
- 调查表第 5 部分是"生产（制造）情况"
- 调查表第 7 部分是"生产设备/检测设备"的表，填写主要生产设备信息
- 调查表第 8 部分是"过程控制"
- 调查表第 9 部分是"文件记录培训"
- 表格中空白单元格才填写

脚本输入：sys.argv[1] = 输入 DOCX 路径
脚本输出：sys.argv[2] = 输出 DOCX 路径

生成完整可运行的脚本。"""

print(f"\nPrompt to LLM: system={len(system_prompt)} chars, user={len(user_prompt)} chars")

# ── 5. Call LLM ───────────────────────────────────────────────────────────
print(f"\nCalling LLM: {LLM_MODEL} at {LLM_BASE_URL}")

llm = ChatOpenAI(
    model=LLM_MODEL,
    openai_api_key=LLM_API_KEY,
    openai_api_base=LLM_BASE_URL,
    temperature=0.1,
    max_tokens=16384,
    extra_body={"chat_template_kwargs": {"enable_thinking": False}},
)

messages = [
    {"role": "system", "content": system_prompt},
    {"role": "user", "content": user_prompt},
]

resp = llm.invoke(messages)
raw = resp.content.strip()

print(f"LLM response: {len(raw)} chars")

# ── 6. Extract Python code ───────────────────────────────────────────────
code_match = re.search(r"```python\n(.+?)\n```", raw, re.DOTALL)
if not code_match:
    code_match = re.search(r"```(.+?)```", raw, re.DOTALL)

if not code_match:
    print("❌ No Python code found in LLM response")
    print(f"Response preview:\n{raw[:2000]}")
    sys.exit(1)

script_code = code_match.group(1).strip()

# ── 7. Save script and run ───────────────────────────────────────────────
output_dir = Path(__file__).parents[1] / "data" / "filled"
output_dir.mkdir(parents=True, exist_ok=True)

script_path = output_dir / "_generated_fill_script.py"
output_path = output_dir / "llm_filled_survey.docx"

script_path.write_text(script_code, encoding="utf-8")
print(f"\nScript saved to: {script_path} ({len(script_code)} chars)")

print(f"\nExecuting fill script...")
result = subprocess.run(
    [sys.executable, str(script_path), str(BLANK_SURVEY), str(output_path)],
    capture_output=True, text=True, timeout=60,
)

print(f"Script stdout:\n{result.stdout[:2000] if result.stdout else '(empty)'}")
print(f"Script stderr:\n{result.stderr[:2000] if result.stderr else '(empty)'}")
print(f"Script exit code: {result.returncode}")

if result.returncode != 0:
    print(f"\n❌ Script failed. Try manual fix of: {script_path}")
    sys.exit(1)

# ── 8. Verify result ─────────────────────────────────────────────────────
if output_path.exists():
    print(f"\n✅ Filled DOCX saved to: {output_path} ({output_path.stat().st_size} bytes)")
    verify = Document(str(output_path))
    print(f"   Paragraphs: {len(verify.paragraphs)}, Tables: {len(verify.tables)}")
    print(f"\n--- Filled content preview ---")
    for p in verify.paragraphs:
        txt = p.text.strip()
        if txt and len(txt) > 3:
            print(f"  {txt[:100]}")
    for ti, t in enumerate(verify.tables):
        print(f"\n  Table {ti}:")
        for ri, row in enumerate(t.rows):
            cells = [c.text.strip()[:30] for c in row.cells]
            print(f"    row{ri}: {cells}")
else:
    print(f"\n❌ Output file not created")
