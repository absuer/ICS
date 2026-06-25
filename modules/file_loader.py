"""Multi-format file loader with automatic type detection and chunking."""
import os
import uuid
from typing import List, Optional
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from config import CHUNK_SIZE, CHUNK_OVERLAP, UPLOAD_DIR

SUPPORTED_TYPES = {
    "pdf": "PyPDFLoader",
    "docx": "Docx2txtLoader",
    "txt": "TextLoader",
    "csv": "CSVLoader",
    "excel": "ExcelLoader",
    "markdown": "UnstructuredMarkdownLoader",
    "html": "WebBaseLoader",
    "image": "OCRLoader",
}


def detect_file_type(file_path: str) -> Optional[str]:
    """Detect file type from extension. Returns None if unsupported."""
    ext = os.path.splitext(file_path)[1].lower()
    mapping = {
        ".pdf": "pdf",
        ".docx": "docx",
        ".txt": "txt",
        ".md": "markdown",
        ".csv": "csv",
        ".xlsx": "excel",
        ".xls": "excel",
        ".html": "html",
        ".htm": "html",
        ".png": "image",
        ".jpg": "image",
        ".jpeg": "image",
    }
    return mapping.get(ext)


class FileLoader:
    """Load and chunk files of various formats."""

    def __init__(self, chunk_size: int = CHUNK_SIZE, chunk_overlap: int = CHUNK_OVERLAP):
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            separators=["\n\n", "\n", "。", ".", " ", ""],
        )
        os.makedirs(UPLOAD_DIR, exist_ok=True)

    def load_file(self, file_path: str, original_name: str = None) -> List[Document]:
        """Load a file, auto-detect type, parse, and split into chunks."""
        file_type = detect_file_type(file_path)
        if file_type is None:
            raise ValueError(f"Unsupported file type: {file_path}")

        raw_docs = self._load_raw(file_path, file_type)
        chunks = self.text_splitter.split_documents(raw_docs)

        file_name = original_name or os.path.basename(file_path)
        upload_time = self._get_upload_time()
        for i, chunk in enumerate(chunks):
            chunk.metadata.update({
                "source": file_name,
                "file_type": file_type,
                "chunk_index": i,
                "upload_time": upload_time,
            })
        return chunks

    def _load_raw(self, file_path: str, file_type: str) -> List[Document]:
        """Dispatch to the appropriate loader based on file type."""
        if file_type == "pdf":
            from langchain_community.document_loaders import PyPDFLoader
            loader = PyPDFLoader(file_path)
            return loader.load()

        elif file_type == "docx":
            from langchain_community.document_loaders import Docx2txtLoader
            loader = Docx2txtLoader(file_path)
            return loader.load()

        elif file_type == "txt":
            from langchain_community.document_loaders import TextLoader
            loader = TextLoader(file_path, encoding="utf-8")
            return loader.load()

        elif file_type == "csv":
            return self._load_csv(file_path)

        elif file_type == "excel":
            return self._load_excel(file_path)

        elif file_type == "markdown":
            from langchain_community.document_loaders import UnstructuredMarkdownLoader
            loader = UnstructuredMarkdownLoader(file_path)
            return loader.load()

        elif file_type == "html":
            from langchain_community.document_loaders import WebBaseLoader
            loader = WebBaseLoader(f"file://{file_path}")
            return loader.load()

        elif file_type == "image":
            return self._ocr_image(file_path)

        raise ValueError(f"Unsupported file type: {file_type}")

    def _load_csv(self, file_path: str) -> List[Document]:
        """Load CSV with encoding auto-detection.

        Tries a chain of common encodings so Chinese CSV files (often GBK-
        encoded on Windows) load without manual re-encoding.
        """
        from langchain_community.document_loaders import CSVLoader

        # Ordered by likelihood: UTF-8 first, then Chinese encodings, then
        # latin-1 as a universal fallback that never throws.
        encodings = [
            "utf-8-sig",
            "utf-8",
            "gbk",
            "gb18030",
            "latin-1",   # last resort — never fails
        ]

        last_error = None
        for enc in encodings:
            try:
                loader = CSVLoader(
                    file_path,
                    encoding=enc,
                    # CSVLoader passes kwargs to csv.reader; use
                    # csv_kwargs via autodetect_encoding=False to
                    # prevent it from overriding our encoding guess.
                    autodetect_encoding=False,
                )
                docs = loader.load()
                if docs:
                    return docs
            except Exception as e:
                last_error = e
                continue

        raise RuntimeError(
            f"Failed to load CSV {file_path}. Last error: {last_error}"
        ) from last_error

    def _load_excel(self, file_path: str) -> List[Document]:
        """Load Excel file (.xlsx via openpyxl, .xls via xlrd).

        The first row is treated as column headers. Each subsequent data row
        becomes one Document. Empty rows are skipped. Multi-sheet workbooks
        are supported — sheet name and row index are stored in metadata.
        """
        ext = os.path.splitext(file_path)[1].lower()

        if ext == ".xls":
            return self._load_xls(file_path)
        else:
            return self._load_xlsx(file_path)

    def _load_xlsx(self, file_path: str) -> List[Document]:
        """Load .xlsx file using openpyxl."""
        try:
            import openpyxl
        except ImportError:
            raise ImportError(
                "openpyxl 未安装，无法读取 .xlsx 文件。请运行: pip install openpyxl"
            )

        docs: List[Document] = []
        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)

        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            headers = self._read_excel_headers(ws)

            for row_idx, row in enumerate(
                ws.iter_rows(min_row=2, values_only=True), start=2
            ):
                doc = self._row_to_document(row, headers, file_path, sheet_name, row_idx)
                if doc:
                    docs.append(doc)

        wb.close()
        return docs

    def _load_xls(self, file_path: str) -> List[Document]:
        """Load .xls file using xlrd."""
        try:
            import xlrd
        except ImportError:
            raise ImportError(
                "xlrd 未安装，无法读取 .xls 文件。请运行: pip install xlrd"
            )

        docs: List[Document] = []
        wb = xlrd.open_workbook(file_path)

        for sheet_name in wb.sheet_names():
            ws = wb.sheet_by_name(sheet_name)
            if ws.nrows == 0:
                continue

            # Read headers from row 0
            headers = [str(ws.cell_value(0, c)).strip() if ws.cell_value(0, c) != "" else ""
                       for c in range(ws.ncols)]

            for row_idx in range(1, ws.nrows):
                values = [ws.cell_value(row_idx, c) for c in range(ws.ncols)]
                doc = self._row_to_document(values, headers, file_path, sheet_name, row_idx + 1)
                if doc:
                    docs.append(doc)

        return docs

    @staticmethod
    def _read_excel_headers(ws) -> List[str]:
        """Read header row from an openpyxl worksheet."""
        headers: List[str] = []
        for cell in ws[1]:
            if cell.value is not None:
                headers.append(str(cell.value).strip())
            else:
                headers.append("")
        return headers

    def _row_to_document(
        self, values: list, headers: List[str],
        file_path: str, sheet_name: str, row_idx: int,
    ) -> Optional[Document]:
        """Convert a row of values to a Document, skipping empty rows."""
        if all(
            v is None
            or (isinstance(v, str) and not v.strip())
            or (isinstance(v, float) and v == 0.0 and not str(v).strip())
            for v in values
        ):
            # Check if truly empty (numeric 0 is valid data, not empty)
            if all(
                v is None
                or (isinstance(v, str) and not v.strip())
                for v in values
            ):
                return None

        parts: List[str] = []
        for col_idx, value in enumerate(values):
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            if col_idx < len(headers) and headers[col_idx]:
                parts.append(f"{headers[col_idx]}: {value}")
            else:
                parts.append(f"列{col_idx + 1}: {value}")

        if not parts:
            return None

        content = "\n".join(parts)
        return Document(
            page_content=content,
            metadata={
                "source": os.path.basename(file_path),
                "sheet": sheet_name,
                "row": row_idx,
            },
        )

    def _ocr_image(self, file_path: str) -> List[Document]:
        """Extract text from image using pytesseract OCR."""
        try:
            import pytesseract
            from PIL import Image
        except ImportError:
            raise ImportError("pytesseract and Pillow are required for image OCR. pip install pytesseract Pillow")

        img = Image.open(file_path)
        text = pytesseract.image_to_string(img, lang="chi_sim+eng")
        doc = Document(
            page_content=text,
            metadata={"source": os.path.basename(file_path), "page": 1}
        )
        return [doc]

    def save_upload(self, uploaded_file) -> str:
        """Save an uploaded file to data/uploads/ with a unique name."""
        safe_name = f"{uuid.uuid4().hex[:8]}_{uploaded_file.name}"
        dest_path = os.path.join(UPLOAD_DIR, safe_name)
        with open(dest_path, "wb") as f:
            f.write(uploaded_file.getbuffer())
        return dest_path

    @staticmethod
    def _get_upload_time() -> str:
        from datetime import datetime
        return datetime.now().strftime("%Y-%m-%d %H:%M")

