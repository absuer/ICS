"""Test file upload flow: FileLoader → VectorStoreManager (remote ChromaDB)."""
import os
import tempfile
import pytest
from modules.file_loader import FileLoader
from modules.vector_store import VectorStoreManager


TEST_COLLECTION = "test_upload_tmp"  # Auto-created & cleaned up


@pytest.fixture(autouse=True)
def cleanup_collection():
    """Ensure the test collection is cleaned up after each test."""
    vs = VectorStoreManager(collection_name=TEST_COLLECTION)
    vs.clear()
    try:
        vs.delete_collection(TEST_COLLECTION)
    except Exception:
        pass
    yield
    vs.clear()
    try:
        vs.delete_collection(TEST_COLLECTION)
    except Exception:
        pass


def create_temp_file(content: str, suffix: str = ".txt") -> str:
    """Helper: create a temp file and return its path."""
    tmp = tempfile.NamedTemporaryFile(mode="w", suffix=suffix, delete=False, encoding="utf-8")
    tmp.write(content)
    path = tmp.name
    tmp.close()
    return path


class TestUploadFlow:

    def test_upload_txt_file(self):
        """Upload a .txt file → load chunks → add to remote ChromaDB → search."""
        content = """退货政策：
        1. 客户可在购买后7天内申请退货。
        2. 商品需保持完好，不影响二次销售。
        3. 退货时需提供购买凭证或电子订单号。"""
        file_path = create_temp_file(content, ".txt")

        try:
            # Step 1: Load and chunk
            loader = FileLoader()
            docs = loader.load_file(file_path)
            assert len(docs) > 0, "Should split into at least one chunk"
            assert "退货" in docs[0].page_content
            assert docs[0].metadata["source"] == os.path.basename(file_path)
            assert docs[0].metadata["file_type"] == "txt"

            # Step 2: Add to remote ChromaDB
            store = VectorStoreManager(collection_name=TEST_COLLECTION)
            store.add_documents(docs)
            assert store.count() > 0, "Documents should exist in remote store"

            # Step 3: Search and verify
            results = store.search("退货政策", k=2)
            assert len(results) > 0
            assert any("退货" in doc.page_content for doc in results)

            # Step 4: Verify source file tracking
            sources = store.get_source_files()
            assert os.path.basename(file_path) in sources

        finally:
            os.unlink(file_path)

    def test_upload_csv_file(self):
        """Upload a .csv file and verify it's searchable."""
        content = "name,age,city\nAlice,30,Beijing\nBob,25,Shanghai\nCharlie,35,Shenzhen"
        file_path = create_temp_file(content, ".csv")

        try:
            loader = FileLoader()
            docs = loader.load_file(file_path)
            assert len(docs) > 0

            store = VectorStoreManager(collection_name=TEST_COLLECTION)
            store.add_documents(docs)

            results = store.search("Alice Beijing", k=2)
            assert len(results) > 0
            assert any("Alice" in doc.page_content for doc in results)
        finally:
            os.unlink(file_path)

    def test_upload_then_search_no_match(self):
        """Upload a doc, ask a completely unrelated question.
        Semantic search may still return results (bge-m3), but they
        should not contain the unrelated query's keywords."""
        content = "公司食堂位于B栋二楼，营业时间 7:30-19:00。"
        unrelated_result = "年终奖"
        file_path = create_temp_file(content, ".txt")

        try:
            loader = FileLoader()
            docs = loader.load_file(file_path)

            store = VectorStoreManager(collection_name=TEST_COLLECTION)
            store.add_documents(docs)

            results = store.search(unrelated_result, k=2)
            # Even if semantically close results come back, the content should
            # not literally match the unrelated query's topic
            for doc in results:
                assert "年终奖" not in doc.page_content
                assert "食堂" in doc.page_content  # only our doc
        finally:
            os.unlink(file_path)

    def test_deduplication_on_repeat_upload(self):
        """Re-uploading the same file should not create duplicates."""
        content = "IT部门电话：8001，邮箱：it@company.com"
        file_path = create_temp_file(content, ".txt")

        try:
            loader = FileLoader()
            docs = loader.load_file(file_path)

            store = VectorStoreManager(collection_name=TEST_COLLECTION)

            # First upload
            store.add_documents(docs)
            count_1 = store.count()

            # Second upload (same file, same chunks)
            store.add_documents(docs)
            count_2 = store.count()

            assert count_1 == count_2, "Duplicate upload should be skipped"
        finally:
            os.unlink(file_path)

    def test_multi_file_upload(self):
        """Upload multiple files in sequence, search across all.
        Files are created with unique temp paths so there are no name collisions."""
        files_content = [
            ("hr_policy.txt", "年假政策：入职满一年可享受5天年假。"),
            ("it_policy.txt", "密码重置请联系IT部门，内线8001。"),
        ]
        paths = []
        try:
            loader = FileLoader()
            store = VectorStoreManager(collection_name=TEST_COLLECTION)

            for fname, content in files_content:
                # Create a uniquely-named temp file with the desired name embedded
                tmpdir = tempfile.mkdtemp()
                fpath = os.path.join(tmpdir, fname)
                with open(fpath, "w", encoding="utf-8") as f:
                    f.write(content)
                paths.append(tmpdir)  # cleanup the whole dir

                docs = loader.load_file(fpath)
                store.add_documents(docs)

            # Search across both files
            hr_results = store.search("年假", k=2)
            assert any("年假" in doc.page_content for doc in hr_results)

            it_results = store.search("密码重置", k=2)
            assert any("密码" in doc.page_content for doc in it_results)

        finally:
            import shutil
            for p in paths:
                try:
                    shutil.rmtree(p)
                except FileNotFoundError:
                    pass


class TestUploadFromAppPerspective:
    """Simulate the actual upload flow in app.py to catch integration bugs."""

    def test_app_style_upload_and_search(self):
        """Mimic the app.py upload handler flow exactly."""
        content = "公司成立于2020年，主营AI客服系统。"
        file_path = create_temp_file(content, ".txt")

        try:
            # --- app.py line 92-93: file_loader.load_file() ---
            loader = FileLoader()
            docs = loader.load_file(file_path)

            # --- app.py line 94: vector_store.add_documents() ---
            store = VectorStoreManager(collection_name=TEST_COLLECTION)
            store.add_documents(docs)

            # --- app.py line 119: vector_store.count() ---
            doc_count = store.count()
            assert doc_count > 0

            # --- app.py line 120-121: get_source_files() ---
            sources = store.get_source_files()
            assert len(sources) > 0

            # --- Agent retriever tool uses vector_store.search() ---
            results = store.search("公司成立时间", k=2)
            assert any("2020" in doc.page_content for doc in results)

        finally:
            os.unlink(file_path)
