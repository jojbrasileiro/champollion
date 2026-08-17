import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()


class Settings:
    # STT primário (modo equilibrado) — AssemblyAI Universal
    ASSEMBLYAI_API_KEY: str = os.getenv("ASSEMBLYAI_API_KEY", "")
    ASSEMBLYAI_MODEL: str = os.getenv("ASSEMBLYAI_MODEL", "universal-3-5-pro")

    # STT legado, mantido como fallback opcional
    DEEPGRAM_API_KEY: str = os.getenv("DEEPGRAM_API_KEY", "")
    DEEPGRAM_MODEL: str = os.getenv("DEEPGRAM_MODEL", "nova-3")

    # Whisper para o modo "rápido"
    GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "")
    GROQ_MODEL: str = os.getenv("GROQ_MODEL", "whisper-large-v3-turbo")

    # Whisper espera "pt", AssemblyAI espera "pt", Deepgram aceita "pt-BR"
    STT_LANGUAGE: str = os.getenv("STT_LANGUAGE", "pt")

    OPENROUTER_API_KEY: str = os.getenv("OPENROUTER_API_KEY", "")
    OPENROUTER_MODEL: str = os.getenv("OPENROUTER_MODEL", "meta-llama/llama-3.1-70b-instruct")
    OPENROUTER_REFERRER: str = os.getenv("OPENROUTER_REFERRER", "http://localhost:8000")
    OPENROUTER_APP_NAME: str = os.getenv("OPENROUTER_APP_NAME", "Champollion")

    DATA_DIR: Path = Path(os.getenv("DATA_DIR", "./data")).resolve()
    FFMPEG_BIN: str = os.getenv("FFMPEG_BIN", "ffmpeg")

    # LLM: batches paralelos com concorrência limitada (preservado)
    LLM_BATCH_SIZE: int = int(os.getenv("LLM_BATCH_SIZE", "25"))
    LLM_CONCURRENCY: int = int(os.getenv("LLM_CONCURRENCY", "5"))

    # STT: retry para transientes (408/429/5xx). 0 desliga.
    # Deepgram não cobra requisições que não foram processadas.
    STT_MAX_RETRIES: int = int(os.getenv("STT_MAX_RETRIES", "2"))

    # Flag de incerteza: só marcamos palavras que o STT REALMENTE errou.
    # Threshold estrito (confidence 0..1) + teto global de flags — ranqueamos
    # pelas piores e mostramos no máximo STT_MAX_FLAGS por transcrição, pra não
    # afogar o usuário (um limiar fixo sozinho marca centenas de palavras).
    STT_LOW_CONF_THRESHOLD: float = float(os.getenv("STT_LOW_CONF_THRESHOLD", "0.30"))
    STT_MAX_FLAGS: int = int(os.getenv("STT_MAX_FLAGS", "25"))

    PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent


settings = Settings()
settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
