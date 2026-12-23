"""Render client-facing exports from the authoritative LITE state."""
import base64
import json
from pathlib import Path
from urllib.parse import quote, urlencode

SUBSCRIPTION_FILES = ("raw.txt", "xray.json", "clash.yaml")
SUBSCRIPTION_PREFIX = "/sub/"
SUBSCRIPTION_ROOT = Path("/var/www/xray-auto-lite-subscriptions")


def subscription_role(state):
    return "xhttp" if "xhttp" in state else "reality"


def connection_specs(state, client):
    if not client["enabled"]:
        return
    for role in ("reality", "xhttp"):
        if role not in state:
            continue
        data = state[role]
        q = {"encryption": "none", "sni": data["domain"], "fp": "firefox"}
        if role == "reality":
            q.update(security="reality", type="tcp",
                     flow="xtls-rprx-vision",
                     pbk=data["public_key"], sid=data["short_id"])
        else:
            q.update(security="tls", type="xhttp", mode="stream-one",
                     alpn="h2", path=data["path"])
        yield {
            "name": f'{client["name"]} - {role.upper()}',
            "uuid": client["uuid"],
            "host": data["domain"],
            "port": 443,
            "query": q,
        }


def share_link(spec):
    return (
        f'vless://{spec["uuid"]}@{spec["host"]}:{spec["port"]}?'
        f'{urlencode(spec["query"])}#{quote(spec["name"], safe="")}'
    )


def links(state, client):
    return [share_link(spec) for spec in connection_specs(state, client)]


def xray_profile(spec):
    q = spec["query"]
    settings = {"address": spec["host"], "port": spec["port"],
                "id": spec["uuid"], "encryption": q["encryption"]}
    stream = {"network": q["type"], "security": q["security"]}
    security = {"serverName": q["sni"], "fingerprint": q["fp"]}

    if q["security"] == "reality":
        settings["flow"] = q["flow"]
        stream["realitySettings"] = {
            **security,
            "password": q["pbk"],
            "shortId": q["sid"],
        }
    else:
        stream["tlsSettings"] = {
            **security,
            "alpn": q["alpn"].split(","),
        }
        stream["xhttpSettings"] = {
            "path": q["path"],
            "mode": q["mode"],
        }

    return {
        "remarks": spec["name"],
        "log": {"loglevel": "warning"},
        "inbounds": [
            {
                "tag": "socks",
                "listen": "127.0.0.1",
                "port": 10808,
                "protocol": "socks",
                "settings": {"auth": "noauth", "udp": True},
            },
            {
                "tag": "http",
                "listen": "127.0.0.1",
                "port": 10809,
                "protocol": "http",
            },
        ],
        "outbounds": [
            {
                "tag": "proxy",
                "protocol": "vless",
                "streamSettings": stream,
                "settings": settings,
            },
            {"tag": "direct", "protocol": "freedom"},
            {"tag": "block", "protocol": "blackhole"},
        ],
    }


def clash_proxy(spec):
    q = spec["query"]
    node = {
        "name": spec["name"],
        "type": "vless",
        "server": spec["host"],
        "port": spec["port"],
        "uuid": spec["uuid"],
        "udp": True,
        "network": q["type"],
        "tls": True,
        "servername": q["sni"],
        "client-fingerprint": q["fp"],
    }

    if q["security"] == "reality":
        node.update(flow=q["flow"])
        node["reality-opts"] = {
            "public-key": q["pbk"],
            "short-id": q["sid"],
            "support-x25519mlkem768": True,
        }
    else:
        node["alpn"] = q["alpn"].split(",")
        node["xhttp-opts"] = {
            "path": q["path"],
            "mode": q["mode"],
        }

    return node


def subscription_payloads(state, client):
    specs = list(connection_specs(state, client))
    if not specs:
        return {}

    raw = base64.b64encode(
        "\n".join(map(share_link, specs)).encode()
    ).decode()

    profiles = list(map(xray_profile, specs))
    nodes = list(map(clash_proxy, specs))

    clash = {
        "mixed-port": 7890,
        "allow-lan": False,
        "mode": "rule",
        "log-level": "warning",
        "proxies": nodes,
        "proxy-groups": [{
            "name": "PROXY",
            "type": "select",
            "proxies": [node["name"] for node in nodes],
        }],
        "rules": ["MATCH,PROXY"],
    }

    def dump(value):
        return json.dumps(value, ensure_ascii=False, indent=2) + "\n"

    return dict(zip(SUBSCRIPTION_FILES, (
        raw + "\n",
        dump(profiles[0] if len(profiles) == 1 else profiles),
        dump(clash),
    ), strict=True))


def subscription_urls(state, client):
    if not client["enabled"]:
        return {}

    role = subscription_role(state)
    prefix = (
        f'https://{state[role]["domain"]}{SUBSCRIPTION_PREFIX}'
        f'{client["subscription_token"]}/'
    )
    return {name: prefix + name for name in SUBSCRIPTION_FILES}
