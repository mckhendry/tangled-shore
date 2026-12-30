#!/usr/bin/env python3
"""Write brand/tokens.css and brand-page.html from the brand folder's own files.

    python3 build_page.py ~/brands/example

Run it again after any change to brand/tokens.json, brand/voice.md or the pictures. The page is one
file: pictures are embedded, nothing is loaded from anywhere, and it holds no script.
"""
import argparse
import base64
import html
import os
import re
import sys

import brandlib

MAX_EMBED = 2_500_000  # bytes of one picture; a larger one is named on the page, not shown
MAX_PHOTOS = 8

STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#fff;color:#1c1c1c;font:16px/1.55 var(--body);overflow-wrap:break-word}
header,section{max-width:60rem;margin:0 auto;padding:2rem 1.25rem}
header{border-top:.5rem solid var(--lead)}
h1,h2,h3{font-family:var(--head);line-height:1.2;margin:0 0 .75rem}
h1{font-size:2rem}h2{font-size:1.5rem}h3{font-size:1.1rem;margin-top:1.5rem}
section{border-top:1px solid #ddd}
.grid{display:grid;gap:1rem;grid-template-columns:repeat(auto-fill,minmax(min(100%,15rem),1fr))}
figure{margin:0}figcaption,.small{font-size:.875rem;color:#555}
.tile{display:flex;align-items:center;justify-content:center;min-height:10rem;padding:1.25rem;border:1px solid #ddd}
.tile.dark{background:#1c1c1c}
.tile img{max-width:100%;max-height:12rem}
.photo{display:block;width:100%;height:auto}
.swatch{height:6rem;border:1px solid #ddd}
code{font:600 1rem/1.5 ui-monospace,Menlo,Consolas,monospace}
.sample{font-size:1.75rem;line-height:1.25;margin:.25rem 0}
"""


def esc(text):
    return html.escape(str(text), quote=True)


def inline(text):
    """Bold and code from Markdown; a link keeps its words and shows its address as text."""
    text = esc(re.sub(r"\[([^\]]*)\]\(([^)\s]*)\)", r"\1 (\2)", text))
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    return re.sub(r"`([^`]+)`", r"<span>\1</span>", text)


def markdown(text):
    """Headings, bullets, numbers, quotes and paragraphs: what voice.md uses."""
    out, listing, para = [], None, []

    def flush():
        nonlocal listing
        if para:
            out.append("<p>%s</p>" % inline(" ".join(para)))
            para.clear()
        if listing:
            out.append("</%s>" % listing)
            listing = None

    for line in text.splitlines():
        heading = re.match(r"(#{1,6})\s+(.*)", line)
        item = re.match(r"\s*(?:([-*+])|\d+[.)])\s+(.*)", line)
        if heading or not line.strip():
            flush()
            if heading and len(heading.group(1)) > 1:
                out.append("<h3>%s</h3>" % inline(heading.group(2)))
        elif item:
            kind = "ul" if item.group(1) else "ol"
            if listing != kind:
                flush()
                out.append("<%s>" % kind)
                listing = kind
            out.append("<li>%s</li>" % inline(item.group(2)))
        elif listing and line[0].isspace():
            out[-1] = out[-1][:-5] + " " + inline(line.strip()) + "</li>"
        else:
            if listing:
                flush()
            para.append(line.strip().lstrip("> "))
    flush()
    return "\n".join(out)


def embed(folder, image):
    """(img tag or None, why there is none)."""
    name = str(image.get("file", ""))
    path = os.path.join(folder, name)
    if not os.path.realpath(path).startswith(os.path.realpath(os.path.join(folder, "brand")) + os.sep) or not os.path.isfile(path):
        raise ValueError("names %r, which is not a file under brand/" % name)
    mime = brandlib.MIME.get(os.path.splitext(name)[1].lower())
    if not mime:
        raise ValueError("names %r, which is not a kind of picture a browser shows" % name)
    with open(path, "rb") as f:
        data = f.read()
    if len(data) > MAX_EMBED:
        return None, "too large to show here"
    if mime == "image/svg+xml" and brandlib.svg_is_unsafe(data):
        return None, "not shown: this SVG can't be cleared as a plain drawing (it may hold script, animation or an outside address)"
    return "data:%s;base64,%s" % (mime, base64.b64encode(data).decode("ascii")), None


def pictures(folder, images, tile):
    out = []
    for image in images:
        data, why = embed(folder, image)
        alt = esc(image.get("alt", ""))
        if not data:
            shown = '<div class="tile"><span class="small">%s</span></div>' % esc(why)
        elif tile:
            shown = '<div class="tile%s"><img src="%s" alt="%s"></div>' % (" dark" if image.get("background") == "dark" else "", data, alt)
        else:
            shown = '<img class="photo" src="%s" alt="%s">' % (data, alt)
        out.append("<figure>%s<figcaption>%s<br>%s</figcaption></figure>" % (shown, alt, esc(image.get("file", ""))))
    return '<div class="grid">%s</div>' % "\n".join(out) if out else ""


def render(folder):
    """(tokens.css, brand-page.html) as the folder's own files make them now. Writes nothing."""
    tokens = brandlib.load_tokens(folder)
    variables = brandlib.token_variables(tokens)
    css = ("/* Made from tokens.json by build_page.py. Change tokens.json, then run it again. */\n:root {\n%s\n}\n"
           % "\n".join("  %s: %s;" % v for v in variables.items()))
    company = esc(tokens.get("company", ""))
    colors, fonts = tokens["colors"], tokens["fonts"]
    stack = [f["stack"] for f in fonts] or ["system-ui, sans-serif"]

    def face(use, place):
        """The stack named for this use, else the one in this place."""
        return next((f["stack"] for f in fonts if use == f["name"]), stack[place])

    lead = colors[0]["value"] if colors else "#1c1c1c"
    groups = {kind: [i for i in tokens["images"] if str(i.get("file", "")).startswith("brand/%s/" % kind)]
              for kind in ("logos", "icons", "photos")}
    swatches = "\n".join('<figure><div class="swatch" style="background:%s"></div><code>%s</code><figcaption>%s: %s</figcaption></figure>'
                         % (c["value"], c["value"], esc(c["name"]), esc(c.get("use", ""))) for c in colors)
    samples = "\n".join('<div><p class="sample" style="font-family:%s">%s Aa Bb Cc 123</p><p class="small">%s: %s</p></div>'
                        % (esc(f["stack"]), esc(f.get("family", f["name"])), esc(f["name"]), esc(f.get("use", ""))) for f in fonts)
    none = '<p class="small">None found. See facts/questions.md.</p>'
    photos = groups["photos"]
    more = '<p class="small">%d more in brand/photos/.</p>' % (len(photos) - MAX_PHOTOS) if len(photos) > MAX_PHOTOS else ""
    return css, f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">
<title>{company} brand</title>
<style>:root{{--lead:{lead};--head:{face('heading', 0)};--body:{face('body', -1)}}}{STYLE}</style>
</head>
<body>
<header><h1>{company}</h1><p>The brand on one page. Facts and open questions are in the facts folder.</p></header>
<section id="logo"><h2>Logo</h2>{pictures(folder, groups["logos"], True) or none}{"<h3>Icons</h3>" + pictures(folder, groups["icons"], True) if groups["icons"] else ""}</section>
<section id="colors"><h2>Colors</h2><div class="grid">{swatches}</div>{"" if colors else none}</section>
<section id="type"><h2>Type</h2>{samples or none}<p class="small">A font shows as itself only on a device that has it. Otherwise you see its fallback.</p></section>
<section id="voice"><h2>Voice</h2>{markdown(brandlib.read(folder, "brand", "voice.md"))}</section>
<section id="photos"><h2>Photos</h2>{pictures(folder, photos[:MAX_PHOTOS], False) or none}{more}</section>
</body>
</html>
"""


def build(folder):
    """Write both files; return the names of pictures the page could not show."""
    css, page = render(folder)
    brandlib.write(css, folder, "brand", "tokens.css")
    brandlib.write(page, folder, "brand-page.html")
    return ["%s: %s" % (i["file"], embed(folder, i)[1]) for i in brandlib.load_tokens(folder)["images"] if embed(folder, i)[1]]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("folder", help="the brand folder")
    folder = os.path.abspath(os.path.expanduser(ap.parse_args().folder))
    try:
        missing = build(folder)
    except (OSError, ValueError, KeyError) as e:
        print("STOPPED: brand/tokens.json or brand/voice.md: %s" % e, file=sys.stderr)
        return 2
    for name in missing:
        print("NOT SHOWN %s" % name)
    print("BUILT %s and brand/tokens.css" % os.path.join(folder, "brand-page.html"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
