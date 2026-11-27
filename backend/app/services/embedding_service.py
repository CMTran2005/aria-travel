"""
Embedding Service for ARIA Hybrid Intelligent Recommender (P2).

Wraps `fastembed.TextEmbedding` (default `intfloat/multilingual-e5-small`, 384-dim,
L2-normalized, E5 `"query: "` / `"passage: "` prefixes) with:
- Thread-safe lazy singleton initialization
- Automatic 384-dim multilingual FastEmbed fallback when installed fastembed
  registry omits `intfloat/multilingual-e5-small`
- In-memory local POI embedding & TF-IDF corpus caches (avoids recomputation)
- Zero-crash offline `scikit-learn` TF-IDF cosine + 384-dim HashingVectorizer fallback
"""

from __future__ import annotations

import hashlib
import os
import threading
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from sklearn.feature_extraction.text import HashingVectorizer, TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from app.core.config import settings
from app.data.vietnam_provinces_2025 import normalize_place_text

EMBEDDING_DIM = 384
FASTEMBED_MULTILINGUAL_384_FALLBACK = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"

# Friendly bilingual category expansions improve both semantic retrieval and TF-IDF recall
_CATEGORY_SEMANTIC_HINTS: Dict[str, str] = {
    "amenity=restaurant": "nhà hàng quán ăn ẩm thực đặc sản địa phương restaurant local food dining",
    "amenity=cafe": "quán cà phê cafe coffee đồ uống chill thư giãn yên tĩnh",
    "historic": "di tích lịch sử di sản cổ kính văn hóa heritage history monument",
    "museum": "bảo tàng trưng bày nghệ thuật văn hóa lịch sử trong nhà museum art culture indoor",
    "tourism": "điểm tham quan du lịch nổi tiếng check-in sightseeing attraction",
    "natural": "thiên nhiên cảnh quan núi rừng thác hồ sinh thái nature landscape",
    "beach": "bãi biển tắm biển hải đảo vịnh hoàng hôn beach sea island",
    "park": "công viên vườn hoa cây xanh dạo bộ giải trí park garden",
    "temple": "chùa đền tâm linh kiến trúc cổ tôn giáo pagoda temple spiritual",
    "marketplace": "chợ địa phương chợ đêm mua sắm đặc sản ẩm thực đường phố market shopping street food",
    "entertainment": "giải trí vui chơi trải nghiệm đêm nightlife entertainment",
    "craft_village": "làng nghề truyền thống thủ công mỹ nghệ trải nghiệm văn hóa craft village",
    "resort": "nghỉ dưỡng thư giãn spa cao cấp resort relaxation wellness",
}

_IO_HINTS: Dict[str, str] = {
    "indoor": "trong nhà tránh mưa mát mẻ indoor",
    "outdoor": "ngoài trời ngắm cảnh không gian mở outdoor",
    "both": "trong nhà và ngoài trời linh hoạt thời tiết indoor outdoor",
}


def _l2_normalize_vector(vec: np.ndarray) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32)
    norm = float(np.linalg.norm(arr))
    if norm > 1e-12:
        return arr / norm
    return arr


def _l2_normalize_matrix(mat: np.ndarray) -> np.ndarray:
    arr = np.asarray(mat, dtype=np.float32)
    if arr.ndim == 1:
        return _l2_normalize_vector(arr)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    safe_norms = np.where(norms > 1e-12, norms, 1.0)
    return arr / safe_norms


def _fit_to_dim(vec: np.ndarray, dim: int = EMBEDDING_DIM) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).ravel()
    if arr.size == dim:
        return _l2_normalize_vector(arr)
    if arr.size > dim:
        return _l2_normalize_vector(arr[:dim])
    padded = np.zeros(dim, dtype=np.float32)
    padded[: arr.size] = arr
    return _l2_normalize_vector(padded)


def format_query_text(text: str, use_e5_prefix: bool = True) -> str:
    """Format a user search/intent query using E5 `'query: '` convention."""
    clean = (text or "").strip()
    if not use_e5_prefix:
        return clean
    if clean.lower().startswith("query:"):
        return clean
    return f"query: {clean}"


def format_poi_passage(poi: Dict[str, Any], use_e5_prefix: bool = True) -> str:
    """
    Build a rich Vietnamese + semantic-hint passage string representing a POI.
    Used consistently by both online recommender and Supabase ETL seeding.
    """
    name = str(poi.get("name") or "").strip()
    sub_area = str(poi.get("sub_area") or "").strip()
    city = str(poi.get("city") or "").strip()
    category = str(poi.get("category") or "").strip()
    indoor_outdoor = str(poi.get("indoor_outdoor") or "both").strip().lower()
    description_vi = str(poi.get("description_vi") or "").strip()
    tags = poi.get("tags") or []
    best_slots = poi.get("best_time_slots") or []

    cat_hint = _CATEGORY_SEMANTIC_HINTS.get(category.lower(), category)
    io_hint = _IO_HINTS.get(indoor_outdoor, indoor_outdoor)
    tags_str = ", ".join(str(t) for t in tags if t)
    slots_str = ", ".join(str(s) for s in best_slots if s)
    meal_hint = "điểm ăn uống bữa trưa bữa tối đặc sản" if poi.get("is_meal_spot") else ""

    parts = [
        name,
        f"Khu vực: {sub_area}, {city}." if sub_area else (f"Khu vực: {city}." if city else ""),
        f"Loại: {category} ({cat_hint}).",
        f"Không gian: {indoor_outdoor} ({io_hint}).",
        f"Khung giờ đẹp: {slots_str}." if slots_str else "",
        f"Thẻ: {tags_str}." if tags_str else "",
        meal_hint,
        description_vi,
    ]
    body = " ".join(p for p in parts if p).strip()
    if not use_e5_prefix:
        return body
    if body.lower().startswith("passage:"):
        return body
    return f"passage: {body}"


def _dual_vietnamese_text(text: str) -> str:
    """Include both original accented Vietnamese and diacritic-free tokens for robust TF-IDF matching."""
    raw = (text or "").strip().lower()
    norm = normalize_place_text(raw)
    if norm and norm != raw:
        return f"{raw} {norm}"
    return raw


def _poi_cache_key(poi: Dict[str, Any], passage: str) -> str:
    ident = poi.get("external_id") or poi.get("id") or poi.get("name") or ""
    digest = hashlib.md5(passage.encode("utf-8")).hexdigest()[:12]
    return f"{ident}:{digest}"


class EmbeddingService:
    """
    Lazy-loaded embedding service with FastEmbed primary engine and scikit-learn TF-IDF fallback.
    """

    def __init__(
        self,
        model_name: Optional[str] = None,
        allow_download: Optional[bool] = None,
        cache_dir: Optional[str] = None,
    ) -> None:
        self.configured_model_name: str = model_name or settings.EMBEDDING_MODEL
        self.active_model_name: str = self.configured_model_name
        self.cache_dir = cache_dir
        if allow_download is None:
            env_flag = os.getenv("EMBEDDING_ALLOW_DOWNLOAD", "").strip().lower()
            self.allow_download = env_flag in ("1", "true", "yes")
        else:
            self.allow_download = bool(allow_download)

        self._lock = threading.Lock()
        self._initialized: bool = False
        self._backend: str = "uninitialized"  # "fastembed" | "tfidf_fallback"
        self._fastembed_model: Any = None
        self._init_error: Optional[str] = None

        # Deterministic 384-dim L2-normalized offline hashing projector
        self._hashing_vectorizer = HashingVectorizer(
            n_features=EMBEDDING_DIM,
            ngram_range=(1, 2),
            norm="l2",
            alternate_sign=True,
            lowercase=True,
        )

        # In-memory caches (avoid recomputing POI vectors / TF-IDF matrices repeatedly)
        self._poi_vector_cache: Dict[str, np.ndarray] = {}
        self._tfidf_corpus_cache: Dict[str, Tuple[TfidfVectorizer, TfidfVectorizer, Any, Any, List[Any]]] = {}
        self._max_corpus_cache = 64

    @property
    def backend(self) -> str:
        self._ensure_initialized()
        return self._backend

    @property
    def init_error(self) -> Optional[str]:
        self._ensure_initialized()
        return self._init_error

    @property
    def uses_e5_prefix(self) -> bool:
        return "e5" in (self.active_model_name or "").lower()

    def is_fastembed_ready(self) -> bool:
        return self.backend == "fastembed"

    def force_fallback(self, reason: str = "forced_fallback") -> None:
        """Explicitly switch to offline TF-IDF fallback (useful for tests & offline runs)."""
        with self._lock:
            self._fastembed_model = None
            self._backend = "tfidf_fallback"
            self._init_error = reason
            self._initialized = True

    def clear_cache(self) -> None:
        with self._lock:
            self._poi_vector_cache.clear()
            self._tfidf_corpus_cache.clear()

    def _ensure_initialized(self) -> None:
        if self._initialized:
            return
        with self._lock:
            if self._initialized:
                return
            self._try_load_fastembed()
            self._initialized = True

    def _try_load_fastembed(self) -> None:
        try:
            from fastembed import TextEmbedding

            supported_models: Dict[str, int] = {}
            try:
                for m in TextEmbedding.list_supported_models():
                    supported_models[str(m.get("model", ""))] = int(m.get("dim", 0))
            except Exception:
                supported_models = {}

            candidate_models: List[str] = []
            if not supported_models or self.configured_model_name in supported_models:
                candidate_models.append(self.configured_model_name)
            if (
                FASTEMBED_MULTILINGUAL_384_FALLBACK not in candidate_models
                and (not supported_models or FASTEMBED_MULTILINGUAL_384_FALLBACK in supported_models)
            ):
                candidate_models.append(FASTEMBED_MULTILINGUAL_384_FALLBACK)

            last_err: Optional[Exception] = None
            for cand in candidate_models:
                try:
                    kwargs: Dict[str, Any] = {
                        "model_name": cand,
                        "local_files_only": not self.allow_download,
                    }
                    if self.cache_dir:
                        kwargs["cache_dir"] = self.cache_dir
                    model = TextEmbedding(**kwargs)
                    self._fastembed_model = model
                    self.active_model_name = cand
                    self._backend = "fastembed"
                    self._init_error = None
                    return
                except Exception as exc:
                    last_err = exc

            self._fastembed_model = None
            self._backend = "tfidf_fallback"
            self._init_error = str(last_err) if last_err else "No supported 384-dim FastEmbed model available locally"
        except Exception as exc:
            self._fastembed_model = None
            self._backend = "tfidf_fallback"
            self._init_error = str(exc)

    def _embed_fallback_matrix(self, texts: List[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, EMBEDDING_DIM), dtype=np.float32)
        dual_texts = [_dual_vietnamese_text(t) for t in texts]
        sparse_mat = self._hashing_vectorizer.transform(dual_texts)
        dense = sparse_mat.toarray().astype(np.float32)
        return _l2_normalize_matrix(dense)

    def embed_texts(self, texts: List[str], is_query: bool = False) -> List[List[float]]:
        """
        Embed a list of texts into L2-normalized 384-dim float vectors.
        Applies E5 `'query: '` / `'passage: '` prefix when appropriate.
        """
        if not texts:
            return []
        self._ensure_initialized()

        if self._backend == "fastembed" and self._fastembed_model is not None:
            try:
                use_prefix = self.uses_e5_prefix
                prepared = [
                    format_query_text(t, use_e5_prefix=use_prefix)
                    if is_query
                    else (
                        t
                        if (not use_prefix or t.strip().lower().startswith("passage:"))
                        else f"passage: {t.strip()}"
                    )
                    for t in texts
                ]
                raw_vecs = list(self._fastembed_model.embed(prepared))
                normalized = [_fit_to_dim(v, EMBEDDING_DIM).tolist() for v in raw_vecs]
                return normalized
            except Exception as exc:
                # Runtime error during FastEmbed inference -> fall back safely
                self._init_error = f"fastembed_runtime_error: {exc}"
                self._backend = "tfidf_fallback"
                self._fastembed_model = None

        mat = self._embed_fallback_matrix(texts)
        return [row.tolist() for row in mat]

    def embed_query(self, text: str) -> List[float]:
        """Embed a single query string into a 384-dim L2-normalized vector."""
        if not (text or "").strip():
            return [0.0] * EMBEDDING_DIM
        vecs = self.embed_texts([text], is_query=True)
        return vecs[0] if vecs else [0.0] * EMBEDDING_DIM

    def embed_poi(self, poi: Dict[str, Any], use_cache: bool = True) -> List[float]:
        """Embed a single POI dict into a 384-dim L2-normalized vector (cached)."""
        vecs = self.embed_pois([poi], use_cache=use_cache)
        return vecs[0] if vecs else [0.0] * EMBEDDING_DIM

    def embed_pois(self, pois: List[Dict[str, Any]], use_cache: bool = True) -> List[List[float]]:
        """Batch-embed POIs using local in-memory cache to avoid redundant model passes."""
        if not pois:
            return []
        self._ensure_initialized()

        use_prefix = self.uses_e5_prefix if self._backend == "fastembed" else True
        passages = [format_poi_passage(p, use_e5_prefix=use_prefix) for p in pois]
        cache_keys = [f"{self._backend}:{_poi_cache_key(p, pas)}" for p, pas in zip(pois, passages)]

        results: List[Optional[np.ndarray]] = [None] * len(pois)
        missing_indices: List[int] = []
        missing_passages: List[str] = []

        if use_cache:
            with self._lock:
                for idx, ck in enumerate(cache_keys):
                    cached = self._poi_vector_cache.get(ck)
                    if cached is not None:
                        results[idx] = cached
                    else:
                        missing_indices.append(idx)
                        missing_passages.append(passages[idx])
        else:
            missing_indices = list(range(len(pois)))
            missing_passages = passages

        if missing_passages:
            computed = self.embed_texts(missing_passages, is_query=False)
            with self._lock:
                for idx, vec_list in zip(missing_indices, computed):
                    arr = np.asarray(vec_list, dtype=np.float32)
                    results[idx] = arr
                    if use_cache:
                        ck = f"{self._backend}:{_poi_cache_key(pois[idx], passages[idx])}"
                        self._poi_vector_cache[ck] = arr

        return [
            (r if r is not None else np.zeros(EMBEDDING_DIM, dtype=np.float32)).tolist()
            for r in results
        ]

    def _get_or_build_tfidf_corpus(
        self,
        pois: List[Dict[str, Any]],
    ) -> Tuple[TfidfVectorizer, TfidfVectorizer, Any, Any, List[Any]]:
        passages = [format_poi_passage(p, use_e5_prefix=False) for p in pois]
        keys = [_poi_cache_key(p, pas) for p, pas in zip(pois, passages)]
        corpus_sig = hashlib.md5("|".join(keys).encode("utf-8")).hexdigest()

        with self._lock:
            cached = self._tfidf_corpus_cache.get(corpus_sig)
            if cached is not None:
                return cached

        docs = [_dual_vietnamese_text(pas) for pas in passages]
        word_vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, min_df=1)
        char_vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, min_df=1)

        word_mat = word_vec.fit_transform(docs)
        char_mat = char_vec.fit_transform(docs)
        poi_ids = [p.get("id", idx) for idx, p in enumerate(pois)]

        entry = (word_vec, char_vec, word_mat, char_mat, poi_ids)
        with self._lock:
            if len(self._tfidf_corpus_cache) >= self._max_corpus_cache:
                oldest_key = next(iter(self._tfidf_corpus_cache))
                self._tfidf_corpus_cache.pop(oldest_key, None)
            self._tfidf_corpus_cache[corpus_sig] = entry
        return entry

    def compute_semantic_similarities(
        self,
        query: str,
        pois: List[Dict[str, Any]],
    ) -> Dict[Any, float]:
        """
        Compute semantic similarity scores in [0.0, 1.0] between `query` and each POI.
        - Uses cached 384-dim L2-normalized FastEmbed dot-product when FastEmbed is active.
        - Uses cached dual-channel (word + char_wb) scikit-learn TF-IDF cosine similarity offline.
        """
        if not pois:
            return {}
        clean_query = (query or "").strip()
        if not clean_query:
            return {p.get("id", idx): 0.5 for idx, p in enumerate(pois)}

        self._ensure_initialized()

        if self._backend == "fastembed" and self._fastembed_model is not None:
            q_vec = np.asarray(self.embed_query(clean_query), dtype=np.float32)
            p_vecs = np.asarray(self.embed_pois(pois, use_cache=True), dtype=np.float32)
            if p_vecs.size > 0 and float(np.linalg.norm(q_vec)) > 1e-12:
                sims = p_vecs @ q_vec
                # Map cosine [-1, 1] cleanly into [0, 1] (preserving positive cosine range)
                result: Dict[Any, float] = {}
                for idx, p in enumerate(pois):
                    raw = float(sims[idx])
                    score = max(0.0, min(1.0, (raw + 1.0) / 2.0 if raw < 0 else raw))
                    result[p.get("id", idx)] = round(score, 4)
                return result

        # Offline scikit-learn TF-IDF cosine similarity fallback
        try:
            word_vec, char_vec, word_mat, char_mat, poi_ids = self._get_or_build_tfidf_corpus(pois)
            q_dual = _dual_vietnamese_text(clean_query)
            q_word = word_vec.transform([q_dual])
            q_char = char_vec.transform([q_dual])

            sim_word = cosine_similarity(q_word, word_mat).ravel()
            sim_char = cosine_similarity(q_char, char_mat).ravel()
            blended = 0.65 * sim_word + 0.35 * sim_char

            return {
                pid: round(max(0.0, min(1.0, float(score))), 4)
                for pid, score in zip(poi_ids, blended)
            }
        except Exception:
            return {p.get("id", idx): 0.5 for idx, p in enumerate(pois)}


_SINGLETON_LOCK = threading.Lock()
_EMBEDDING_SERVICE_SINGLETON: Optional[EmbeddingService] = None


def get_embedding_service() -> EmbeddingService:
    """Return the lazy-loaded process-wide EmbeddingService singleton."""
    global _EMBEDDING_SERVICE_SINGLETON
    if _EMBEDDING_SERVICE_SINGLETON is None:
        with _SINGLETON_LOCK:
            if _EMBEDDING_SERVICE_SINGLETON is None:
                _EMBEDDING_SERVICE_SINGLETON = EmbeddingService()
    return _EMBEDDING_SERVICE_SINGLETON


def reset_embedding_service() -> None:
    """Reset the singleton (for clean unit testing)."""
    global _EMBEDDING_SERVICE_SINGLETON
    with _SINGLETON_LOCK:
        _EMBEDDING_SERVICE_SINGLETON = None
