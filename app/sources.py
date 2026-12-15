"""Bounded HTTPS reader with DNS pinning; never fetch URLs invented by the LLM."""

import asyncio
from html.parser import HTMLParser
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlsplit
import httpx


class UnsafeSource(ValueError):
    pass


def public_https(url):
    p = urlsplit(url)
    if p.scheme != "https" or not p.hostname or p.username or p.password or p.port not in (None, 443):
        raise UnsafeSource("Only public HTTPS sources are allowed")
    if p.hostname.lower() in {"localhost", "metadata.google.internal"}:
        raise UnsafeSource("Private host")
    try:
        if not ipaddress.ip_address(p.hostname).is_global:
            raise UnsafeSource("Private address")
    except ValueError as exc:
        if isinstance(exc, UnsafeSource):
            raise
    return p


async def resolve_public(host):
    addresses = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    ips = {row[4][0] for row in addresses}
    if not ips or any(not ipaddress.ip_address(ip).is_global for ip in ips):
        raise UnsafeSource("DNS resolved to a non-public address")
    return sorted(ips)[0]


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript"}:
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript"} and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def normalize(text):
    return re.sub(r"\s+", " ", text).strip().casefold()


class SafeSourceReader:
    def __init__(self, resolver=resolve_public, transport=None):
        self.resolver = resolver
        self.transport = transport

    async def read(self, url):
        async with asyncio.timeout(8):
            async with httpx.AsyncClient(
                timeout=5, follow_redirects=False, trust_env=False, transport=self.transport
            ) as client:
                for _ in range(4):
                    p = public_https(url)
                    host = p.hostname.encode("idna").decode("ascii")
                    ip = await self.resolver(host)
                    if not ipaddress.ip_address(ip).is_global:
                        raise UnsafeSource("Private address")
                    host_ip = f"[{ip}]" if ":" in ip else ip
                    target = f"https://{host_ip}{p.path or '/'}" + (f"?{p.query}" if p.query else "")
                    # The TCP destination is pinned to the validated IP. TLS still verifies original hostname.
                    async with client.stream(
                        "GET",
                        target,
                        headers={"Host": host, "User-Agent": "AgentDemo/0.1"},
                        extensions={"sni_hostname": host},
                    ) as response:
                        if response.status_code in {301, 302, 303, 307, 308}:
                            url = urljoin(url, response.headers.get("location", ""))
                            continue
                        response.raise_for_status()
                        if not any(
                            t in response.headers.get("content-type", "") for t in ["text/html", "text/plain"]
                        ):
                            raise UnsafeSource("Unsupported source content type")
                        chunks = []
                        size = 0
                        async for chunk in response.aiter_bytes():
                            size += len(chunk)
                            if size > 200000:
                                raise UnsafeSource("Source too large")
                            chunks.append(chunk)
                        parser = TextExtractor()
                        parser.feed(b"".join(chunks).decode("utf-8", errors="replace"))
                        return " ".join(parser.parts)[:25000], url
                raise UnsafeSource("Too many redirects")
