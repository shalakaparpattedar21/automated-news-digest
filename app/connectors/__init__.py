from app.config import Settings, SourceConfig
from app.connectors.base import Connector, ConnectorResult, SourceStatus
from app.connectors.html_connector import HTMLConnector
from app.connectors.rss_connector import RSSConnector


def make_connector(cfg: SourceConfig, settings: Settings) -> Connector:
    if cfg.type == "rss":
        return RSSConnector(cfg, settings)
    if cfg.type == "html":
        return HTMLConnector(cfg, settings)
    raise ValueError(f"unknown source type: {cfg.type}")


__all__ = ["Connector", "ConnectorResult", "SourceStatus", "make_connector", "RSSConnector", "HTMLConnector"]
