from dataclasses import dataclass
import os


@dataclass(frozen=True)
class Settings:
    database_url: str = ""
    openai_api_key: str = ""
    openai_model: str = "gpt-6-luna"
    account_ai_daily_limit: int = 5
    global_ai_daily_limit: int = 100

    @classmethod
    def from_env(cls):
        def limit(name, default):
            value = int(os.getenv(name, default))
            if not 1 <= value <= 10000:
                raise ValueError(f"{name} must be between 1 and 10000")
            return value
        return cls(
            database_url=os.getenv("DATABASE_URL", ""),
            openai_api_key=os.getenv("OPENAI_API_KEY", ""),
            openai_model=os.getenv("OPENAI_MODEL", "gpt-6-luna"),
            account_ai_daily_limit=limit("ACCOUNT_AI_DAILY_LIMIT", "5"),
            global_ai_daily_limit=limit("GLOBAL_AI_DAILY_LIMIT", "100"),
        )
