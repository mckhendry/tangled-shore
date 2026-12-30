#!/usr/bin/env python3
"""Check a finished brand folder. Prints one FAIL line per problem, naming the file; exits 1 on any.

    python3 check_folder.py ~/brands/example
"""
import argparse
import base64
import binascii
import json
import os
import re
import sys
from html.parser import HTMLParser

import brandlib
import build_page

AGENTS_LIMIT = 2500
BLANK = re.compile(r"\{\{[^{}]*\}\}")
FILE_OR_ADDRESS = re.compile(r"\[[^\]]*\](?=\()|https?://[^\s,;]+|source/[^\s,;]+|[^\s,;()\[\]]+\.(?:pdf|docx?|xlsx?|pptx?|csv|txt|md|rtf|html?|css|png|jpe?g|gif|webp|svg|ai|eps|psd|pages|zip)\b", re.I)
OWNERS_FILE = re.compile(r"(?<![\w/.-])source/files/")  # not the same letters inside a web address
WHEN = re.compile(r"\b(?:19|20)\d\d\b|\b\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}\b")
NUMBER_DATE = re.compile(r"\b(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})\b")
MONTH = re.compile(r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?"
                   r"|nov(?:ember)?|dec(?:ember)?)\Z", re.I)
NOT_A_NAME = re.compile(r"(?:mon|tue|wed|thu|fri|sat|sun|(?:mon|tues|wednes|thurs|fri|satur|sun)day|a|an|and|as|at|by|confirmed|file|from|in|of|on|page|said|same|says|see|the|st|nd|rd|th)\Z", re.I)


class Outside(HTMLParser):
    """Everything in a page that would load, run or send something, or an embedded SVG that could."""

    LINKS = ("src", "srcset", "poster", "data", "background", "action", "formaction", "ping", "manifest")

    def __init__(self, text):
        super().__init__()
        self.found, self.in_style, self.images = [], False, 0
        self.feed(text)
        self.close()

    def css(self, text):
        for url in re.findall(r"url\(\s*[\"']?\s*([^\"')]*)", text, re.I):
            self.address(url, "a style")
        if re.search(r"@import|\\", text, re.I):  # a backslash can spell url( or @import another way
            self.found.append("a style with @import or an escape")

    def address(self, value, what):
        value = value.strip()
        if value.startswith("#") or not value:
            return
        if not value.lower().startswith("data:"):
            self.found.append("%s loads %s" % (what, value[:80]))
        elif re.match(r"data:image/svg\+xml", value, re.I):
            try:
                data = base64.b64decode(value.partition(",")[2], validate=True)
            except (binascii.Error, ValueError):
                data = b"<script"  # not the form build_page.py writes, so not trusted
            if brandlib.svg_is_unsafe(data):
                self.found.append("%s embeds an SVG that can't be cleared as a plain drawing (it may hold script, animation or an outside address)" % what)

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "iframe", "frame", "object", "embed", "base"):
            self.found.append("it holds a <%s>" % tag)
        self.in_style = tag == "style"
        for key, value in attrs:
            value = value or ""
            if key in self.LINKS or (key in ("href", "xlink:href") and tag not in ("a", "area")):
                self.address(value, "<%s>" % tag)
            elif key == "style":
                self.css(value)
            elif key.startswith("on") or value.strip().lower().startswith("javascript:"):
                self.found.append("<%s> runs script" % tag)
            elif key == "http-equiv" and value.lower() == "refresh":
                self.found.append("it sends the reader to another page")
            if tag == "img" and key == "src":
                self.images += 1

    def handle_endtag(self, tag):
        self.in_style = False

    def handle_data(self, text):
        if self.in_style:
            self.css(text)


def table_rows(text, header):
    """Every row after the heading row that starts with header, as lists of cells. A gap or a line between them hides none."""
    rows, inside = [], False
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
        if cells[0].lower() == header:
            inside = True
        elif inside and not all(re.match(r":?-+:?\Z", c) for c in cells):
            rows.append(cells)
    return rows


def source_problem(source, status, known):
    """What is wrong with where an entry says it came from, or None. known is what the pull read: {address or file: address}."""
    if status not in brandlib.STATUSES:
        return "has the unknown status %r (use %s)" % (status, ", ".join(brandlib.STATUSES))
    if not source:
        return "has no source"
    if status in ("from-site", "conflict"):
        named = {known[k] for k in known if re.search(r"(?<![^\s,;()<>`\[\]])%s(?=[,;()<>`\[\]]*(?:\s|\Z))" % re.escape(k), source)}
        if not named:
            return "names no page or file the pull read: %r" % source
        if status == "conflict" and len(named) < 2 and "same page" not in source.lower():
            return "is a conflict, so it must name both pages or files that disagree, or the one place and the words same page: %r" % source
    return None


def fact_problem(source, status, known, files):
    """What is wrong with where a fact came from, or None. files is what source/files/ holds, in the shape of known.

    For a confirmed fact it looks for a year or a date, and for a word that isn't a file, an address, a link or part of the date. One
    month word belongs to the date unless the date is all numbers; another can be a name, such as June. It can't tell whether
    a word is a person, and it takes the second month of two written dates for a name."""
    if status == "from-site" and OWNERS_FILE.search(source):
        return "names one of the owner's files, so it can't be from-site: use conflict when the two disagree, or name the page alone"\
            " when they agree, or use hold when only the file says it: %r" % source
    problem = source_problem(source, status, dict(known, **files) if status == "conflict" else known)
    if problem:
        return problem
    rest = source
    for file in sorted(files, key=len, reverse=True):
        rest = re.sub(re.escape(file) + r"(?![\w-]|\.\w)", " ", rest)
    if OWNERS_FILE.search(rest):
        return "names a file that isn't in source/files/: %r" % source
    rest = FILE_OR_ADDRESS.sub(" ", rest)
    words = [w for w in re.findall(r"[^\W\d_]+", rest) if not NOT_A_NAME.match(w)]
    months = sum(1 for w in words if MONTH.match(w))
    spare = months if NUMBER_DATE.search(rest) else months - 1  # one month belongs to the date, unless the date is all numbers
    if status == "confirmed" and not (WHEN.search(rest) and (len(words) > months or spare > 0)):
        return ("is confirmed, so its source must also say who confirmed it and when: add the person's name, then the full date, "
                "such as 'Ada, January 31, 2026': %r" % source)
    return None


def check(folder):
    """[(file, problem)], empty when the folder is right."""
    bad = []
    texts = {}
    for name in brandlib.FILES:
        try:
            texts[name] = brandlib.read(folder, name)
        except OSError:
            bad.append((name, "is missing"))
        except UnicodeDecodeError:
            bad.append((name, "is not UTF-8 text"))
    for name in brandlib.IMAGE_FOLDERS + ("source",):
        if not os.path.isdir(os.path.join(folder, name)):
            bad.append((name + "/", "is missing"))
    for name, text in texts.items():
        blank = BLANK.search(text)
        if blank and not name.startswith("source/"):
            bad.append((name, "has a blank left to fill: %s" % blank.group()[:80]))

    agents = texts.get("AGENTS.md", "")
    if len(agents) >= AGENTS_LIMIT:
        bad.append(("AGENTS.md", "is %d characters; it must stay under %d" % (len(agents), AGENTS_LIMIT)))
    named = re.findall(r"`([^`\s]+)`", agents) + re.findall(r"\]\(([^)\s]+)\)", agents)
    for path in dict.fromkeys(named):
        if ("/" in path or re.search(r"\.\w{2,4}\Z", path)) and "://" not in path and not os.path.exists(os.path.join(folder, path)):
            bad.append(("AGENTS.md", "names %s, which doesn't exist" % path))
    if "CLAUDE.md" in texts and texts["CLAUDE.md"].strip() != brandlib.CLAUDE_MD.strip():
        bad.append(("CLAUDE.md", "must hold one line, @AGENTS.md"))

    known = {}
    try:
        inventory = json.loads(texts.get("source/inventory.json", "{}"))
        for file in [i.get(k) for key in ("pages", "stylesheets", "images") for i in inventory.get(key, []) for k in ("file", "text_file")]:
            if file and not os.path.isfile(os.path.join(folder, file)):
                bad.append((file, "is missing; the pull saved it as evidence"))
        known = {i[k]: i["url"] for key in ("pages", "stylesheets", "images") for i in inventory.get(key, []) for k in ("url", "file") if i.get("file")}
    except (ValueError, KeyError, TypeError, AttributeError):
        bad.append(("source/inventory.json", "can't be read as the pull wrote it"))

    tokens = None
    if "brand/tokens.json" in texts:
        try:
            tokens = brandlib.load_tokens(folder)
            wanted = brandlib.token_variables(tokens)
        except ValueError as e:
            bad.append(("brand/tokens.json", str(e)))
            tokens = None
    if tokens:
        written = dict(re.findall(r"^\s*(--[\w-]+): (.*);$", texts.get("brand/tokens.css", ""), re.M))
        for name in sorted(set(wanted) | set(written)):
            if "brand/tokens.css" in texts and wanted.get(name) != written.get(name):
                bad.append(("brand/tokens.css", "disagrees with tokens.json on %s: %s here, %s there" % (name, written.get(name), wanted.get(name))))
        for kind in ("colors", "fonts", "images"):
            for item in tokens[kind]:
                problem = source_problem(str(item.get("source", "")).strip(), item.get("status"), known)
                if problem:
                    bad.append(("brand/tokens.json", "%s %r %s" % (kind[:-1], item.get("name") or item.get("file"), problem)))
        listed = {str(i.get("file")) for i in tokens["images"]}
        held = {"%s/%s" % (f, n) for f in brandlib.IMAGE_FOLDERS if os.path.isdir(os.path.join(folder, f))
                for n in os.listdir(os.path.join(folder, f)) if not n.startswith(".")}
        for name in sorted(held):
            if name.lower().endswith(".svg"):
                with open(os.path.join(folder, name), "rb") as f:
                    if brandlib.svg_is_unsafe(f.read()):
                        bad.append((name, "can't be cleared as a plain drawing (it may hold script, animation or an outside address); use another format of it, or ask the owner for a clean one"))
        for name in sorted(listed - held):
            bad.append(("brand/tokens.json", "lists the picture %s, which isn't there" % name))
        for name in sorted(held - listed):
            bad.append((name, "isn't listed in brand/tokens.json, so nothing says where it came from"))

    if "facts/facts.md" in texts:
        rows = table_rows(texts["facts/facts.md"], "fact")
        if not rows:
            bad.append(("facts/facts.md", "has no table of facts"))
        files = {}
        for root, _, names in os.walk(os.path.join(folder, "source", "files")):
            for path in [os.path.relpath(os.path.join(root, n), folder).replace(os.sep, "/") for n in names if n != "list.json"]:
                files[path] = path
        for row in rows:
            fact, source, status = (row + ["", "", ""])[:3]
            problem = "has %d cells, not 3" % len(row) if len(row) != 3 else fact_problem(source, status.strip("`"), known, files)
            if problem:
                bad.append(("facts/facts.md", "the fact %r %s" % (fact[:60], problem)))

    if "brand-page.html" in texts:
        page = texts["brand-page.html"]
        for problem in dict.fromkeys(Outside(page).found):
            bad.append(("brand-page.html", problem))
    if tokens:
        try:
            for name, now in zip(("brand/tokens.css", "brand-page.html"), build_page.render(folder)):
                if name in texts and texts[name] != re.sub("\r\n?", "\n", now):  # as reading a file turns them
                    bad.append((name, "isn't what the folder's files make now; run build_page.py again"))
        except (OSError, ValueError) as e:
            bad.append(("brand-page.html", "can't be built again to compare: %s" % e))
    return bad


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("folder", help="the brand folder")
    folder = os.path.abspath(os.path.expanduser(ap.parse_args().folder))
    bad = check(folder)
    for name, problem in bad:
        print("FAIL %s: %s" % (name, problem))
    print("FAIL %d problems in %s" % (len(bad), folder) if bad else "PASS %s" % folder)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
