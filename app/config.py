import os


class Settings:
    database_url = os.environ.get(
        "DATABASE_URL",
        "postgresql+psycopg://app:changeme@localhost:5432/anzhelika_merdenova",
    )
    db_schema = os.environ.get("DB_SCHEMA", "anzhelika_merdenova")
    secret_key = os.environ.get("SECRET_KEY", "changeme")
    session_max_age = 8 * 3600
    # третье задание: сводка. live — считается при каждом запросе одним SQL; snapshot — читается готовая,
    # а пересчёт выполняет фоновый обработчик по событиям из очереди (Redis Streams)
    summary_mode = os.environ.get("SUMMARY_MODE", "snapshot")
    redis_url = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
    summary_max_age_s = float(os.environ.get("SUMMARY_MAX_AGE_S", "5"))      # пересчёт не реже, чем раз в N секунд
    summary_min_interval_s = float(os.environ.get("SUMMARY_MIN_INTERVAL_S", "0.5"))  # не чаще, чем раз в N секунд


settings = Settings()
settings.queue_name = f"{settings.db_schema}:summary_events"
