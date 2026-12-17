"""Application settings, loaded from environment variables (see .env.example)."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="", extra="ignore")

    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/docintel"
    redis_url: str = "redis://localhost:6379/0"
    data_dir: Path = Path("./data")

    # Security
    api_key: str | None = None  # when set, every /api request needs header X-API-Key
    cors_origins: str = "http://localhost:3000"
    max_upload_mb: int = 50
    max_files_per_request: int = 50
    max_pdf_pages: int = 2000

    # Processing
    sync_processing: bool = False  # run jobs inline (tests / no Redis)
    job_timeout_s: int = 1800
    job_max_retries: int = 2
    ocr_lang: str = "eng"
    ocr_dpi: int = 300
    min_text_chars_per_page: int = 25  # below this a PDF page is treated as scanned
    ocr_workers: int = 4
    ocr_page_timeout_s: int = 120  # a single pathological page cannot block a worker forever

    # Extraction
    extractor: str = "auto"  # auto | llm | heuristic
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-haiku-5-5"
    anthropic_effort: str = "low"  # low | medium | high (extraction is a simple task)
    llm_max_input_chars: int = 60000
    review_confidence_threshold: float = 0.6

    # Validation
    amount_tolerance: float = 0.05  # absolute, in invoice currency (rounding)
    amount_tolerance_pct: float = 0.0005  # relative, for per-line rounding on large invoices

    # Embeddings
    embedding_provider: str = "local"  # local (hashed n-grams) | fastembed (neural, local ONNX)
    fastembed_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    chunk_chars: int = 1200

    @property
    def uploads_dir(self) -> Path:
        p = self.data_dir / "uploads"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def llm_enabled(self) -> bool:
        return self.extractor != "heuristic" and bool(self.anthropic_api_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
