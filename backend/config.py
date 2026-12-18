from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    max_upload_bytes: int = 10 * 1024 * 1024
    max_context_chars: int = 100_000
    data_dir: Path = Path(__file__).resolve().parent / "data"

    model_config = SettingsConfigDict(env_file=Path(__file__).resolve().parent / ".env", extra="ignore")


settings = Settings()
