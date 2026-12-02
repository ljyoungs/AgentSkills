"""Shared bounded feed retrieval for operator preview and scheduled collection."""
import ipaddress
import os
import socket
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urlsplit
import httpx
from defusedxml import ElementTree as ET

def allowed_feed(url):
    p = urlsplit(url)
    allowed = {x.strip().lower() for x in os.environ.get("RADAR_FEED_HOSTS", "").split(",") if x.strip()}
    if p.scheme != "https" or p.hostname not in allowed or p.username or p.password or p.port not in (None, 443):
        raise ValueError("Feed host is not explicitly authorized")
    # Reject obvious private/local destinations. Deploy the worker with network
    # egress controls as well: DNS can change between this check and connection.
    ips = {ipaddress.ip_address(x[4][0]) for x in socket.getaddrinfo(p.hostname, 443, type=socket.SOCK_STREAM)}
    if not ips or any(not ip.is_global for ip in ips):
        raise ValueError("Non-public feed destination")
    return url

def fetch_feed(url):
    payload = bytearray()
    started = time.monotonic()
    with httpx.Client(timeout=15, follow_redirects=False, trust_env=False) as c:
        with c.stream("GET", allowed_feed(url)) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes():
                if time.monotonic()-started > 60:
                    raise TimeoutError("Feed time limit")
                payload.extend(chunk)
                if len(payload) > 5*1024*1024:
                    raise ValueError("Feed size limit")
    return bytes(payload)

class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
    def handle_data(self, data):
        self.parts.append(data)

def plain(html):
    parser = TextExtractor()
    parser.feed(html or '')
    return ' '.join(' '.join(parser.parts).split())

def timestamp(s):
    if not s:
        return 0
    for parse in (parsedate_to_datetime, lambda v: datetime.fromisoformat(v.replace('Z', '+00:00'))):
        try:
            d = parse(s)
            if not d.tzinfo:
                d = d.replace(tzinfo=timezone.utc)
            return max(0, int(d.timestamp()))
        except (ValueError, TypeError, OverflowError):
            pass
    return 0

def parse_feed(payload, source_id, limit=50):
    root = ET.fromstring(payload)
    rows = []
    for node in root.iter():
        if node.tag.split('}')[-1] not in ('item', 'entry'):
            continue
        fields = {child.tag.split('}')[-1]: child for child in node}
        def val(*keys):
            for k in keys:
                e = fields.get(k)
                if e is not None:
                    text = ''.join(e.itertext()).strip() or e.get('href', '')
                    if text:
                        return text
            return ''
        # Atom may contain multiple links; prefer alternate HTML link.
        links = [e for e in node if e.tag.split('}')[-1] == 'link']
        link = next((e.get('href') or ''.join(e.itertext()).strip() for e in links
                     if e.get('rel', 'alternate') == 'alternate'), '')
        try:
            parts = urlsplit(link)
            origin = link if parts.scheme in ('http', 'https') and parts.hostname and not parts.username and not parts.password else None
        except ValueError:
            origin = None
        uid = val('guid', 'id') or origin or ''
        title = plain(val('title'))[:300]
        if not uid or len(uid) > 500 or not title:
            continue
        rows.append(dict(source_id=source_id, external_id=uid, source_url=origin, title=title,
                         summary=plain(val('description', 'summary'))[:2000] or title,
                         category='未分类', kind='signal', tags=[], content='', resources=[],
                         has_tutorial=False, published_at=timestamp(val('pubDate', 'published', 'updated'))))
        if len(rows) >= limit:
            break
    return rows

