"""vless:// link parsing and conversion to an Xray outbound."""

import base64
import hashlib
import json
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

from pydantic import BaseModel


class VlessLink(BaseModel):
    name: str
    address: str
    port: int
    user_id: str
    params: dict[str, str]

    @property
    def key(self) -> str:
        """Stable identifier that ignores the display name."""
        raw = json.dumps([self.address, self.port, self.user_id, sorted(self.params.items())])
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    @property
    def transport(self) -> str:
        return f"{self.params.get('type', 'tcp')}/{self.params.get('security', 'none')}"

    def to_outbound(self) -> dict[str, Any]:
        """Build the Xray outbound. Raises ValueError for unsupported options."""
        params = self.params
        network = params.get("type", "tcp")
        security = params.get("security", "none")
        path = params.get("path", "/")
        host = params.get("host", "")
        stream: dict[str, Any] = {"security": security}

        if network in ("tcp", "raw"):
            stream["network"] = "raw"
            if params.get("headerType") == "http":
                request: dict[str, Any] = {"path": path.split(",")}
                if host:
                    request["headers"] = {"Host": host.split(",")}
                stream["rawSettings"] = {"header": {"type": "http", "request": request}}
        elif network == "ws":
            stream["network"] = "ws"
            stream["wsSettings"] = {"path": path, "host": host}
        elif network == "httpupgrade":
            stream["network"] = "httpupgrade"
            stream["httpupgradeSettings"] = {"path": path, "host": host}
        elif network in ("xhttp", "splithttp"):
            stream["network"] = "xhttp"
            settings: dict[str, Any] = {"path": path, "host": host,
                                        "mode": params.get("mode", "auto")}
            if params.get("extra"):
                settings["extra"] = json.loads(params["extra"])
            stream["xhttpSettings"] = settings
        elif network == "grpc":
            stream["network"] = "grpc"
            stream["grpcSettings"] = {
                "serviceName": params.get("serviceName", ""),
                "authority": params.get("authority", ""),
                "multiMode": params.get("mode") == "multi",
            }
        else:
            raise ValueError(f"unsupported transport: {network}")

        server_name = params.get("sni") or host or self.address
        fingerprint = params.get("fp") or "chrome"
        if security == "tls":
            tls: dict[str, Any] = {"serverName": server_name, "fingerprint": fingerprint}
            if params.get("alpn"):
                tls["alpn"] = params["alpn"].split(",")
            if params.get("pcs"):
                tls["pinnedPeerCertSha256"] = params["pcs"]
            if params.get("vcn"):
                tls["verifyPeerCertByName"] = params["vcn"]
            stream["tlsSettings"] = tls
        elif security == "reality":
            reality: dict[str, Any] = {
                "serverName": server_name,
                "fingerprint": fingerprint,
                "publicKey": params.get("pbk", ""),
                "shortId": params.get("sid", ""),
                "spiderX": params.get("spx", ""),
            }
            if params.get("pqv"):
                reality["mldsa65Verify"] = params["pqv"]
            stream["realitySettings"] = reality
        elif security != "none":
            raise ValueError(f"unsupported security: {security}")

        user = {
            "id": self.user_id,
            "encryption": params.get("encryption") or "none",
            "flow": params.get("flow", ""),
        }
        return {
            "tag": "proxy",
            "protocol": "vless",
            "settings": {"vnext": [{"address": self.address, "port": self.port, "users": [user]}]},
            "streamSettings": stream,
        }


def parse_vless(uri: str) -> VlessLink:
    """Parse vless://uuid@host:port?params#name. Raises ValueError."""
    parts = urlsplit(uri.strip())
    if parts.scheme != "vless" or not parts.username or not parts.hostname or not parts.port:
        raise ValueError("malformed vless link")
    return VlessLink(
        name=unquote(parts.fragment) or f"{parts.hostname}:{parts.port}",
        address=parts.hostname,
        port=parts.port,
        user_id=unquote(parts.username),
        params=dict(parse_qsl(parts.query)),
    )


def decode_subscription(body: str) -> list[str]:
    """Return the lines of a plain or base64 encoded subscription."""
    text = body.strip()
    if "://" not in text:
        compact = "".join(text.split()).replace("-", "+").replace("_", "/")
        padded = compact + "=" * (-len(compact) % 4)
        text = base64.b64decode(padded, validate=True).decode("utf-8")
    return [line.strip() for line in text.splitlines() if line.strip()]
