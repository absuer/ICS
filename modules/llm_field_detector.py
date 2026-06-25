"""LLM-based field detector for survey documents.

Replaces regex-based field detection with a single LLM call that identifies
fillable fields from the unified anchored-text representation.
"""
import json as _json
import logging
import re
import time
from typing import List, Optional

from langchain_openai import ChatOpenAI

from config import (
    LLM_MODEL,
    LLM_API_KEY,
    LLM_BASE_URL,
    LLM_FIELD_DETECTION_TIMEOUT,
)

from .document_converter import DocumentText

logger = logging.getLogger("intelligent-cs.llm_field_detector")

# Prompt for LLM field detection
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

DETECT_USER_TEMPLATE = (
    "## 待识别的调查表文档\n\n"
    "请分析以下文档，找出所有需要填写的空白字段。\n\n"
    "{document_text}\n\n"
    "请以 JSON 数组格式返回所有待填写字段。仅输出 JSON。"
)

# Patterns for parsing LLM responses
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

    logger.warning("Failed to parse LLM field detection response: %s...", raw[:200])
    return []


class LLMFieldDetector:
    """Use LLM to identify fillable fields from a DocumentText."""

    def __init__(self, llm=None):
        """Initialize with an optional pre-configured LLM.

        Args:
            llm: A LangChain ChatOpenAI instance. If None, a default will be created.
        """
        self.llm = llm or ChatOpenAI(
            model=LLM_MODEL,
            openai_api_key=LLM_API_KEY,
            openai_api_base=LLM_BASE_URL,
            temperature=0.1,
            request_timeout=LLM_FIELD_DETECTION_TIMEOUT,
            max_retries=0,  # We handle retries ourselves
            max_tokens=16384,  # Large XLSX files can have 500+ fields needing 10k+ tokens
            extra_body={"chat_template_kwargs": {"enable_thinking": False}},
        )

    def detect(self, doc_text: DocumentText, file_type: str) -> List[dict]:
        """Identify fillable fields from the document text.

        Args:
            doc_text: DocumentText from DocumentConverter.
            file_type: Original file type (docx, xlsx, xls).

        Returns:
            List of field dicts in survey_filler format.
        """
        import time as _time
        _t_start = _time.time()

        full_text = doc_text.text
        position_map = doc_text.position_map

        logger.info(
            "detect: starting LLM field detection (text_len=%d, position_keys=%d, file_type=%s)",
            len(full_text), len(position_map), file_type,
        )

        messages = [
            {"role": "system", "content": DETECT_SYSTEM_PROMPT},
            {"role": "user", "content": DETECT_USER_TEMPLATE.format(
                document_text=full_text,
            )},
        ]

        total_chars = sum(len(m["content"]) for m in messages)
        logger.info(
            "detect: LLM request prepared (messages=%d, total_chars=%d, model=%s, base_url=%s, timeout=%s)",
            len(messages), total_chars,
            getattr(self.llm, 'model_name', '?'),
            getattr(self.llm, 'openai_api_base', '?'),
            getattr(self.llm, 'request_timeout', '?'),
        )
        # Log the system prompt (abbreviated) and user message (full)
        logger.info("detect: === SYSTEM PROMPT ===\n%s", messages[0]["content"])
        logger.info("detect: === USER MESSAGE (%d chars) ===\n%s",
                     len(messages[1]["content"]), messages[1]["content"])

        # Retry logic with backoff. On parse failure, the correction message
        # is appended only once so the messages list does not grow unboundedly.
        correction_appended = False
        last_error = None
        for attempt in range(3):
            _t_att = _time.time()
            logger.info("detect: attempt %d/3 — invoking LLM...", attempt + 1)
            try:
                resp = self.llm.invoke(messages)
                _t_resp = _time.time()
                raw = resp.content.strip()
                # Dump full response attributes for debugging empty content
                logger.info(
                    "detect: attempt %d — LLM responded in %.1fs (content=%d chars)",
                    attempt + 1, _t_resp - _t_att, len(raw),
                )
                # Log all AIMessage fields that might contain reasoning/content
                resp_dict = {
                    "content": raw[:300] if raw else "(EMPTY)",
                    "type": resp.type,
                }
                for attr in ("reasoning_content", "tool_calls", "usage_metadata",
                             "response_metadata", "additional_kwargs", "id"):
                    val = getattr(resp, attr, None)
                    if val:
                        resp_dict[attr] = str(val)[:500]
                logger.info("detect: full response dump: %s", resp_dict)
                if not raw:
                    logger.error(
                        "detect: EMPTY CONTENT! The model consumed all tokens on reasoning. "
                        "max_tokens=%s, consider increasing further.",
                        getattr(self.llm, 'max_tokens', '?'),
                    )
                parsed = _parse_json_array(raw)
                if parsed:
                    return self._validate_and_convert(parsed, position_map, file_type)

                logger.warning(
                    "LLM field detection returned empty/invalid JSON (attempt %d), raw: %s...",
                    attempt + 1, raw[:200],
                )
                if not correction_appended:
                    messages.append({
                        "role": "user",
                        "content": (
                            "上一个回复格式不正确。请严格只返回一个 JSON 数组，"
                            "每个元素包含 pos、label、context 三个字段。"
                            '例如：[{"pos": "p6", "label": "供应商名称", "context": "[p6] 供应商名称："}]'
                        ),
                    })
                    correction_appended = True

            except Exception as e:
                _t_fail = _time.time()
                last_error = e
                logger.error(
                    "LLM field detection error (attempt %d, elapsed=%.1fs): %s",
                    attempt + 1, _t_fail - _t_att, e,
                )
                if attempt < 2:
                    backoff = [1, 3][attempt]
                    time.sleep(backoff)

        if last_error:
            raise RuntimeError(f"LLM field detection failed after 3 attempts: {last_error}")
        return []

    def _validate_and_convert(
        self, raw_fields: list, position_map: dict, file_type: str
    ) -> List[dict]:
        """Validate LLM-returned positions and convert to survey_filler field format.

        Args:
            raw_fields: List of {"pos": ..., "label": ..., "context": ...} from LLM.
            position_map: DocumentText.position_map.
            file_type: Original file type.

        Returns:
            List of field dicts compatible with survey_filler.
        """
        valid_fields = []
        seen_positions = set()

        for item in raw_fields:
            if not isinstance(item, dict):
                continue

            pos = item.get("pos", "").strip()
            label = item.get("label", "").strip()
            context = item.get("context", "").strip()

            # Validate position exists in the document
            if not pos or pos not in position_map:
                logger.debug("LLM returned hallucinated position: %s, skipping", pos)
                continue

            # Deduplicate positions
            if pos in seen_positions:
                continue
            seen_positions.add(pos)

            # Get position metadata
            meta = position_map[pos]
            pos_type = meta.get("type", "")

            # Convert to survey_filler format
            field = self._build_field(pos, pos_type, meta, label, context, file_type)
            if field:
                valid_fields.append(field)

        logger.info(
            "LLM field detection: %d raw -> %d valid fields",
            len(raw_fields), len(valid_fields),
        )
        return valid_fields

    def _build_field(
        self, pos: str, pos_type: str, meta: dict,
        label: str, context: str, file_type: str,
    ) -> Optional[dict]:
        """Build a field dict from position metadata.

        Args:
            pos: Position key (e.g. "p6", "t0_r1_c2", "x0_r5_c3").
            pos_type: Type from position_map (paragraph, table_cell, xlsx_cell).
            meta: Position metadata from position_map.
            label: LLM-provided field label.
            context: LLM-provided field context.
            file_type: Original file type.

        Returns:
            Field dict or None if the position should be skipped.
        """
        if not label:
            label = meta.get("text", "")[:80]

        if pos_type == "paragraph":
            return {
                "type": "paragraph_colon",
                "label": label,
                "para_idx": meta.get("para_idx", 0),
                "context": context,
                "pos": pos,
            }

        elif pos_type == "table_cell":
            return {
                "type": "table_cell",
                "label": label,
                "tbl_idx": meta.get("tbl_idx", 0),
                "row": meta.get("row", 0),
                "col": meta.get("col", 0),
                "context": context,
                "pos": pos,
            }

        elif pos_type == "xlsx_cell":
            return {
                "type": "xlsx_cell",
                "label": label,
                "sheet": meta.get("sheet", ""),
                "row": meta.get("row", 0),
                "col": meta.get("col", 0),
                "context": context,
                "pos": pos,
            }

        else:
            # Table-level entries or sheets -- skip, they are containers not fields
            return None
