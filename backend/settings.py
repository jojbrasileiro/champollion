import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()


class Settings:
    DEEPGRAM_API_KEY: str = os.getenv("DEEPGRAM_API_KEY", "")
    DEEPGRAM_MODEL: str = os.getenv("DEEPGRAM_MODEL", "nova-2")
    STT_LANGUAGE: str = os.getenv("STT_LANGUAGE", "pt-BR")

    OPENROUTER_API_KEY: str = os.getenv("OPENROUTER_API_KEY", "")
    OPENROUTER_MODEL: str = os.getenv("OPENROUTER_MODEL", "meta-llama/llama-3.1-70b-instruct")
    OPENROUTER_REFERRER: str = os.getenv("OPENROUTER_REFERRER", "http://localhost:8000")
    OPENROUTER_APP_NAME: str = os.getenv("OPENROUTER_APP_NAME", "Champollion")

    DATA_DIR: Path = Path(os.getenv("DATA_DIR", "./data")).resolve()
    FFMPEG_BIN: str = os.getenv("FFMPEG_BIN", "ffmpeg")
    LLM_BATCH_SIZE: int = int(os.getenv("LLM_BATCH_SIZE", "25"))

    PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent


settings = Settings()
settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
