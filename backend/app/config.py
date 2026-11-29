from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://myuzum:myuzum@localhost:5432/myuzum"
    # Секрет для подписи сессий (JWT). Обязательно сменить в продакшене.
    app_secret: str = "change-me"
    # Ключ Fernet для шифрования API-ключей Uzum в БД.
    # Сгенерировать: python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"
    fernet_key: str = ""
    cookie_secure: bool = False
    session_days: int = 14

    uzum_base_url: str = "https://api-seller.uzum.uz/api/seller-openapi"
    uzum_timeout: float = 60.0
    # Минимальный интервал между запросами одним ключом (сек), поверх лимитов из заголовков.
    uzum_min_interval: float = 0.25
    uzum_max_retries: int = 6

    timezone: str = "Asia/Tashkent"

    # Остатки: срок поставки из Китая и страховой запас (дни)
    reorder_lead_days: int = 25
    reorder_safety_days: int = 7
    # Окно для расчёта скорости продаж (дни)
    velocity_window_days: int = 30

    # Окна синхронизации (дни)
    sync_fbs_orders_days: int = 14
    sync_finance_days: int = 45
    sync_finance_full_days: int = 90
    sync_expenses_days: int = 60

    # Как часто проверять слоты FBO (сек). Слишком часто — риск блокировки кабинета.
    slot_hunt_interval_seconds: int = 25

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


@lru_cache
def get_settings() -> Settings:
    return Settings()
