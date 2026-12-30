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


# All that an SVG may hold and be called safe. A list of what is dangerous always misses a spelling; this one can only be too strict.
_PLAIN = re.compile(
    r"(?:svg|g|defs|symbol|use|switch|title|desc|metadata|style|path|rect|circle|ellipse|line|polyline|polygon|text|tspan|textPath"
    r"|image|clipPath|mask|marker|pattern|linearGradient|radialGradient|stop|filter|fe[A-Z][A-Za-z]+"
    r"|flowRoot|flowRegion|flowPara|flowSpan)\Z")
_NAMES = frozenset("""
    alignment-baseline alt amplitude azimuth background base-profile baseprofile basefrequency baseline-shift bias block-progression
    border clip clip-path clip-rule clippathunits color color-interpolation color-interpolation-filters color-rendering cursor cx cy d
    diffuseconstant direction display divisor dominant-baseline dx dy edgemode elevation enable-background exponent fill
    fill-opacity fill-rule filter filterunits flood-color flood-opacity focusable font-family font-feature-settings font-kerning
    font-size font-size-adjust font-stretch font-style font-variant font-variant-ligatures font-weight fr fx fy gradienttransform
    gradientunits height image-rendering in in2 intercept isolation itemprop k1 k2 k3 k4 kernelmatrix kernelunitlength kerning lang
    lengthadjust letter-spacing lighting-color limitingconeangle line-height marker marker-end marker-mid marker-start
    markerheight markerunits markerwidth mask mask-type maskcontentunits maskunits media method mix-blend-mode mode numoctaves
    offset opacity operator order orient origin overflow overflow-x overflow-y paint-order pathlength patterncontentunits
    patterntransform patternunits pointer-events points pointsatx pointsaty pointsatz preservealpha preserveaspectratio
    primitiveunits r radius refx refy result role rotate rx ry scale seed shape-padding shape-rendering slope spacing
    specularconstant specularexponent spreadmethod startoffset stddeviation stitchtiles stop-color stop-opacity stroke
    stroke-dasharray stroke-dashoffset stroke-linecap stroke-linejoin stroke-miterlimit stroke-opacity stroke-width style
    surfacescale systemlanguage tabindex tablevalues targetx targety text-align text-anchor text-decoration text-orientation
    text-rendering textlength title transform transform-origin type unicode-bidi values vector-effect version viewbox visibility
    white-space width word-spacing writing-mode x x1 x2 xchannelselector y y1 y2 ychannelselector z zoomandpan""".split())
_DECLARED = re.compile(r"(?i:<!(?:ENTITY|ATTLIST)|<\?xml-)|&(?!#|(?:amp|lt|gt|quot|apos);)")  # a browser may know names the parser drops
_CODING = re.compile(r"<\?xml[^>]*?\sencoding\s*=\s*[\"']([^\"']*)")
_LOCAL = r"#|data:image/(?:png|jpe?g|gif|webp);"
_LINK = re.compile(r"[ \t\r\n]*(?:%s|\Z)" % _LOCAL, re.I)
_CALL = re.compile(  # a function in a style, other than these
    r"(?<![\w-])(?!(?:rgba?|hsla?|hwb|(?:ok)?lab|(?:ok)?lch|color|matrix|translate[xy]?|scale[xy]?|rotate|skew[xy]?|var|calc|min|max|clamp"
    r"|blur|brightness|contrast|drop-shadow|grayscale|hue-rotate|invert|opacity|saturate|sepia|cubic-bezier|not|is|where|nth-child|media|url(?=\([ \t\r\n]*[\"']?(?:%s)))\()[\w-]+\(" % _LOCAL, re.I | re.A)


class _Drawing(ElementTree.TreeBuilder):
    def start_ns(self, prefix, address):
        if len(address) > 200:  # it is copied into every element's name, so a huge one takes minutes
            raise ElementTree.ParseError("a namespace address of %d characters" % len(address))


def parse_svg(text):
    """The root element. ElementTree.ParseError when it isn't whole XML."""
    return ElementTree.fromstring(text, ElementTree.XMLParser(target=_Drawing()))


def svg_is_unsafe(data):
    """False only when everything in an SVG is known to be a plain drawing that neither runs nor reaches outside itself."""
    try:
        text = data.decode("utf-8-sig")
        coding = _CODING.match(text)
        coding = coding.group(1).lower() if coding else "utf-8"
        if _DECLARED.search(text) or not (coding == "utf-8" or coding in ("us-ascii", "iso-8859-1", "windows-1252") and text.isascii()):
            return True  # read another way, the same bytes can be another drawing
        drawing = parse_svg(text)
    except (UnicodeDecodeError, ElementTree.ParseError):
        return True
    for element in drawing.iter():
        space, _, name = element.tag.rpartition("}")
        if space in ("{http://www.w3.org/1999/xhtml", "{http://www.w3.org/1998/Math/MathML"):
            return True  # any other namespace is an editor's own notes, which a browser passes over
        drawn = space in ("", "{http://www.w3.org/2000/svg")
        if drawn and not _PLAIN.match(name):
            return True
        styles = []
        for attribute, value in element.attrib.items():
            space, _, attribute = attribute.lower().rpartition("}")
            if (space, attribute) == ("{http://www.w3.org/xml/1998/namespace", "base"):
                return True
            if attribute in ("href", "src", "srcset"):
                if not _LINK.match(value):
                    return True
            elif not space and attribute not in ("id", "class") and not attribute.startswith(("aria-", "data-")):
                if attribute not in _NAMES and (drawn or attribute.startswith("on")):
                    return True
                styles.append(value)
        if name == "style":
            if len(element) or re.search(r"@(?!media\b)", element.text or "", re.I):
                return True
            styles.append(element.text or "")
        if any("\\" in css or _CALL.search(css) for css in styles):  # a backslash can spell any name another way
            return True
    return False
