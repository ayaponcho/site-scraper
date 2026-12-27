from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = "postgresql://postgres:postgres@localhost:5432/sendit"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    scrape_timeout_seconds: float = 30.0
    # Proxy HTTP(S) optionnel — si Gartner renvoie 403 depuis l'IP serveur (SCRAPE_HTTP_PROXY).
    scrape_http_proxy: str | None = None
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
    # Les deux viennent du .env du backend, qui signe les sessions.
    jwt_secret: str = ""
    linkedin_session_cookie_name: str = "tgm_session"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    # Backend Nest vu depuis ce conteneur (prod : http://app:3000). Vide : pas de fiche mission après un scrape.
    backend_interne_url: str = ""
    # Secret partagé avec le backend (header X-Cron-Secret), lu dans le même ../.env.
    linkedin_publish_cron_secret: str = ""
    # Application francetravail.io abonnée à « Offres d'emploi v2 » (app/scrapers/france_travail.py).
    france_travail_client_id: str = ""
    france_travail_client_secret: str = ""

    class Config:
        env_file = ".env"


settings = Settings()
