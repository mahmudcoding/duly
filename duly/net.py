"""When this network's DNS cannot find a server, ask a public DNS instead.

Some home routers fail to look up some names (HeRo's, for one) while public DNS answers at once.
Then the sources stop with "nodename nor servname provided". Duly first asks the Mac's own DNS as
always; only when that fails does it ask Cloudflare (1.1.1.1), then Google (8.8.8.8), over HTTPS
by their addresses, and keeps the answer for its lifetime. The connection itself is unchanged
(the same server name, checked by HTTPS), so this only finds the way.
"""

from __future__ import annotations

import json
import socket
import time
import urllib.parse
import urllib.request

PUBLIC_DNS = ("https://1.1.1.1/dns-query", "https://8.8.8.8/resolve")
_system = socket.getaddrinfo
_found: dict[str, tuple[list[str], float]] = {}  # name -> (addresses, until)


def _ask_public(host: str) -> tuple[list[str], int]:
    for url in PUBLIC_DNS:
        try:
            query = urllib.parse.urlencode({"name": host, "type": "A"})
            req = urllib.request.Request(f"{url}?{query}", headers={"accept": "application/dns-json"})
            with urllib.request.urlopen(req, timeout=5) as r:
                answers = [a for a in json.loads(r.read()).get("Answer", []) if a.get("type") == 1]
            if answers:
                return [a["data"] for a in answers], min(int(a.get("TTL", 300)) for a in answers)
        except Exception:
            continue
    return [], 0


def getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    try:
        return _system(host, port, family, type, proto, flags)
    except socket.gaierror:
        if not isinstance(host, str) or host in ("localhost", "") or host.replace(".", "").isdigit():
            raise
        addresses, until = _found.get(host, ([], 0.0))
        if until < time.time():
            addresses, ttl = _ask_public(host)
            if not addresses:
                raise
            _found[host] = (addresses, time.time() + max(60, ttl))
            print(f"DNS: this network could not find {host}; public DNS says {', '.join(addresses)}", flush=True)
        return [info for ip in addresses for info in _system(ip, port, family, type, proto, flags)]


def install() -> None:
    socket.getaddrinfo = getaddrinfo
