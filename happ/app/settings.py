"""Settings: CLI flag > environment / .env (happ.config.<flag>) > default."""

import argparse
import os

from pydantic import BaseModel, Field

ENV_PREFIX = "happ.config."


class Settings(BaseModel):
    """Every field is available as --flag-name and as happ.config.flag-name."""

    links_file: str = Field("/config/links.txt", description="subscription URLs and vless:// links")
    state_file: str = Field("/app/state/subscriptions.json", description="subscription cache")
    proxy_port: int = Field(10808, description="HTTP+SOCKS proxy port inside the container")
    dashboard_port: int = Field(8080, description="dashboard port inside the container")
    public_proxy: str = Field("127.0.0.1:11808",
                              description="proxy address on the host, shown on the dashboard")

    ping_urls: str = Field(
        "https://www.gstatic.com/generate_204,"
        "https://cp.cloudflare.com/generate_204,"
        "https://www.youtube.com/generate_204",
        description="comma separated URLs requested through each tunnel",
    )
    ping_timeout: float = Field(6.0, description="seconds per ping request")
    ping_min_ok: int = Field(1, ge=1, description="how many ping URLs must answer")
    ping_concurrency: int = Field(16, ge=1, description="links pinged in parallel")
    ping_refresh: int = Field(300, ge=30, description="re-ping all links every N seconds")

    traffic_min_kb: int = Field(512, ge=1, description="data that must arrive to accept a link")
    traffic_seconds: int = Field(5, ge=1, description="duration of one traffic test")
    traffic_url: str = Field(
        "https://speed.cloudflare.com/__down?bytes=25000000",
        description="HTTP download used for the traffic test",
    )
    traffic_interval: int = Field(300, ge=30, description="seconds between traffic re-checks")
    iperf_server: str = Field("vkosarev.name", description="iperf3 server, empty to disable")
    iperf_port: int = Field(5201, description="iperf3 server port")

    health_interval: int = Field(30, ge=5, description="seconds between pings of the active link")
    health_failures: int = Field(3, ge=1, description="failed checks in a row before switching")
    rescan_delay: int = Field(60, ge=5, description="pause when no link works")

    subscription_refresh: int = Field(3600, ge=60, description="seconds between subscription updates")
    subscription_timeout: float = Field(20.0, description="subscription download timeout")
    user_agent: str = Field("v2rayNG/1.10.0", description="User-Agent for subscriptions")
    hwid: str = Field("", description="x-hwid header, for panels that require it")

    @property
    def ping_url_list(self) -> list[str]:
        return [url.strip() for url in self.ping_urls.split(",") if url.strip()]


def add_setting_flags(parser: argparse.ArgumentParser) -> None:
    for name, field in Settings.model_fields.items():
        parser.add_argument(
            f"--{name.replace('_', '-')}",
            dest=name,
            default=None,
            help=f"{field.description} (default: {field.default})".replace("%", "%%"),
        )


def load_settings(args: argparse.Namespace) -> Settings:
    values: dict[str, str] = {}
    for name in Settings.model_fields:
        cli_value = getattr(args, name, None)
        env_value = os.getenv(ENV_PREFIX + name.replace("_", "-"))
        value = cli_value if cli_value is not None else env_value
        if value is not None:
            values[name] = value
    return Settings.model_validate(values)
