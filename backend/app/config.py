import re
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Device(BaseModel):
    owner: str = Field(min_length=1, max_length=128)
    targets: list[str] = Field(default_factory=lambda: ["relay_1"])


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="SYMBIOT_", extra="ignore", hide_input_in_errors=True)

    open_test_mode: bool = False
    mqtt_host: str = ""
    mqtt_port: int = Field(default=8883, ge=1, le=65535)
    mqtt_use_tls: bool = True
    mqtt_topic_prefix: str = Field(default="symbiot", pattern=r"^[A-Za-z0-9_-]{1,48}$")
    mqtt_username: str = ""
    mqtt_password: SecretStr = SecretStr("")
    mqtt_client_id: str = "symbiot-backend"
    mqtt_ca_file: str | None = None
    users: dict[str, SecretStr] = Field(default_factory=dict)
    auth_mode: Literal["oidc", "tokens"] = "oidc"
    oidc_issuer: str = ""
    oidc_audience: str = ""
    oidc_jwks_url: str = ""
    devices: dict[str, Device] = Field(default_factory=dict)
    allowed_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])
    storage_mode: Literal["local", "cloud"] = "local"
    local_database_url: str = "sqlite+aiosqlite:///./symbiot.db"
    cloud_database_url: SecretStr | None = None
    online_ttl: int = Field(default=30, ge=10, le=300)
    environment: Literal["development", "production"] = "development"
    https_only: bool = False
    serve_frontend: bool = False
    bind_host: str | None = None
    frontend_url: str = "http://localhost:3000"
    public_api_url: str = "http://localhost:8000"
    session_secret: SecretStr = SecretStr("")
    encryption_key: SecretStr = SecretStr("")
    oidc_client_id: str = ""
    oidc_client_secret: SecretStr = SecretStr("")
    oidc_metadata_url: str = ""
    hivemq_api_url: str = ""
    hivemq_org_id: str = ""
    hivemq_cluster_id: str = ""
    hivemq_api_token: SecretStr = SecretStr("")
    hivemq_plan: Literal["unconfigured", "starter", "enterprise"] = "unconfigured"
    broker_root_ca_file: str = ""
    api_root_ca_file: str = ""
    session_lifetime: int = Field(default=604800, ge=300, le=2592000)
    max_devices_per_user: int = Field(default=20, ge=1, le=1000)

    @model_validator(mode="after")
    def check_configuration(self):
        tokens = [value.get_secret_value() for value in self.users.values()]
        if any(len(token) < 32 for token in tokens) or len(tokens) != len(set(tokens)):
            raise ValueError("Use unique user tokens of at least 32 characters")
        for device_id, device in self.devices.items():
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", device_id):
                raise ValueError("Invalid device ID")
            if self.auth_mode == "tokens" and device.owner not in self.users:
                raise ValueError("Every device must have a configured owner")
            if not device.targets or any(not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", t) for t in device.targets):
                raise ValueError("Invalid command targets")
        if self.mqtt_host and ("://" in self.mqtt_host or "/" in self.mqtt_host or ":" in self.mqtt_host):
            raise ValueError("MQTT host must be a DNS hostname without scheme, path, or port")
        if self.mqtt_host and self.mqtt_use_tls and (not self.mqtt_username or not self.mqtt_password.get_secret_value()):
            raise ValueError("Backend MQTT credentials are required when TLS broker mode is enabled")
        if bool(self.mqtt_username) != bool(self.mqtt_password.get_secret_value()):
            raise ValueError("Provide both MQTT username and password or leave both empty")
        if self.open_test_mode and (self.environment != "development" or self.bind_host not in {None, "127.0.0.1", "localhost"} or self.https_only):
            raise ValueError("Open test mode requires a local development listener")
        if self.mqtt_host.rstrip(".").lower() == "broker.hivemq.com" and not self.open_test_mode:
            raise ValueError("The public test broker requires local open test mode")
        if self.environment == "production" and not self.mqtt_use_tls:
            raise ValueError("Production MQTT requires TLS")
        if not self.mqtt_use_tls:
            if not self.open_test_mode or self.environment != "development":
                raise ValueError("Plaintext MQTT is only available in local open test mode")
            if self.mqtt_username or self.mqtt_password.get_secret_value():
                raise ValueError("Do not send broker credentials over plaintext MQTT")
        if self.storage_mode == "cloud" and (
            not self.cloud_database_url
            or not self.cloud_database_url.get_secret_value().startswith("postgresql+psycopg://")
        ):
            raise ValueError("Cloud mode requires a postgresql+psycopg:// database URL")
        if not self.local_database_url.startswith("sqlite+aiosqlite://"):
            raise ValueError("Local mode requires a sqlite+aiosqlite:// database URL")
        if self.storage_mode == "cloud":
            query = parse_qs(urlsplit(self.cloud_database_url.get_secret_value()).query)
            if query.get("sslmode") != ["verify-full"]:
                raise ValueError("Cloud PostgreSQL must use sslmode=verify-full")
        for url in (self.oidc_issuer, self.oidc_jwks_url):
            if url and (urlsplit(url).scheme != "https" or not urlsplit(url).hostname):
                raise ValueError("OIDC URLs must use HTTPS")
        if any(len(origin) == 0 or origin == "*" for origin in self.allowed_origins):
            raise ValueError("Use explicit frontend origins")
        for url in (self.oidc_metadata_url, self.hivemq_api_url):
            if url and (urlsplit(url).scheme != "https" or not urlsplit(url).hostname):
                raise ValueError("Provider URLs must use HTTPS")
        if self.https_only:
            for origin in (self.frontend_url, self.public_api_url):
                parsed = urlsplit(origin)
                if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
                    raise ValueError("HTTPS preview requires public HTTPS frontend/API origins")
            if len(self.session_secret.get_secret_value()) < 32 or not self.encryption_key.get_secret_value():
                raise ValueError("HTTPS preview requires persistent session and encryption keys")
        if self.environment == "production":
            if self.storage_mode != "cloud" or not all(url.startswith("https://") for url in (self.frontend_url, self.public_api_url)):
                raise ValueError("Production requires PostgreSQL and HTTPS frontend/API origins")
            if len(self.session_secret.get_secret_value()) < 32 or not self.encryption_key.get_secret_value():
                raise ValueError("Production requires session and encryption secrets")
            if self.auth_mode == "tokens" or self.devices or self.open_test_mode:
                raise ValueError("Production cannot use development tokens, open test mode, or environment device registration")
        return self

    @property
    def database_url(self) -> str:
        if self.storage_mode == "cloud":
            assert self.cloud_database_url is not None
            return self.cloud_database_url.get_secret_value()
        return self.local_database_url
