"""What the three brand-folder scripts share: the folder's tree, the statuses and the SVG test."""
import json
import os
import re
from xml.etree import ElementTree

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


_DECLARED = re.compile(r"<!(?:ENTITY|ATTLIST)|<\?xml-stylesheet", re.I)
_ACTIVE = re.compile(r"(?:script|foreignobject|iframe|object|embed|handler|set|animate\w*)\Z")
_CSS = re.compile(r"@import|image-set\(", re.I)
_URL = re.compile(r"url\((?=\s*[\"']?\s*([^\"')]{0,30}))", re.I)  # the start of each address, one inside another too
_HARMLESS = re.compile(r"#|data:image/(?:png|jpe?g|gif|webp);|\Z", re.I)


def svg_is_unsafe(data):
    """True when an SVG holds script, animation or anything that reaches outside itself, or can't be read."""
    try:
        text = data.decode("utf-8-sig")
        if _DECLARED.search(text):
            return True
        drawing = ElementTree.fromstring(text)
    except (UnicodeDecodeError, ElementTree.ParseError):
        return True
    for element in drawing.iter():
        space, _, name = element.tag.lower().rpartition("}")
        if space == "{http://www.w3.org/1999/xhtml" or _ACTIVE.match(name):
            return True
        styles = list(element.attrib.values())
        if name == "style":
            styles.append((element.text or "") + "".join(child.tail or "" for child in element))
        for attribute, value in element.attrib.items():
            if attribute == "{http://www.w3.org/XML/1998/namespace}base":
                attribute = "href"  # it changes where every other address points
            attribute = attribute.lower().rpartition("}")[2]
            if attribute.startswith("on") or attribute in ("href", "src", "srcset") and not _HARMLESS.match(value.strip()):
                return True
        for css in styles:
            for spelled in (css, unescape(css)):  # CSS can spell url( with escapes
                if _CSS.search(spelled) or not all(_HARMLESS.match(link) for link in _URL.findall(spelled)):
                    return True
    return False
