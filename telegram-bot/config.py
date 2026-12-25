"""
Configuration loader for the Telegram transcription bot.
"""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().with_name(".env"))


class Config:
    """Centralized configuration from environment variables."""

    TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    _raw_api_url: str = os.getenv("API_URL", "http://localhost:3000/api").strip().rstrip("/")
    API_URL: str = _raw_api_url if _raw_api_url.endswith("/api") else f"{_raw_api_url}/api"
    API_KEY: str = os.getenv("API_KEY", "")
    USER_TOKEN: str = os.getenv("USER_TOKEN", "")
    ANALYZER_BACKEND: str = os.getenv("ANALYZER_BACKEND", "nlp").lower()
    NLP_SERVICE_URL: str = os.getenv("NLP_SERVICE_URL", "http://localhost:8001")
    OLLAMA_BASE_URL: str = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    OLLAMA_MODEL: str = os.getenv("OLLAMA_MODEL", "qwen2.5:1.5b")
    WHISPER_MODEL_SIZE: str = os.getenv("WHISPER_MODEL_SIZE", "base")
    WHISPER_DEVICE: str = os.getenv("WHISPER_DEVICE", "cpu").strip().lower()
    ADMIN_USER_ID: str = os.getenv("ADMIN_USER_ID", "")

    DOWNLOADS_DIR: str = "downloads"
    TRANSCRIPTIONS_DIR: str = "transcriptions"


config = Config()