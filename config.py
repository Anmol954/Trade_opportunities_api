from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    GEMINI_API_KEY: str = "YOUR_GEMINI_API_KEY_HERE"
    RATE_LIMIT_REQUESTS: int = 10   # max requests per window
    RATE_WINDOW_SECONDS: int = 60   # window size in seconds

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

settings = Settings()
