"""What the three brand-folder scripts share: the folder's tree, the statuses and the SVG test."""
import html
import json
import os
import re

TEMPLATES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates")

# Every file and folder a finished brand folder holds.
FILES = (
    "START-HERE.md", "AGENTS.md", "CLAUDE.md", "brand-page.html",
    "brand/rules.md", "brand/voice.md", "brand/fonts.md", "brand/tokens.json", "brand/tokens.css",
    "facts/facts.md", "facts/questions.md", "inbox/README.md", "made/README.md", "source/inventory.json",
)
IMAGE_FOLDERS = ("brand/logos", "brand/icons", "brand/photos")
CLAUDE_MD = "@AGENTS.md\n"
STATUSES = ("from-site", "confirmed", "conflict", "hold")

COLOR_NAME = re.compile(r"[a-z][a-z0-9-]*\Z")
COLOR_VALUE = re.compile(r"#[0-9a-f]{6}(?:[0-9a-f]{2})?\Z")
# Names with commas between them. Inside quotes anything but what could end the name, the value or the style block.
_FONT = r"""(?:"[^"\\<;{}\x00-\x1f]+"|'[^'\\<;{}\x00-\x1f]+'|[\w-]+(?: +[\w-]+)*)"""
FONT_STACK = re.compile(r" *%s(?: *, *%s)* *\Z" % (_FONT, _FONT))

MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
        ".webp": "image/webp", ".avif": "image/avif", ".ico": "image/x-icon", ".svg": "image/svg+xml"}


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


def write(text, *parts):
    with open(os.path.join(*parts), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def load_tokens(folder):
    """tokens.json as a dict whose colors, fonts and images are lists of dicts, or ValueError."""
    data = json.loads(read(folder, "brand", "tokens.json"))
    if not isinstance(data, dict):
        raise ValueError("is not a JSON object")
    for key in ("colors", "fonts", "images"):
        if not isinstance(data.get(key), list) or not all(isinstance(x, dict) for x in data[key]):
            raise ValueError("%r is not a list of objects" % key)
    return data


def token_variables(tokens):
    """{CSS variable name: value} for tokens.css. ValueError names an entry that can't be written safely."""
    out = {}
    for prefix, items, key, shape in (("--color-", tokens["colors"], "value", COLOR_VALUE),
                                      ("--font-", tokens["fonts"], "stack", FONT_STACK)):
        for item in items:
            name, value = str(item.get("name", "")), str(item.get(key, ""))
            if not COLOR_NAME.match(name):
                raise ValueError("name %r must be lowercase letters, digits and hyphens" % name)
            if not shape.match(value):
                raise ValueError("%s %r has a %s that isn't usable: %r" % (prefix.strip("-"), name, key, value))
            if prefix + name in out:
                raise ValueError("name %r is used twice" % name)
            out[prefix + name] = value
    return out


def unescape(name):
    """A CSS name with its backslash escapes read."""
    def one(m):
        code = int(m.group(1), 16) if m.group(1) else 0
        return m.group(2) or (chr(code) if 0 < code < 0x110000 and not 0xD800 <= code < 0xE000 else "\ufffd")
    return re.sub(r"\\(?:([0-9a-fA-F]{1,6})\s?|(.))", one, name)


_ACTIVE = re.compile(
    r"<\s*(?:[\w.-]+:)?(?:script|foreignObject|iframe|object|embed|handler|set|animate\w*)\b"
    r"|[\s\"'/]on[a-z]+\s*=|javascript:|<!ENTITY|<\?xml-stylesheet|@import|image-set\(|[\s\"'/:]srcset\s*=", re.I)
_HREF = re.compile(r"(?:href|src)\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.I)
_URL = re.compile(r"url\(\s*[\"']?\s*([^\"')]*)", re.I)
_QUOTE = re.compile(r"(<!\[CDATA\[(?:.*?\]\]>|.*))|&(?:quot|apos|#0*3[49]|#x0*2[27]);", re.I | re.S)  # in CDATA, &quot; isn't a quote
_HARMLESS = re.compile(r"#|data:image/(?:png|jpe?g|gif|webp);|\Z", re.I)


def svg_is_unsafe(data):
    """True when an SVG holds script, animation or anything that reaches outside itself, or can't be read."""
    try:
        raw = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return True
    plain = html.unescape(raw)
    raw = _QUOTE.sub(lambda m: m.group(1) or '"', raw)
    for text in (raw, plain, unescape(plain)):  # CSS can spell url( with escapes
        if "\0" in text or _ACTIVE.search(text):
            return True
        links = [m.strip("\"'").strip() for m in _HREF.findall(text)] + _URL.findall(text)
        if any(not _HARMLESS.match(link) for link in links):
            return True
    return False
