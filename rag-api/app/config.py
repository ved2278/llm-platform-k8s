"""Settings come from environment variables so the same image runs anywhere."""
import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    embed_url: str = field(default_factory=lambda: os.getenv("EMBED_URL", "http://tei.llm.svc.cluster.local"))
    qdrant_url: str = field(default_factory=lambda: os.getenv("QDRANT_URL", "http://qdrant.llm.svc.cluster.local:6333"))
    llm_base_url: str = field(default_factory=lambda: os.getenv("LLM_BASE_URL", "http://litellm.llm.svc.cluster.local:4000/v1"))
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "chat-default"))
    llm_api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", ""))
    collection: str = field(default_factory=lambda: os.getenv("COLLECTION", "docs"))
    embed_batch: int = field(default_factory=lambda: int(os.getenv("EMBED_BATCH", "32")))
    top_k: int = field(default_factory=lambda: int(os.getenv("TOP_K", "3")))
    chunker: str = field(default_factory=lambda: os.getenv("CHUNKER", "markdown"))  # markdown | words
    chunk_words: int = field(default_factory=lambda: int(os.getenv("CHUNK_WORDS", "220")))
    chunk_overlap: int = field(default_factory=lambda: int(os.getenv("CHUNK_OVERLAP", "30")))
    max_tokens: int = field(default_factory=lambda: int(os.getenv("MAX_TOKENS", "256")))
    timeout_s: float = field(default_factory=lambda: float(os.getenv("UPSTREAM_TIMEOUT_S", "60")))
    connect_timeout_s: float = field(default_factory=lambda: float(os.getenv("UPSTREAM_CONNECT_TIMEOUT_S", "5")))
