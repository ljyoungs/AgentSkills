"""Member-only safe rich reading; original source remains unchanged.

Markdown/HTML is parsed by markdown-it-py and sanitized with nh3. Images are
never fetched from imported URLs: only a unique, reviewed local attachment can
be referenced. No embedded script, style, form, iframe, SVG or event handler.
"""
from collections import Counter
from html import escape
from html.parser import HTMLParser
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt
import nh3

MARKDOWN = MarkdownIt("commonmark", {"html": True, "breaks": True}).enable(["table", "strikethrough"])
TAGS = {"p","br","h1","h2","h3","h4","h5","h6","ul","ol","li","blockquote","pre","code","strong","b",
        "em","i","s","del","hr","table","thead","tbody","tfoot","tr","th","td","a","span","div","figure",
        "figcaption","details","summary","dl","dt","dd","sub","sup","mark","u"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}


def safe_link(tag, attribute, value):
    if tag == "a" and attribute == "href":
        try:
            parsed = urlsplit(value)
            if parsed.scheme not in {"http","https"} or not parsed.hostname or parsed.username or parsed.password:
                return None
        except ValueError:
            return None
    if tag == "span" and attribute == "data-reader-image":
        return value if value.isascii() and value.isdigit() else None
    return value


class ImageReferences(HTMLParser):
    def __init__(self, resources):
        super().__init__(convert_charrefs=False)
        self.output = []
        self.images = {}
        names = Counter(r["name"] for _, r in resources if r.get("file"))
        self.by_name = {
            r["name"]: index for index, r in resources if r.get("file")
            and names[r["name"]] == 1 and PurePosixPath(r["name"]).suffix.lower() in IMAGE_SUFFIXES
        }

    def image(self, attrs):
        fields = dict(attrs)
        src = fields.get("src") or ""
        alt = (fields.get("alt") or "原文图片")[:200]
        name = ""
        try:
            if src.startswith("resource:"):
                name = unquote(src[len("resource:"):])
            else:
                u = urlsplit(src)
                if not u.scheme and not u.netloc and not u.query and not u.fragment:
                    raw = unquote(u.path)
                    if raw and not raw.startswith("/") and "\\" not in raw and ".." not in PurePosixPath(raw).parts:
                        name = PurePosixPath(raw).name
        except ValueError:
            pass
        index = self.by_name.get(name)
        if index is None:
            self.output.append("<span>［原文图片未关联可交付附件："+escape(alt)+"］</span>")
        else:
            self.images[index] = name
            self.output.append(f'<span data-reader-image="{index}">［{escape(alt)}］</span>')

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            self.image(attrs)
        else:
            self.output.append(self.get_starttag_text())

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag != "img":
            self.output.append("</"+tag+">")

    def handle_data(self, data):
        self.output.append(data)

    def handle_entityref(self, name):
        self.output.append("&"+name+";")

    def handle_charref(self, name):
        self.output.append("&#"+name+";")


def reading_view(item_id, content, eligible_resources):
    """Return sanitized presentation and authorized inline-resource references.

    Caller has already checked membership, item visibility, and source rights.
    Do not pass unapproved resource entries or private storage paths to clients.
    """
    parser = ImageReferences(eligible_resources)
    parser.feed(MARKDOWN.render(content))
    parser.close()
    html = nh3.clean("".join(parser.output), tags=TAGS,
                     clean_content_tags={"script","style","iframe","object","embed","svg","math","template"},
                     attributes={"a":{"href","title"}, "span":{"data-reader-image"}, "td":{"colspan","rowspan"},
                                 "th":{"colspan","rowspan"}, "ol":{"start"}, "details":{"open"}},
                     attribute_filter=safe_link,
                     url_schemes={"http","https"},
                     link_rel="noopener noreferrer",
                     set_tag_attribute_values={"a":{"target":"_blank"}})
    # A crafted raw span cannot fetch an unapproved resource. It must also appear
    # in the server-generated mapping, which contains only unique allowed files.
    return {"html": html, "images":[{"index":i,"name":name,
                    "download_path":f"/intelligence/{item_id}/resources/{i}/download"}
                    for i,name in parser.images.items()]}
