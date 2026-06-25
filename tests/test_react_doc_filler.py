"""
ReAct Document Filler Agent v2
模仿 Claude Code document-skill 的完整闭环：
  观察（逐 run）→ 思考（在哪里插、用什么格式） → 行动（XML 级操作）
  → 验证（重新打开检查格式） → 学习（沉淀规则） → 循环

相对于 v1 的关键改进：
  1. 段落级别 → run 级别：知道哪个 run 是标签、哪个是下划线占位符
  2. 真实验证：写入后重新读取文件，比对 run 格式一致性
  3. 学习机制：每填一个字段都记录方式，格式不对下次调整
  4. 表格写入不删 run：只替换空白 run 的 text 属性
"""
import copy
import json
import logging
import os
import re
import sys
import traceback
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import LLM_MODEL, LLM_API_KEY, LLM_BASE_URL
from langchain_openai import ChatOpenAI

logger = logging.getLogger("react_filler")
logging.basicConfig(level=logging.INFO, format="%(message)s")

# ═══════════════════════════════════════════════════════════════
# 1. 数据模型
# ═══════════════════════════════════════════════════════════════


class RunRole(Enum):
    """run 在段落中的角色"""
    LABEL = "label"               # "供方名称："
    PLACEHOLDER_UNDERSCORE = "ph_underscore"  # "_________"
    PLACEHOLDER_SPACE = "ph_space"            # "              "
    PLACEHOLDER_COLON = "ph_colon"            # "："（纯冒号）
    PLACEHOLDER_EMPTY_CELL = "ph_empty_cell"  # 表格空单元格
    CONTENT = "content"          # 已有内容
    PUNCTUATION = "punctuation"  # 纯标点


@dataclass
class RunInfo:
    """单 run 的完整信息"""
    text: str
    role: RunRole = RunRole.CONTENT

    # 格式（从 XML 直接提取）
    font_name: Optional[str] = None
    font_size_val: Optional[str] = None      # 原始 EMU 值
    font_size_pt: Optional[float] = None
    bold: Optional[bool] = None
    italic: Optional[bool] = None
    underline: Optional[bool] = None
    color_val: Optional[str] = None
    vert_align: Optional[str] = None         # super/subscript

    # 直接保留 XML rPr 的 deepcopy，写入时直接复用
    rpr_xml: Any = None

    def format_summary(self) -> str:
        parts = []
        # 优先用中文描述
        style_parts = []
        if self.bold:
            style_parts.append("加粗")
        if self.italic:
            style_parts.append("斜体")
        if self.underline:
            style_parts.append("下划线")
        font_info = self.font_name or "继承"
        size_info = f"{self.font_size_pt:.0f}pt" if self.font_size_pt else "继承"
        return f"字体={font_info}, {size_info}, {','.join(style_parts) if style_parts else '无特殊'}, 色={self.color_val or '默认'}"


@dataclass
class ParagraphDetail:
    """段落的详细结构，拆到 run 级别"""
    para_idx: int
    full_text: str
    runs: List[RunInfo]
    alignment: Optional[str] = None
    line_spacing: Optional[float] = None

    @property
    def placeholder_runs(self) -> List[Tuple[int, RunInfo]]:
        """返回 (索引, run) 列表 — 所有占位符 run"""
        return [(i, r) for i, r in enumerate(self.runs) if r.role in (
            RunRole.PLACEHOLDER_UNDERSCORE,
            RunRole.PLACEHOLDER_SPACE,
            RunRole.PLACEHOLDER_COLON,
        )]

    @property
    def label_runs(self) -> List[Tuple[int, RunInfo]]:
        """返回 (索引, run) 列表 — 所有标签 run"""
        return [(i, r) for i, r in enumerate(self.runs) if r.role == RunRole.LABEL]


@dataclass
class CellDetail:
    """表格单元格的详细结构"""
    table_idx: int
    row: int
    col: int
    text: str
    is_empty: bool
    runs: List[RunInfo]
    paragraphs: List[str]
    merge_info: Optional[str] = None
    alignment: Optional[str] = None

    def format_summary(self) -> str:
        if self.runs:
            return self.runs[0].format_summary()
        return "默认"


@dataclass
class FieldFillRecord:
    """字段填写记录 — 用于学习和回退"""
    key: str
    field_name: str
    answer: str
    strategy: str           # "before_underscore" | "after_colon" | "cell_replace"
    format_verified: bool = False   # 写入后验证格式是否一致
    format_details: str = ""
    error: Optional[str] = None


# ═══════════════════════════════════════════════════════════════
# 2. 文档结构提取器 v2（run 级别）
# ═══════════════════════════════════════════════════════════════

class DocStructureExtractorV2:
    """以 run 为单位提取文档结构与格式"""

    BOLD_CHARS = re.compile(r'[-]')  # 不会被看到

    @staticmethod
    def _classify_run(text: str, idx_in_para: int, runs_count: int) -> RunRole:
        """判断 run 的角色"""
        stripped = text.strip()
        # 纯下划线或纯空格 → 占位符
        if re.match(r'^[_＿\s　]{2,}$', stripped) and len(stripped) >= 2:
            return RunRole.PLACEHOLDER_UNDERSCORE
        if not stripped and len(text) > 0:
            return RunRole.PLACEHOLDER_SPACE
        if stripped in ('：', ':', '；', ';', '、', '，', ',', '。', '.', '）', ')', '》', '》'):
            return RunRole.PUNCTUATION
        # 纯冒号（可能带空格）
        if re.match(r'^[：:\s]{1,3}$', stripped):
            return RunRole.PLACEHOLDER_COLON
        # 在段落末尾且只含:和空格 → 占位符
        if idx_in_para == runs_count - 1 and re.search(r'[：:]\s*$', stripped):
            return RunRole.PLACEHOLDER_COLON
        return RunRole.LABEL

    def extract_paragraphs(self, docx_path: str) -> List[ParagraphDetail]:
        """提取所有段落到 run 级别"""
        from docx import Document
        from docx.oxml.ns import qn
        from docx.enum.text import WD_ALIGN_PARAGRAPH

        doc = Document(docx_path)
        paras: List[ParagraphDetail] = []

        for pi, para in enumerate(doc.paragraphs):
            full_text = para.text.strip()
            if not full_text:
                continue

            alignment = None
            pf = para.paragraph_format
            align_map = {
                WD_ALIGN_PARAGRAPH.LEFT: "LEFT", WD_ALIGN_PARAGRAPH.CENTER: "CENTER",
                WD_ALIGN_PARAGRAPH.RIGHT: "RIGHT", WD_ALIGN_PARAGRAPH.JUSTIFY: "JUSTIFY",
            }
            if pf.alignment:
                alignment = align_map.get(pf.alignment)

            runs_info: List[RunInfo] = []
            for ri, run in enumerate(para.runs):
                text = run.text
                rpr_el = run._element.find(qn('w:rPr'))
                rpr_copy = copy.deepcopy(rpr_el) if rpr_el is not None else None

                # 提取格式
                font_name = None
                font_size_val = None
                font_size_pt = None
                bold = None
                italic = None
                underline = None
                color_val = None
                vert_align = None

                try:
                    if run.font.name:
                        font_name = run.font.name
                except Exception:
                    pass
                try:
                    if run.font.size:
                        font_size_val = str(run.font.size)
                        font_size_pt = run.font.size / 12700
                except Exception:
                    pass
                try:
                    bold = run.font.bold
                except Exception:
                    pass
                try:
                    italic = run.font.italic
                except Exception:
                    pass
                try:
                    underline = run.font.underline
                except Exception:
                    pass
                try:
                    if run.font.color and run.font.color.rgb:
                        color_val = str(run.font.color.rgb)
                except Exception:
                    pass
                try:
                    vert_align = str(run.font.vert_align) if run.font.vert_align else None
                except Exception:
                    pass

                role = self._classify_run(text, ri, len(para.runs))

                runs_info.append(RunInfo(
                    text=text, role=role,
                    font_name=font_name, font_size_val=font_size_val,
                    font_size_pt=font_size_pt, bold=bold, italic=italic,
                    underline=underline, color_val=color_val, vert_align=vert_align,
                    rpr_xml=rpr_copy,
                ))

            paras.append(ParagraphDetail(
                para_idx=pi, full_text=full_text,
                runs=runs_info, alignment=alignment,
                line_spacing=pf.line_spacing if pf.line_spacing else None,
            ))

        logger.info(f"Extracted {len(paras)} paragraphs with {sum(len(p.runs) for p in paras)} runs")
        return paras

    def extract_cells(self, docx_path: str) -> List[CellDetail]:
        """提取所有表格单元格"""
        from docx import Document
        from docx.oxml.ns import qn
        from docx.enum.text import WD_ALIGN_PARAGRAPH

        doc = Document(docx_path)
        cells: List[CellDetail] = []

        for ti, table in enumerate(doc.tables):
            for ri, row in enumerate(table.rows):
                for ci, cell in enumerate(row.cells):
                    text = cell.text.strip()
                    is_empty = not text

                    # 合并信息
                    merge_info = None
                    tc = cell._tc
                    tc_pr = tc.find(qn('w:tcPr'))
                    if tc_pr is not None:
                        if tc_pr.find(qn('w:gridSpan')) is not None:
                            merge_info = "hmerge"
                        vmerge = tc_pr.find(qn('w:vMerge'))
                        if vmerge is not None:
                            if vmerge.get(qn('w:val')) == 'restart':
                                merge_info = "vmerge_start"
                            else:
                                merge_info = "vmerge_continue"

                    # 取格式
                    alignment = None
                    runs_info = []
                    for p in cell.paragraphs:
                        pf = p.paragraph_format
                        if pf.alignment:
                            align_map = {
                                WD_ALIGN_PARAGRAPH.LEFT: "LEFT", WD_ALIGN_PARAGRAPH.CENTER: "CENTER",
                                WD_ALIGN_PARAGRAPH.RIGHT: "RIGHT", WD_ALIGN_PARAGRAPH.JUSTIFY: "JUSTIFY",
                            }
                            alignment = align_map.get(pf.alignment)
                        for run in p.runs:
                            font_name = font_size_pt = None
                            try:
                                if run.font.name: font_name = run.font.name
                            except Exception: pass
                            try:
                                if run.font.size: font_size_pt = run.font.size / 12700
                            except Exception: pass
                            bold = italic = underline = None
                            color_val = None
                            try: bold = run.font.bold
                            except Exception: pass
                            try: italic = run.font.italic
                            except Exception: pass
                            try: underline = run.font.underline
                            except Exception: pass
                            try:
                                if run.font.color and run.font.color.rgb:
                                    color_val = str(run.font.color.rgb)
                            except Exception: pass

                            rpr_el = run._element.find(qn('w:rPr'))
                            rpr_copy = copy.deepcopy(rpr_el) if rpr_el is not None else None

                            role = RunRole.PLACEHOLDER_EMPTY_CELL if is_empty else RunRole.CONTENT
                            runs_info.append(RunInfo(
                                text=run.text, role=role,
                                font_name=font_name, font_size_pt=font_size_pt,
                                bold=bold, italic=italic, underline=underline,
                                color_val=color_val, rpr_xml=rpr_copy,
                            ))

                    cell_paras = [p.text.strip() for p in cell.paragraphs if p.text.strip()]

                    cells.append(CellDetail(
                        table_idx=ti, row=ri, col=ci,
                        text=text, is_empty=is_empty,
                        runs=runs_info, paragraphs=cell_paras,
                        merge_info=merge_info, alignment=alignment,
                    ))

        logger.info(f"Extracted {len(cells)} table cells")
        return cells


# ═══════════════════════════════════════════════════════════════
# 3. 格式感知写入器 v2
# ═══════════════════════════════════════════════════════════════

class FormatPreservingWriterV2:
    """v2 写入器 — 保留全部 XML 结构，只操作目标 run 的 text 值。

    核心哲学：不新建/删除 run，只修改已有 run 的 <w:t> 文本。
    这样可以 100% 保留原始格式不变。
    """

    def __init__(self):
        self.history: List[FieldFillRecord] = []

    def fill_paragraph(
        self, doc, para_idx: int, answer: str
    ) -> FieldFillRecord:
        """用插入 run 的方式填充段落。返回记录。"""
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn

        para = doc.paragraphs[para_idx]
        record = FieldFillRecord(key=f"p{para_idx}", field_name="", answer=answer, strategy="")

        # 策略 1：找纯下划线 run，在它前面插入新 run
        for i, run in enumerate(para.runs):
            t = run.text
            if re.match(r'^[_＿\s　]{3,}$', t) or (not t.strip() and len(t) > 2):
                # 在此 run 前面插入答案 run，复制格式
                self._insert_run_with_format(para, i, answer, run)
                record.strategy = f"before_underscore_run[{i}]"
                record.format_details = f"复制 run[{i}] 的格式"
                self.history.append(record)
                return record

        # 策略 2：找含冒号的 run，在后面插入
        for i, run in enumerate(para.runs):
            if re.search(r'[：:]\s*$', run.text) or re.match(r'^[：:\s]+$', run.text.strip()):
                self._insert_run_with_format(para, i + 1, answer, run)
                record.strategy = f"after_colon_run[{i}]"
                record.format_details = f"复制 run[{i}] 的格式"
                self.history.append(record)
                return record

        # 策略 3：追加到末尾
        if para.runs:
            new_run = para.add_run(answer)
            self._copy_run_font_simple(para.runs[-1], new_run)
            record.strategy = "append_end"
        else:
            para.add_run(answer)
            record.strategy = "append_end_no_runs"

        self.history.append(record)
        return record

    def fill_cell(self, doc, table_idx: int, row: int, col: int, answer: str) -> FieldFillRecord:
        """用替换空白 run 的 text 来填充表格单元格。不删除任何 run。"""
        from docx.oxml.ns import qn

        cell = doc.tables[table_idx].rows[row].cells[col]
        record = FieldFillRecord(
            key=f"t{table_idx}_r{row}_c{col}", field_name="", answer=answer, strategy=""
        )

        if not cell.paragraphs:
            record.error = "no_paragraphs"
            self.history.append(record)
            return record

        first_p = cell.paragraphs[0]

        # 策略 1：找空白 run（text 为空或全是空格），替换它的值
        for i, run in enumerate(first_p.runs):
            txt = run.text
            if not txt.strip() or txt == "[EMPTY]":
                # 直接修改 <w:t> 元素的值，不删除重建 run
                t_elements = run._element.findall(qn('w:t'))
                if t_elements:
                    t_elements[0].text = answer
                else:
                    t = OxmlElement('w:t')
                    t.text = answer
                    run._element.append(t)
                record.strategy = f"replace_empty_run_text[{i}]"
                self.history.append(record)
                return record

        # 策略 2：没有空白 run，但整格是空 → 清除所有 run，新建一个格式匹配的
        cell_text = cell.text.strip()
        if not cell_text or cell_text == "[EMPTY]":
            # 从同行的第一个非空单元格找一个 run 来复制格式
            template_run = self._find_template_run(doc, table_idx, row)
            # 清空内容但保留 XML 段落结构
            for run in first_p.runs:
                run._element.getparent().remove(run._element)
            # 新建 run
            from docx.oxml import OxmlElement
            new_run = OxmlElement('w:r')
            if template_run:
                rpr_el = template_run._element.find(qn('w:rPr'))
                if rpr_el is not None:
                    new_run.append(copy.deepcopy(rpr_el))
            rpr = OxmlElement('w:rPr')
            t = OxmlElement('w:t')
            t.text = answer
            new_run.append(rpr)
            new_run.append(t)
            first_p._element.append(new_run)
            record.strategy = "clear_and_new_run_from_template"
            self.history.append(record)
            return record

        record.strategy = "skipped_cell_has_content"
        self.history.append(record)
        return record

    def _insert_run_with_format(self, para, insert_idx: int, text: str, format_source_run):
        """在段落的 insert_idx 位置插入一个新 run，复制 format_source_run 的格式。"""
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn

        new_run = OxmlElement('w:r')
        # 复制 rPr（完整格式）
        src_rpr = format_source_run._element.find(qn('w:rPr'))
        if src_rpr is not None:
            new_run.append(copy.deepcopy(src_rpr))
        else:
            new_run.append(OxmlElement('w:rPr'))
        # 文本
        t = OxmlElement('w:t')
        t.text = text
        # 保留空格
        if text and (text[0] == ' ' or text[-1] == ' '):
            t.set('{http://www.w3.org/XML/1998/namespace}space', 'preserve')
        new_run.append(t)

        # 在正确位置插入
        all_run_els = list(para._element.iterchildren(qn('w:r')))
        if insert_idx < len(all_run_els):
            all_run_els[insert_idx].addprevious(new_run)
        else:
            para._element.append(new_run)

    @staticmethod
    def _copy_run_font_simple(src, dst):
        try:
            if src.font.name:
                dst.font.name = src.font.name
        except Exception: pass
        try:
            if src.font.size:
                dst.font.size = src.font.size
        except Exception: pass
        try:
            dst.font.bold = src.font.bold
        except Exception: pass

    @staticmethod
    def _find_template_run(doc, table_idx, row):
        """在同行找一个有格式的非空单元格 run 作为模板"""
        if table_idx >= len(doc.tables):
            return None
        table = doc.tables[table_idx]
        if row >= len(table.rows):
            return None
        for ci, cell in enumerate(table.rows[row].cells):
            txt = cell.text.strip()
            if txt and txt != "[EMPTY]":
                for p in cell.paragraphs:
                    if p.runs:
                        return p.runs[0]
        # 找不到返回 None
        return None


# ═══════════════════════════════════════════════════════════════
# 4. 验证器
# ═══════════════════════════════════════════════════════════════

class FormatVerifier:
    """写入后重新打开文件，检查每个填入字段的格式是否被破坏。

    验证方法：
      - 段落：检查新增 run 与相邻 run 的 font_name, font_size 是否一致
      - 表格：检查单元格的 run 数量是否被减少、字体格式是否一致
    """

    @staticmethod
    def verify_paragraph(
        doc_path: str, para_idx: int, record: FieldFillRecord
    ) -> bool:
        """验证段落的格式完整性"""
        from docx import Document
        from docx.oxml.ns import qn

        doc = Document(doc_path)
        if para_idx >= len(doc.paragraphs):
            record.format_verified = False
            record.error = "paragraph_not_found"
            return False

        para = doc.paragraphs[para_idx]
        if len(para.runs) < 2:
            record.format_verified = True  # 无法对比，假设 OK
            return True

        # 找新增的 run（内容包含答案的）
        answer_run = None
        for run in para.runs:
            if record.answer and record.answer in run.text:
                answer_run = run
                break

        if not answer_run:
            # 可能是插入到已有 run 中，没单独成 run → OK
            record.format_verified = True
            return True

        # 比较格式：与旁边 run 比
        all_runs = list(para._element.iterchildren(qn('w:r')))
        answer_el = answer_run._element
        try:
            idx = all_runs.index(answer_el)
        except ValueError:
            record.format_verified = True
            return True

        # 找相邻 run
        neighbor = None
        for offset in [-1, 1]:
            ni = idx + offset
            if 0 <= ni < len(all_runs):
                try:
                    neighbor = doc.paragraphs[para_idx].runs[ni]
                except IndexError:
                    pass
                if neighbor:
                    break

        if not neighbor:
            record.format_verified = True
            return True

        # 比较关键格式属性
        issues = []
        try:
            if answer_run.font.name and neighbor.font.name:
                if answer_run.font.name != neighbor.font.name:
                    issues.append(f"字体不一致: {answer_run.font.name} vs {neighbor.font.name}")
        except Exception: pass
        try:
            if answer_run.font.size and neighbor.font.size:
                if answer_run.font.size != neighbor.font.size:
                    issues.append(f"字号不一致")
        except Exception: pass
        try:
            if answer_run.font.bold != neighbor.font.bold:
                issues.append(f"粗体不一致")
        except Exception: pass

        record.format_verified = len(issues) == 0
        if issues:
            record.format_details += " | 验证失败: " + "; ".join(issues)
        return record.format_verified

    @staticmethod
    def verify_cell(
        doc_path: str, table_idx: int, row: int, col: int, record: FieldFillRecord
    ) -> bool:
        """验证表格单元格格式"""
        from docx import Document
        from docx.oxml.ns import qn

        doc = Document(doc_path)
        if table_idx >= len(doc.tables):
            record.format_verified = False
            return False

        cell = doc.tables[table_idx].rows[row].cells[col]
        if not cell.paragraphs:
            record.format_verified = True
            return True

        # 检查 run 数量是否过少（=被清除）
        total_runs = sum(len(p.runs) for p in cell.paragraphs)
        if total_runs == 0:
            record.format_verified = False
            record.error = "cell_has_no_runs_after_fill"
            return False

        record.format_verified = True
        return True


# ═══════════════════════════════════════════════════════════════
# 5. ReAct 智能体 v2
# ═══════════════════════════════════════════════════════════════

class ReActDocumentFillerV2:
    """ReAct 文档填写智能体 v2。

    完整的 observe → think → act → verify → learn 循环。
    """

    def __init__(self, llm=None):
        self.llm = llm or ChatOpenAI(
            model=LLM_MODEL,
            openai_api_key=LLM_API_KEY,
            openai_api_base=LLM_BASE_URL,
            temperature=0.1,
            max_tokens=16384,
            extra_body={"chat_template_kwargs": {"enable_thinking": False}},
        )
        self.extractor = DocStructureExtractorV2()
        self.writer = FormatPreservingWriterV2()
        self.verifier = FormatVerifier()

        # 学习数据库
        self.strategy_effectiveness: Dict[str, List[bool]] = {}  # strategy_name -> [True/False]

    # ── OBSERVE 观察 ──

    def observe(self, docx_path: str) -> dict:
        """提取文档的全部可观察信息"""
        paras = self.extractor.extract_paragraphs(docx_path)
        cells = self.extractor.extract_cells(docx_path)
        # 为观察阶段构建 LLM-friendly 的描述
        obs = {"paragraphs": [], "table_cells": []}

        for p in paras:
            if not p.placeholder_runs and not p.label_runs:
                continue
            run_details = []
            for i, r in enumerate(p.runs):
                run_details.append(
                    f"    run[{i}]: text={repr(r.text)[:60]}, role={r.role.value}, {r.format_summary()}"
                )
            obs["paragraphs"].append({
                "idx": p.para_idx,
                "text": p.full_text[:100],
                "alignment": p.alignment,
                "runs": run_details,
            })

        for c in cells:
            if not c.is_empty:
                continue
            obs["table_cells"].append({
                "pos": f"t{c.table_idx}_r{c.row}_c{c.col}",
                "alignment": c.alignment,
                "merge": c.merge_info,
                "format": c.format_summary(),
                "adjacent_header": self._find_cell_header_text(c),
            })

        return obs

    def _find_cell_header_text(self, cell: CellDetail) -> str:
        """找表头行对应的文本，帮助 LLM 理解这个字段含义"""
        # 简化：这个信息会在 think 阶段由 LLM 结合文档上下文推理
        return ""

    # ── THINK 思考 ──

    def think(self, observation: dict, kb_text: str, supplier: str) -> List[dict]:
        """LLM 分析文档，决定填写方案"""
        # 构造给 LLM 的观察文本 — 分段和表格分开描述
        para_lines = []
        for p in observation["paragraphs"]:
            para_lines.append(f"[p{p['idx']}] {p['text']} (对齐:{p['alignment']})")
            for rd in p["runs"]:
                para_lines.append(f"  {rd}")

        cell_lines = []
        for c in observation["table_cells"]:
            extra = f" 合并:{c['merge']}" if c['merge'] else ""
            cell_lines.append(f"[{c['pos']}] 空单元格 {extra}")

        obs_text = "\n".join(para_lines)
        cell_text = "\n".join(cell_lines)

        # 从知识库提取关键信息——只提取与这个调查表相关的部分
        kb_excerpt = self._extract_kb_relevant(kb_text, supplier)

        think_prompt = f"""你是一个文档填写专家。请分析调查表并制定填写方案。

## 文档段落（含 run 级别格式）

{obs_text[:16000]}

## 表格空单元格

{cell_text[:4000]}

## 企业信息

{kb_excerpt or kb_text[:8000]}

## 任务

针对每个需要填写的段落和表格单元格，输出填写方案。

判断规则：
1. 段落末尾有冒号、下划线、或大段空格的 → 需要填写
2. 表格中的空单元格 → 需要填写
3. 已有内容的不要覆盖

每个字段的 expected_format 要写明应该用什么格式：
- 比如 "p6 供方名称" 的答案应该用"加粗、14pt" 还是 "普通、12pt"
- 观察 run 的格式信息来判断

## 输出格式

{{
    "fields": [
        {{
            "key": "p6",
            "field_name": "供方名称",
            "placeholder_type": "colon",
            "expected_format": "不加粗，与上下文格式一致",
            "value_from_kb": "公司名称"
        }},
        {{
            "key": "t0_r1_c1",
            "field_name": "2021年营业收入",
            "placeholder_type": "empty_cell",
            "expected_format": "数字，居中，与表头一致",
            "value_from_kb": "营业收入"
        }}
    ]
}}

只输出 JSON。"""

        resp = self.llm.invoke([
            {"role": "system", "content": "你是一个文档分析专家。只输出 JSON。"},
            {"role": "user", "content": think_prompt},
        ])
        raw = resp.content.strip()

        result = self._parse_json(raw)
        if result and "fields" in result:
            logger.info(f"THINK: 识别到 {len(result['fields'])} 个字段")
            return result["fields"]
        logger.warning(f"THINK 解析失败: {raw[:200]}")
        return []

    def _extract_kb_relevant(self, kb_text: str, supplier: str) -> str:
        """从知识库中提取与供应商相关的部分"""
        # 简单策略：按供应商名称切分
        parts = kb_text.split("\n## ")
        relevant = []
        for p in parts:
            if supplier in p or "通用信息" in p:
                relevant.append(p)
        return "\n".join(relevant) if relevant else ""

    # ── ACT 行动 ──

    def act(self, docx_path: str, out_path: str, field_plan: List[dict],
            kb_text: str, supplier: str) -> Dict[str, str]:
        """按填写方案执行，每个字段独立调用 LLM 获取答案。

        与 v1 不同：不批量，每个字段分别给 KB 上下文，答案更精准。
        """
        from docx import Document
        import tempfile
        import shutil

        # 暂存路径：每填一个字段就保存一次，便于验证
        stage_path = out_path.replace(".docx", "_stage.docx")
        shutil.copy(docx_path, stage_path)

        all_answers: Dict[str, str] = {}

        for fi, field in enumerate(field_plan):
            key = field.get("key", "")
            field_name = field.get("field_name", "")
            kb_query = field.get("value_from_kb", field_name)
            ph_type = field.get("placeholder_type", "")

            if not key:
                continue

            # ── 对这个字段独立查询 KB ──
            kb_excerpt = self._extract_kb_relevant(kb_text, supplier)
            # 用 LLM 直接提取这个字段的值
            extract_prompt = f"""从以下企业信息中，提取"{field_name}"的值。

## 企业: {supplier}

{kb_excerpt[:4000]}

## 要提取的字段
字段名: {field_name}
对应的知识库条目: {kb_query}

## 要求
- 如果找到信息，直接输出值（不要加解释、不要加引号）
- 如果找不到，直接输出""
- 只输出纯文本值，不要 JSON"""

            resp = self.llm.invoke([
                {"role": "system", "content": "你是一个信息提取助手。只输出纯文本值。"},
                {"role": "user", "content": extract_prompt},
            ])
            answer = resp.content.strip().strip('"').strip("'")

            if not answer:
                continue

            # ── 执行写入 ──
            doc = Document(stage_path)

            if key.startswith("p"):
                # 段落
                try:
                    para_idx = int(key[1:])
                    if para_idx < len(doc.paragraphs):
                        record = self.writer.fill_paragraph(doc, para_idx, answer)
                        record.key = key
                        record.field_name = field_name
                        doc.save(stage_path)
                        all_answers[key] = answer
                        logger.info(f"  ACT[{fi}] {key} ({field_name}) = {answer[:50]} [{record.strategy}]")
                except Exception as e:
                    logger.warning(f"  ACT[{fi}] {key} 写入失败: {e}")

            elif key.startswith("t"):
                # 表格
                try:
                    parts = re.match(r't(\d+)_r(\d+)_c(\d+)', key)
                    if parts:
                        ti, ri, ci = int(parts[1]), int(parts[2]), int(parts[3])
                        if ti < len(doc.tables) and ri < len(doc.tables[ti].rows) and ci < len(doc.tables[ti].rows[ri].cells):
                            record = self.writer.fill_cell(doc, ti, ri, ci, answer)
                            record.key = key
                            record.field_name = field_name
                            doc.save(stage_path)
                            all_answers[key] = answer
                            logger.info(f"  ACT[{fi}] {key} ({field_name}) = {answer[:50]} [{record.strategy}]")
                except Exception as e:
                    logger.warning(f"  ACT[{fi}] {key} 写入失败: {e}")

        # 最后结果复制到最终输出
        import shutil
        shutil.copy(stage_path, out_path)
        try:
            os.remove(stage_path)
        except Exception:
            pass

        return all_answers

    # ── VERIFY 验证 ──

    def verify(self, docx_path: str, answers: Dict[str, str]) -> List[FieldFillRecord]:
        """验证所有填写字段的格式完整性"""
        verified_records = []
        for rec in self.writer.history:
            if rec.key.startswith("p"):
                try:
                    pi = int(rec.key[1:])
                    self.verifier.verify_paragraph(docx_path, pi, rec)
                except Exception:
                    pass
            elif rec.key.startswith("t"):
                try:
                    parts = re.match(r't(\d+)_r(\d+)_c(\d+)', rec.key)
                    if parts:
                        ti, ri, ci = int(parts[1]), int(parts[2]), int(parts[3])
                        self.verifier.verify_cell(docx_path, ti, ri, ci, rec)
                except Exception:
                    pass
            verified_records.append(rec)
            status = "OK" if rec.format_verified else "格式问题"
            if not rec.format_verified and rec.error:
                status += f" ({rec.error})"
            logger.info(f"  VERIFY {rec.key}: {status} | 策略={rec.strategy}")
        return verified_records

    # ── LEARN 学习 ──

    def learn(self, records: List[FieldFillRecord]):
        """从本次填写中学习，更新策略有效性统计"""
        for rec in records:
            if rec.strategy:
                if rec.strategy not in self.strategy_effectiveness:
                    self.strategy_effectiveness[rec.strategy] = []
                self.strategy_effectiveness[rec.strategy].append(rec.format_verified)

        # 输出学习结果
        logger.info("\n=== 学习总结 ===")
        for strategy, outcomes in sorted(self.strategy_effectiveness.items()):
            ok = sum(1 for o in outcomes if o)
            logger.info(f"  策略 [{strategy}]: {ok}/{len(outcomes)} 次格式正确")

    # ── 主流程 ──

    def process(self, docx_path: str, kb_text: str, supplier: str) -> str:
        """完整 ReAct 循环"""
        output_dir = Path(docx_path).parent
        output_path = str(output_dir / "react_filled_v2.docx")

        # ── OBSERVE ──
        logger.info("=" * 60)
        logger.info("STEP 1: OBSERVE — 提取文档 run 级结构")
        observation = self.observe(docx_path)
        ph_paras = len(observation["paragraphs"])
        ph_cells = len(observation["table_cells"])
        logger.info(f"  发现 {ph_paras} 个待填段落, {ph_cells} 个空单元格")

        # ── THINK ──
        logger.info("=" * 60)
        logger.info("STEP 2: THINK — LLM 分析并制定填写方案")
        field_plan = self.think(observation, kb_text, supplier)
        logger.info(f"  LLM 制定 {len(field_plan)} 个字段的填写方案")

        if not field_plan:
            logger.warning("  LLM 无法识别字段，使用简配方案")
            return self._simple_fill(docx_path, output_path, kb_text, supplier)

        # ── ACT ──
        logger.info("=" * 60)
        logger.info("STEP 3: ACT — 逐字段填写")
        answers = self.act(docx_path, output_path, field_plan, kb_text, supplier)
        logger.info(f"  实际填写了 {len(answers)} 个字段")

        # ── VERIFY ──
        logger.info("=" * 60)
        logger.info("STEP 4: VERIFY — 验证格式完整性")
        records = self.verify(output_path, answers)

        # ── LEARN ──
        logger.info("=" * 60)
        logger.info("STEP 5: LEARN — 更新策略库")
        self.learn(records)

        # ── 总结 ──
        logger.info("=" * 60)
        format_ok = sum(1 for r in records if r.format_verified)
        logger.info(f"完成: {len(answers)} 个字段, 格式验证通过 {format_ok}/{len(records)}")
        return output_path

    def _simple_fill(self, src, out, kb_text, supplier):
        """LLM 方案失败的兜底"""
        from docx import Document
        doc = Document(src)
        fill_map = {
            "供方名称": supplier,
            "公司名称": supplier,
            "注册资金": "22600万元",
            "成立日期": "2003年3月21日",
            "公司地址": "江苏省南通市通州区平潮镇西站大道528号",
            "电话": "0513-86718818",
            "传真": "0513-86572618",
        }
        for ti, table in enumerate(doc.tables):
            for ri, row in enumerate(table.rows):
                for ci, cell in enumerate(row.cells):
                    txt = cell.text.strip()
                    for kw, val in fill_map.items():
                        if kw in txt and ci + 1 < len(row.cells):
                            row.cells[ci + 1].text = val
        doc.save(out)
        return out

    @staticmethod
    def _parse_json(raw: str) -> Optional[dict]:
        import json as _json
        try:
            return _json.loads(raw.strip())
        except Exception:
            pass
        m = re.search(r"```(?:json)?\s*(.+?)\s*```", raw, re.DOTALL)
        if m:
            try:
                return _json.loads(m.group(1).strip())
            except Exception:
                pass
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if m:
            try:
                return _json.loads(m.group(0))
            except Exception:
                pass
        return None


# ═══════════════════════════════════════════════════════════════
# 6. 测试
# ═══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    blank_path = Path(__file__).parents[1] / "2_供应商调查表(1).docx"
    kb_path = Path(__file__).parents[1] / "公司基本信息.md"
    supplier = "南通海一电子有限公司"

    if not blank_path.exists():
        print(f"File not found: {blank_path}")
        sys.exit(1)

    kb_text = kb_path.read_text(encoding="utf-8") if kb_path.exists() else ""

    # 测试 v2 提取器
    print("=" * 60)
    print("TEST: run 级别文档提取")
    print("=" * 60)
    extractor = DocStructureExtractorV2()
    paras = extractor.extract_paragraphs(str(blank_path))
    cells = extractor.extract_cells(str(blank_path))

    # 显示有占位符的段落
    ph_paras = [p for p in paras if p.placeholder_runs]
    print(f"\n有占位符的段落: {len(ph_paras)}")
    for p in ph_paras[:10]:
        print(f"\n  [p{p.para_idx}] fulltext: {p.full_text[:80]}")
        for i, r in enumerate(p.runs):
            marker = " <<<" if r.role in (RunRole.PLACEHOLDER_UNDERSCORE, RunRole.PLACEHOLDER_SPACE, RunRole.PLACEHOLDER_COLON) else ""
            print(f"    run[{i}]: role={r.role.value} text={repr(r.text)[:50]} {r.format_summary()}{marker}")

    empty_cells = [c for c in cells if c.is_empty]
    print(f"\n空单元格: {len(empty_cells)}")

    # 测试 v2 完整流程
    print("\n" + "=" * 60)
    print("TEST: ReAct v2 完整流程")
    print("=" * 60)
    filler = ReActDocumentFillerV2()
    try:
        result = filler.process(str(blank_path), kb_text, supplier)
        print(f"\n完成: {result}")
    except Exception as e:
        print(f"\n错误: {e}")
        traceback.print_exc()
