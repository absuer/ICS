"""Tests for file_loader module."""
import os
import tempfile
import pytest
from modules.file_loader import FileLoader, detect_file_type, SUPPORTED_TYPES


class TestDetectFileType:
    def test_detects_pdf(self):
        assert detect_file_type("contract.pdf") == "pdf"

    def test_detects_docx(self):
        assert detect_file_type("report.docx") == "docx"

    def test_detects_txt(self):
        assert detect_file_type("notes.txt") == "txt"

    def test_detects_md(self):
        assert detect_file_type("README.md") == "markdown"

    def test_detects_csv(self):
        assert detect_file_type("data.csv") == "csv"

    def test_detects_xlsx_as_excel(self):
        assert detect_file_type("workbook.xlsx") == "excel"

    def test_detects_xls_as_excel(self):
        assert detect_file_type("legacy.xls") == "excel"

    def test_detects_html(self):
        assert detect_file_type("page.html") == "html"

    def test_detects_image_png(self):
        assert detect_file_type("photo.png") == "image"

    def test_detects_image_jpg(self):
        assert detect_file_type("scan.jpg") == "image"

    def test_detects_image_jpeg(self):
        assert detect_file_type("img.jpeg") == "image"

    def test_returns_none_for_unknown(self):
        assert detect_file_type("file.xyz") is None

    def test_case_insensitive(self):
        assert detect_file_type("FILE.PDF") == "pdf"


class TestFileLoader:
    def test_load_txt_file(self):
        content = "Hello, this is a test document.\nIt has multiple lines.\n第三行中文内容。"
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False, encoding="utf-8") as f:
            f.write(content)
            tmp_path = f.name

        try:
            loader = FileLoader()
            docs = loader.load_file(tmp_path)
            assert len(docs) > 0
            assert "Hello" in docs[0].page_content
            assert docs[0].metadata["source"] == os.path.basename(tmp_path)
            assert docs[0].metadata["file_type"] == "txt"
        finally:
            os.unlink(tmp_path)

    def test_load_csv_file(self):
        content = "name,age,city\nAlice,30,Beijing\nBob,25,Shanghai"
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False, encoding="utf-8") as f:
            f.write(content)
            tmp_path = f.name

        try:
            loader = FileLoader()
            docs = loader.load_file(tmp_path)
            assert len(docs) > 0
        finally:
            os.unlink(tmp_path)

    def test_load_xlsx_file(self):
        """Single-sheet .xlsx with headers — one Document per data row, empty rows skipped."""
        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "客户信息"
        ws.append(["姓名", "年龄", "城市"])
        ws.append(["张三", 28, "北京"])
        ws.append(["李四", 35, "上海"])
        ws.append([])  # empty row — should be skipped
        ws.append(["王五", 42, "广州"])

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f:
            tmp_path = f.name
        try:
            wb.save(tmp_path)
            wb.close()

            loader = FileLoader()
            docs = loader.load_file(tmp_path)

            assert len(docs) == 3  # empty row skipped
            assert "姓名: 张三" in docs[0].page_content
            assert "城市: 广州" in docs[2].page_content
            assert docs[1].metadata["sheet"] == "客户信息"
            assert docs[1].metadata["file_type"] == "excel"
            assert "row" in docs[0].metadata
        finally:
            os.unlink(tmp_path)

    def test_load_multi_sheet_xlsx(self):
        """Documents from different sheets carry correct sheet metadata."""
        import openpyxl

        wb = openpyxl.Workbook()
        ws1 = wb.active
        ws1.title = "产品"
        ws1.append(["编号", "名称"])
        ws1.append(["P001", "笔记本电脑"])

        ws2 = wb.create_sheet("价格")
        ws2.append(["编号", "价格"])
        ws2.append(["P001", 5999])

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f:
            tmp_path = f.name
        try:
            wb.save(tmp_path)
            wb.close()

            loader = FileLoader()
            docs = loader.load_file(tmp_path)

            sheets = {d.metadata["sheet"] for d in docs}
            assert sheets == {"产品", "价格"}
            assert any("笔记本电脑" in d.page_content for d in docs)
            assert any("5999" in d.page_content for d in docs)
        finally:
            os.unlink(tmp_path)

    def test_load_xls_file(self):
        """Legacy .xls file via xlrd — produces same Document format as .xlsx."""
        import xlwt

        wb = xlwt.Workbook(encoding="utf-8")
        ws = wb.add_sheet("Sheet1")
        # Write headers
        ws.write(0, 0, "姓名")
        ws.write(0, 1, "年龄")
        ws.write(0, 2, "城市")
        # Write data
        ws.write(1, 0, "张三")
        ws.write(1, 1, 28)
        ws.write(1, 2, "北京")
        ws.write(2, 0, "李四")
        ws.write(2, 1, 35)
        ws.write(2, 2, "上海")

        with tempfile.NamedTemporaryFile(suffix=".xls", delete=False) as f:
            tmp_path = f.name
        try:
            wb.save(tmp_path)

            loader = FileLoader()
            docs = loader.load_file(tmp_path)

            assert len(docs) == 2
            assert "姓名: 张三" in docs[0].page_content
            assert "年龄: 35" in docs[1].page_content
            assert docs[0].metadata["file_type"] == "excel"
            assert docs[0].metadata["sheet"] == "Sheet1"
            assert docs[0].metadata["row"] == 2  # 1-indexed row
        finally:
            os.unlink(tmp_path)

    def test_unsupported_file_type(self):
        loader = FileLoader()
        with pytest.raises(ValueError, match="Unsupported file type"):
            loader.load_file("test.xyz")
