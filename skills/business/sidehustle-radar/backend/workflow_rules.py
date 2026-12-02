"""Pure workflow rules. Canonical identity is not a redistribution permission."""
import re
from urllib.parse import parse_qs, urlsplit, urlunsplit

PENDING_PREFIXES = ("来源摘录（待审核）：", "仅有公开标题；", "资料包待审核：")
# SQLite/PostgreSQL trim only spaces by default; match Python str.strip here.
SUMMARY_WHITESPACE = " \t\n\r\v\f\x1c\x1d\x1e\x1f\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"


def canonical_identity(value):
    if not value:
        return ""
    try:
        p = urlsplit(str(value))
        host = (p.hostname or "").lower()
        if p.scheme not in {"http", "https"} or not host or p.username or p.password:
            return ""
        if p.port not in (None, 443 if p.scheme == "https" else 80):
            return "url:" + urlunsplit((p.scheme, p.netloc.lower(), p.path, p.query, p.fragment))
        path = p.path.rstrip("/")
        if host in {"v2ex.com", "www.v2ex.com", "cn.v2ex.com"}:
            match = re.fullmatch(r"/t/(\d+)", path)
            if match:
                return "v2ex:" + match[1]
        if host == "news.ycombinator.com" and path == "/item":
            ids = parse_qs(p.query).get("id", [])
            if len(ids) == 1 and ids[0].isdigit():
                return "hn:" + ids[0]
        if host in {"github.com", "www.github.com"} and re.fullmatch(r"/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", path):
            return "github-repo:" + path.lower()
        if host in {"x.com", "www.x.com", "twitter.com", "www.twitter.com"}:
            match = re.fullmatch(r"/(?:i/web|[A-Za-z0-9_]+)/status/(\d+)", path)
            if match:
                return "x:" + match[1]
        if host in {"reddit.com", "www.reddit.com", "old.reddit.com"}:
            match = re.fullmatch(r"/r/[A-Za-z0-9_]+/comments/([a-z0-9]+)(?:/[^/]+)?", path)
            if match:
                return "reddit:" + match[1]
        if not path and not p.query:
            return ""
        # Unknown URLs retain scheme, query and fragment; do not collapse distinct pages.
        return "url:" + urlunsplit((p.scheme, p.netloc.lower(), p.path, p.query, p.fragment))
    except (ValueError, TypeError):
        return ""


def needs_edit(summary):
    return not str(summary or "").strip() or str(summary).lstrip().startswith(PENDING_PREFIXES)


def stage(status, summary):
    if status != "draft":
        return status
    return "organize" if needs_edit(summary) else "review"


def publication_issues(item, source):
    issues = []
    if not source or not source.allow_preview:
        issues.append("来源未允许公开展示")
    if needs_edit(item.summary):
        issues.append("请将待审核摘录或占位文字整理为准确的项目简介")
    if not str(item.title or "").strip():
        issues.append("标题不能为空")
    if item.has_tutorial and not (item.content or any(r.get("deliverable") for r in item.resources)):
        issues.append("完整教程必须有实际正文或已审核可交付资源")
    return issues
