"""Vector store management using remote ChromaDB + remote bge-m3 embeddings."""
import logging
from typing import List, Optional

from chromadb import HttpClient
from chromadb.config import Settings
from openai import OpenAI
from langchain_core.documents import Document
from langchain_chroma import Chroma
from config import (
    CHROMA_HOST,
    CHROMA_PORT,
    CHROMA_TOKEN,
    CHROMA_COLLECTION,
    EMBEDDING_MODEL,
    EMBEDDING_BASE_URL,
    EMBEDDING_API_KEY,
    DEFAULT_TOP_K,
    RETRIEVAL_TOP_K,
    FINAL_TOP_K,
)

logger = logging.getLogger("intelligent-cs.vector_store")


class _BgeM3Embeddings:
    """Custom embedding function that calls the remote bge-m3 service.

    Implements the LangChain embedding interface (embed_documents / embed_query)
    so it can be passed to langchain_chroma.Chroma.
    """

    def __init__(self):
        self._client = OpenAI(
            base_url=EMBEDDING_BASE_URL,
            api_key=EMBEDDING_API_KEY,
        )
        self.model = EMBEDDING_MODEL
        logger.info(
            "BgeM3Embeddings initialized: base_url=%s, model=%s",
            EMBEDDING_BASE_URL,
            EMBEDDING_MODEL,
        )

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        """Embed a list of documents (used when adding documents)."""
        if not texts:
            return []
        vectors = []
        for text in texts:
            resp = self._client.embeddings.create(
                model=self.model,
                input=text,
            )
            vectors.append(resp.data[0].embedding)
        return vectors

    def embed_query(self, text: str) -> List[float]:
        """Embed a single query text (used when searching)."""
        resp = self._client.embeddings.create(
            model=self.model,
            input=text,
        )
        return resp.data[0].embedding


class VectorStoreManager:
    """Manages remote Chroma vector store for document retrieval.

    Supports multiple collections (knowledge bases). The collection can be
    switched at runtime via switch_collection().
    """

    def __init__(self, collection_name: str = CHROMA_COLLECTION):
        logger.info(
            "Connecting to remote ChromaDB: %s:%s, collection=%s",
            CHROMA_HOST,
            CHROMA_PORT,
            collection_name,
        )
        self._http_client = HttpClient(
            host=CHROMA_HOST,
            port=CHROMA_PORT,
            settings=Settings(
                chroma_client_auth_provider=(
                    "chromadb.auth.token_authn.TokenAuthClientProvider"
                ),
                chroma_client_auth_credentials=CHROMA_TOKEN,
                chroma_server_heartbeat=30,
                chroma_server_http_timeout=10,
            ),
        )
        self.embeddings = _BgeM3Embeddings()
        self._collection_name = collection_name
        self._store: Optional[Chroma] = None

    @property
    def collection_name(self) -> str:
        """Current collection name."""
        return self._collection_name

    @property
    def store(self) -> Chroma:
        """Lazy-load the Chroma store (LangChain wrapper around remote ChromaDB)."""
        if self._store is None:
            self._store = Chroma(
                client=self._http_client,
                collection_name=self._collection_name,
                embedding_function=self.embeddings,
            )
            logger.info("Chroma store connected to collection '%s'", self._collection_name)
        return self._store

    # --- Collection management ---

    @staticmethod
    def sanitize_collection_name(name: str) -> str:
        """Convert a user-friendly name into a valid ChromaDB collection name.

        Rules: 3-512 chars from [a-zA-Z0-9._-], starting/ending with [a-zA-Z0-9].
        """
        import hashlib
        import re

        if re.match(r'^[a-zA-Z0-9][a-zA-Z0-9._-]{1,510}[a-zA-Z0-9]$', name) or \
           re.match(r'^[a-zA-Z0-9]{1,2}$', name):
            return name

        VALID = set('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-')
        valid_chars = []
        for ch in name:
            if ch in VALID:
                valid_chars.append(ch)
            elif ch.isspace():
                valid_chars.append('_')
            else:
                valid_chars.append('_')

        base = ''.join(valid_chars)
        base = re.sub(r'[._-]{2,}', '_', base)
        base = base.strip('._-')

        if any(ord(ch) > 127 for ch in name):
            short_hash = hashlib.md5(name.encode()).hexdigest()[:6]
            if base:
                base = f"{base}_{short_hash}"
            else:
                base = f"kb_{short_hash}"

        if not base or base[0] not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789':
            base = 'kb_' + base
        if base[-1] not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789':
            base = base + '0'

        if len(base) < 3:
            base = base + '_kb'

        if len(base) > 512:
            base = base[:512].rstrip('._-')
            if base[-1] not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789':
                base = base[:-1] + '0'

        return base

    def list_collections(self) -> List[str]:
        """List all collection names on the remote ChromaDB server."""
        try:
            cols = self._http_client.list_collections()
            return sorted([c.name for c in cols])
        except Exception as e:
            logger.error("Failed to list collections: %s", e)
            return []

    def create_collection(self, name: str) -> bool:
        """Create a new collection on the remote ChromaDB server.

        The name is automatically sanitized to comply with ChromaDB naming rules.
        Returns True if created, False if already exists.
        """
        name = self.sanitize_collection_name(name)
        existing = self.list_collections()
        if name in existing:
            logger.info("Collection '%s' already exists", name)
            return False
        try:
            self._http_client.create_collection(name)
            logger.info("Collection '%s' created successfully", name)
            return True
        except Exception as e:
            logger.error("Failed to create collection '%s': %s", name, e)
            raise

    def delete_collection(self, name: str) -> bool:
        """Delete a collection from the remote ChromaDB server.

        If the deleted collection is the currently active one, reset the store.
        Returns True if deleted, False if not found.
        """
        existing = self.list_collections()
        if name not in existing:
            logger.info("Collection '%s' does not exist", name)
            return False
        try:
            self._http_client.delete_collection(name)
            logger.info("Collection '%s' deleted successfully", name)
            if name == self._collection_name:
                self._store = None
            return True
        except Exception as e:
            logger.error("Failed to delete collection '%s': %s", name, e)
            raise

    def switch_collection(self, name: str) -> None:
        """Switch to a different collection."""
        if name != self._collection_name:
            logger.info("Switching collection: '%s' -> '%s'", self._collection_name, name)
            self._collection_name = name
            self._store = None

    # --- Document operations ---

    def add_documents(self, documents: List[Document]) -> None:
        """Add documents to the current collection with deduplication."""
        if not documents:
            return
        existing_sources = self._get_existing_source_keys()
        new_docs = []
        for doc in documents:
            doc_key = f"{doc.metadata.get('source', '')}_{doc.metadata.get('chunk_index', '')}"
            if doc_key not in existing_sources:
                new_docs.append(doc)
        if new_docs:
            logger.info("Adding %d new documents to collection '%s'", len(new_docs), self._collection_name)
            self.store.add_documents(new_docs)
        else:
            logger.info("All %d documents already exist, skipping", len(documents))

    def search(self, query: str, k: int = DEFAULT_TOP_K) -> List[Document]:
        """Search for documents similar to the query."""
        if self.count() == 0:
            return []
        return self.store.similarity_search(query, k=k)
    def search_with_rerank(
        self,
        query: str,
        reranker: "RerankerManager",
        retrieval_k: int = None,
        final_k: int = None,
    ) -> List[Document]:
        """Two-stage retrieval: coarse recall + Cross-Encoder rerank.

        Args:
            query: Query text.
            reranker: RerankerManager instance for fine-grained ranking.
            retrieval_k: Number of candidates from ChromaDB in first stage.
                         If None, falls back to config.RETRIEVAL_TOP_K.
            final_k: Number of documents to keep after reranking.
                     If None, falls back to config.FINAL_TOP_K.

        Returns:
            Reranked documents, length <= final_k.
        """
        if retrieval_k is None:
            retrieval_k = RETRIEVAL_TOP_K
        if final_k is None:
            final_k = FINAL_TOP_K

        if self.count() == 0:
            return []

        docs = self.store.similarity_search(query, k=retrieval_k)

        if len(docs) <= final_k:
            logger.info("Skipping rerank: %d candidates <= final_k=%d", len(docs), final_k)
            return docs

        return reranker.rerank(query, docs, top_k=final_k)


    def delete_by_source(self, source_name: str) -> int:
        """Delete all documents whose metadata source matches the given filename.

        Returns the number of documents deleted.
        """
        try:
            collection = self._http_client.get_collection(self._collection_name)
            existing = collection.get(
                where={"source": source_name},
                include=["metadatas"],
            )
            count = len(existing.get("ids", []))
            if count > 0:
                collection.delete(where={"source": source_name})
                logger.info(
                    "Deleted %d documents (source='%s') from collection '%s'",
                    count, source_name, self._collection_name,
                )
            return count
        except Exception as e:
            logger.error("Failed to delete by source '%s': %s", source_name, e)
            raise

    def clear(self) -> None:
        """Delete the current collection and recreate it (drops all data)."""
        try:
            self._http_client.delete_collection(self._collection_name)
            logger.info("Collection '%s' deleted", self._collection_name)
        except Exception:
            logger.info("Collection '%s' does not exist, nothing to delete", self._collection_name)
        self._store = None

    def close(self) -> None:
        """Release resources (no-op for remote ChromaDB, kept for API compatibility)."""
        self._store = None

    def count(self) -> int:
        """Return the number of documents in the current collection."""
        try:
            return self._http_client.get_collection(self._collection_name).count()
        except Exception:
            return 0

    def get_source_files(self) -> list:
        """Return unique source filenames in the current collection."""
        try:
            collection = self._http_client.get_collection(self._collection_name)
            results = collection.get(include=["metadatas"])
            if results and results.get("metadatas"):
                sources = set()
                for m in results["metadatas"]:
                    src = (m or {}).get("source", "")
                    if src:
                        sources.add(src)
                return sorted(sources)
        except Exception:
            return []
        return []

    def _get_existing_source_keys(self) -> set:
        """Get set of existing (source, chunk_index) keys to avoid duplicates."""
        try:
            collection = self._http_client.get_collection(self._collection_name)
            results = collection.get(include=["metadatas"])
            if results and results.get("metadatas"):
                return {
                    f"{(m or {}).get('source', '')}_{(m or {}).get('chunk_index', '')}"
                    for m in results["metadatas"]
                }
        except Exception:
            pass
        return set()
