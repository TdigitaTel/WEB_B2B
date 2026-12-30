from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "postgresql+psycopg://bermudez:cambia_esta_clave@db:5432/bermudez_b2b"
    jwt_secret: str = "desarrollo_local_cambiar"
    integration_api_key: str = ""
    session_idle_timeout_minutes: int = Field(default=15, ge=1, le=480)
    initial_password_ttl_hours: int = Field(default=72, ge=1, le=720)
    customer_portal_url: str = "https://extranet.bermudezulloa.es/"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_sender: str = ""
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_ssl: bool = False
    exit_api_url: str = "https://websuite.bermudezulloa.es:9443"
    exit_api_client_id: int = 0
    exit_api_key: str = ""
    exit_api_username: str = "API"
    exit_api_password: str = ""
    exit_preparation_offset_seconds: int = Field(default=10, ge=0)
    show_order_status_history: bool = True
    customer_sync_interval_seconds: int = 10
    customer_sync_batch_size: int = 30
    seed_products: int = 0
    seed_customers: int = 0
    sqlserver_host: str = ""
    sqlserver_port: int = 1433
    sqlserver_database: str = ""
    sqlserver_user: str = ""
    sqlserver_password: str = ""
    sqlserver_stock_excluded_warehouses: str = "97,98"
    product_image_source: str = "auto"
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
