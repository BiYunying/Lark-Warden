from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - dependency is optional at import time.
    load_dotenv = None


def _load_env_file() -> None:
    if load_dotenv is not None:
        load_dotenv()
        return

    if not os.path.exists(".env"):
        return
    with open(".env", "r", encoding="utf-8") as env_file:
        for line in env_file:
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, value = stripped.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)


_load_env_file()


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    return int(raw)


@dataclass(frozen=True)
class Settings:
    app_name: str = "Agent-Pilot"
    environment: str = "development"
    host: str = "127.0.0.1"
    port: int = 8000
    database_url: str = "sqlite:///./agent_pilot.db"
    base_url: str = "http://127.0.0.1:8000"
    mock_mode: bool = True
    allow_mock_user_auth: bool = True
    require_user_auth: bool = True

    feishu_app_id: str = ""
    feishu_app_secret: str = ""
    feishu_bot_name: str = "Agent-Pilot"
    feishu_bot_open_id: str = ""
    feishu_api_base_url: str = "https://open.feishu.cn"
    feishu_web_base_url: str = "https://www.feishu.cn"
    feishu_oauth_redirect_uri: str = "http://127.0.0.1:8000/api/feishu/oauth/callback"
    feishu_bot_first: bool = True
    feishu_enable_ws_listener: bool = True
    feishu_verification_token: str = ""
    feishu_encrypt_key: str = ""
    feishu_slides_create_uri: str = "/open-apis/slides_ai/v1/xml_presentations"
    feishu_slides_slide_create_uri: str = (
        "/open-apis/slides_ai/v1/xml_presentations/:xml_presentation_id/slide"
    )
    feishu_slides_slide_replace_uri: str = (
        "/open-apis/slides_ai/v1/xml_presentations/:xml_presentation_id/slide/replace"
    )
    feishu_slides_slide_get_uri: str = (
        "/open-apis/slides_ai/v1/xml_presentations/:xml_presentation_id/slide"
    )

    doubao_api_key: str = ""
    doubao_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    doubao_model: str = "doubao-2.0-pro"
    doubao_timeout_seconds: int = 30

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            environment=os.getenv("APP_ENVIRONMENT", cls.environment),
            host=os.getenv("APP_HOST", cls.host),
            port=_env_int("APP_PORT", cls.port),
            database_url=os.getenv("APP_DATABASE_URL", cls.database_url),
            base_url=os.getenv("APP_BASE_URL", cls.base_url),
            mock_mode=_env_bool("APP_MOCK_MODE", cls.mock_mode),
            allow_mock_user_auth=_env_bool(
                "APP_ALLOW_MOCK_USER_AUTH", cls.allow_mock_user_auth
            ),
            require_user_auth=_env_bool(
                "APP_REQUIRE_USER_AUTH", cls.require_user_auth
            ),
            feishu_app_id=os.getenv("FEISHU_APP_ID", ""),
            feishu_app_secret=os.getenv("FEISHU_APP_SECRET", ""),
            feishu_bot_name=os.getenv("FEISHU_BOT_NAME", cls.feishu_bot_name),
            feishu_bot_open_id=os.getenv("FEISHU_BOT_OPEN_ID", ""),
            feishu_api_base_url=os.getenv(
                "FEISHU_API_BASE_URL", cls.feishu_api_base_url
            ),
            feishu_web_base_url=os.getenv(
                "FEISHU_WEB_BASE_URL", cls.feishu_web_base_url
            ),
            feishu_oauth_redirect_uri=os.getenv(
                "FEISHU_OAUTH_REDIRECT_URI", cls.feishu_oauth_redirect_uri
            ),
            feishu_bot_first=_env_bool("FEISHU_BOT_FIRST", cls.feishu_bot_first),
            feishu_enable_ws_listener=_env_bool(
                "FEISHU_ENABLE_WS_LISTENER", cls.feishu_enable_ws_listener
            ),
            feishu_verification_token=os.getenv("FEISHU_VERIFICATION_TOKEN", ""),
            feishu_encrypt_key=os.getenv("FEISHU_ENCRYPT_KEY", ""),
            feishu_slides_create_uri=os.getenv(
                "FEISHU_SLIDES_CREATE_URI", cls.feishu_slides_create_uri
            ),
            feishu_slides_slide_create_uri=os.getenv(
                "FEISHU_SLIDES_SLIDE_CREATE_URI", cls.feishu_slides_slide_create_uri
            ),
            feishu_slides_slide_replace_uri=os.getenv(
                "FEISHU_SLIDES_SLIDE_REPLACE_URI", cls.feishu_slides_slide_replace_uri
            ),
            feishu_slides_slide_get_uri=os.getenv(
                "FEISHU_SLIDES_SLIDE_GET_URI", cls.feishu_slides_slide_get_uri
            ),
            doubao_api_key=os.getenv("DOUBAO_API_KEY", ""),
            doubao_base_url=os.getenv("DOUBAO_BASE_URL", cls.doubao_base_url),
            doubao_model=os.getenv("DOUBAO_MODEL", cls.doubao_model),
            doubao_timeout_seconds=_env_int(
                "DOUBAO_TIMEOUT_SECONDS", cls.doubao_timeout_seconds
            ),
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings.from_env()
