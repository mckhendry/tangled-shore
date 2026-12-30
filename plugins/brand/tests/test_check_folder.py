#!/usr/bin/env python3
"""A finished brand folder passes the check, and each way of breaking it fails, naming the file.

Run from plugins/brand: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import base64
import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from made_up_site import BAD_SVG, SAFE_SVG, Site  # noqa: E402  (it puts the scripts on the path)

import brandlib  # noqa: E402
import build_page  # noqa: E402
import check_folder  # noqa: E402
import pull_site  # noqa: E402


def fill(folder, site):
    """Fill the blank files the way the skill says, for Juniper Kettle."""
    for name in brandlib.FILES:
        path = os.path.join(folder, name)
        if os.path.isfile(path) and not name.startswith("source/"):
            brandlib.write(re.sub(r"\{\{[^{}]*\}\}", "Juniper Kettle", brandlib.read(path)), path)
    images = {i["url"].rsplit("/", 1)[-1]: i for i in json.loads(brandlib.read(folder, "source/inventory.json"))["images"]}
    listed = []
    for picked, target in (("jk-main.png", "logos/logo-main.png"), ("mark.svg", "logos/mark.svg"), ("favicon.png", "icons/icon.png"),
                           ("tins.png", "photos/tins.png")):
        shutil.copyfile(os.path.join(folder, images[picked]["file"]), os.path.join(folder, "brand", target))
        listed.append({"file": "brand/" + target, "alt": "A <b>picture</b>", "background": "light", "source": images[picked]["url"], "status": "from-site"})
    tokens = {
        "company": "Juniper & Kettle",
        "colors": [{"name": "green", "value": "#2f5d50", "use": "Buttons", "source": site + "css/site.css", "status": "from-site"},
                   {"name": "clay", "value": "#d97742", "use": "Accents", "source": "Ada, December 2026", "status": "confirmed"}],
        "fonts": [{"name": "heading", "family": "Bitter", "stack": "'Bitter', Georgia, serif", "use": "Headings", "source": site + "css/site.css", "status": "from-site"}],
        "images": listed}
    brandlib.write(json.dumps(tokens), folder, "brand/tokens.json")
    brandlib.write("# Voice\n\n## How it sounds\n\n- **Slow:** no rush\n- Plain <script>x</script>\n\n## Real lines\n\n> \"Tea, slowly\"\n", folder, "brand/voice.md")
    brandlib.write("# Facts\n\n| Fact | Source | Status |\n|---|---|---|\n| Opened in 2011 | %sabout | from-site |\n"
                   "| Sells tea \\| tins | [home](%s) and [about](%sabout) | `conflict` |\n| Run by two people | Ada, December 2026 | confirmed |\n" % (site, site, site), folder, "facts/facts.md")
    build_page.build(folder)


class FinishedFolder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.good = os.path.join(cls.dir.name, "good")
        with mock.patch.object(pull_site, "MIN_DELAY", 0), Site() as site:
            pull_site.pull(site.url, cls.good, allow_loopback=True, say=lambda s: None)
        fill(cls.good, site.url)

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def setUp(self):
        self.folder = os.path.join(self.dir.name, "copy")
        shutil.copytree(self.good, self.folder)
        self.addCleanup(shutil.rmtree, self.folder)

    def change(self, name, old, new):
        text = brandlib.read(self.folder, name)
        self.assertIn(old, text)
        brandlib.write(text.replace(old, new, 1), self.folder, name)

    def tokens(self, edit):
        tokens = json.loads(brandlib.read(self.folder, "brand/tokens.json"))
        edit(tokens)
        brandlib.write(json.dumps(tokens), self.folder, "brand/tokens.json")

    def fails(self, name, words):
        bad = check_folder.check(self.folder)
        self.assertTrue(any(f == name and re.search(words, p) for f, p in bad), bad)
        return bad


class CheckTest(FinishedFolder):
    def test_a_finished_folder_passes(self):
        self.assertEqual(check_folder.check(self.folder), [])

    def test_the_command_prints_and_exits_by_the_result(self):
        for expected, word in ((0, "PASS"), (1, "FAIL made/README.md: is missing")):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), mock.patch.object(sys, "argv", ["check_folder.py", self.folder]):
                self.assertEqual(check_folder.main(), expected)
            self.assertIn(word, out.getvalue())
            if expected == 0:
                os.remove(os.path.join(self.folder, "made/README.md"))

    def test_each_missing_file(self):
        for name in brandlib.FILES:
            with self.subTest(name):
                shutil.move(os.path.join(self.folder, name), os.path.join(self.folder, "aside"))
                self.fails(name, "is missing")
                shutil.move(os.path.join(self.folder, "aside"), os.path.join(self.folder, name))

    def test_a_missing_picture_folder(self):
        shutil.rmtree(os.path.join(self.folder, "brand/icons"))
        self.fails("brand/icons/", "is missing")

    def test_the_blank_files_fail_in_every_file_that_has_blanks(self):
        for root, _, files in os.walk(brandlib.TEMPLATES):
            for file in files:
                name = os.path.relpath(os.path.join(root, file), brandlib.TEMPLATES)
                if "{{" in brandlib.read(root, file):
                    with self.subTest(name):
                        kept = brandlib.read(self.folder, name)
                        shutil.copyfile(os.path.join(root, file), os.path.join(self.folder, name))
                        self.fails(name, "blank left to fill")
                        brandlib.write(kept, self.folder, name)

    def test_a_path_agents_md_names_that_is_not_there(self):
        self.change("AGENTS.md", "`brand/voice.md`", "`brand/tone.md`")
        self.fails("AGENTS.md", "brand/tone.md, which doesn't exist")

    def test_agents_md_over_its_limit(self):
        text = brandlib.read(self.folder, "AGENTS.md")
        brandlib.write(text + "x" * (2499 - len(text)), self.folder, "AGENTS.md")
        self.assertEqual(check_folder.check(self.folder), [])
        brandlib.write(text + "x" * (2500 - len(text)), self.folder, "AGENTS.md")
        self.fails("AGENTS.md", "must stay under 2500")

    def test_claude_md_must_load_agents_md(self):
        brandlib.write("Read this.\n", self.folder, "CLAUDE.md")
        self.fails("CLAUDE.md", "one line")

    def test_tokens_that_disagree(self):
        self.change("brand/tokens.css", "#2f5d50", "#2f5d51")
        self.fails("brand/tokens.css", "--color-green: #2f5d51 here, #2f5d50 there")

    def test_a_token_only_one_side_has(self):
        self.change("brand/tokens.css", ":root {", ":root {\n  --color-extra: #000000;")
        self.fails("brand/tokens.css", "--color-extra")
        self.tokens(lambda t: t["colors"].append(dict(t["colors"][0], name="moss")))
        self.fails("brand/tokens.css", "--color-moss: None here")

    def test_tokens_that_would_break_out_of_the_style(self):
        for key, field, value in (("colors", "value", "red;}</style>"), ("colors", "name", "a b"), ("fonts", "stack", "x;}*{color:red")):
            with self.subTest(value):
                kept = brandlib.read(self.folder, "brand/tokens.json")
                self.tokens(lambda t: t[key][0].update({field: value}))
                self.fails("brand/tokens.json", re.escape(value))
                with self.assertRaises(ValueError):
                    build_page.build(self.folder)
                brandlib.write(kept, self.folder, "brand/tokens.json")

    def test_a_token_with_no_source_or_a_made_up_one(self):
        self.tokens(lambda t: (t["colors"][0].update(source=""), t["fonts"][0].update(source="https://nowhere.example/"), t["images"][0].update(status="sure")))
        self.fails("brand/tokens.json", "'green' has no source")
        self.fails("brand/tokens.json", "'heading' names no page")
        self.fails("brand/tokens.json", "logo-main.png' has the unknown status 'sure'")

    def test_pictures_and_their_list_must_match(self):
        shutil.move(os.path.join(self.folder, "brand/photos/tins.png"), os.path.join(self.folder, "brand/photos/other.png"))
        self.fails("brand/tokens.json", "lists the picture brand/photos/tins.png")
        self.fails("brand/photos/other.png", "isn't listed")

    def test_facts(self):
        for old, new, words in ((" | from-site |", " | probably |", "unknown status 'probably'"),
                                (" | Ada, December 2026 |", " | |", "has no source"),
                                ("about | from-site", "abou | from-site", "names no page or file the pull read"),
                                (" | from-site |", " |", "has 2 cells"),
                                ("| Fact |", "| Thing |", "no table of facts")):
            with self.subTest(words):
                kept = brandlib.read(self.folder, "facts/facts.md")
                self.change("facts/facts.md", old, new)
                self.fails("facts/facts.md", words)
                brandlib.write(kept, self.folder, "facts/facts.md")

    def test_no_fact_is_hidden_from_the_check(self):
        head, bad = "| Fact | Source | Status |\n|---|---|---|\n", "| Sells tea | nowhere | probably |\n"
        good = "| Run by two | Ada, December 2026 | confirmed |\n"
        for text, words in ((head, "no table of facts"), (head + "\n- Sells tea\n", "no table of facts"), (head + "\n" + bad, "'Sells tea'"),
                            (head + good + "\n" + bad, "'Sells tea'"), (head + good + "\n## Contacts\n\n" + head + bad, "'Sells tea'")):
            with self.subTest(text):
                brandlib.write("# Facts\n\n" + text, self.folder, "facts/facts.md")
                self.fails("facts/facts.md", words)
        brandlib.write("# Facts\n\n" + head + good + "\n## Contacts\n\n" + head + good, self.folder, "facts/facts.md")
        self.assertEqual(check_folder.check(self.folder), [])

    def test_a_picture_that_was_never_fetched_is_no_source(self):
        self.change("facts/facts.md", "| Sells tea", "| Sells far tins | https://cdn.example/far.png | from-site |\n| Sells tea")
        self.fails("facts/facts.md", "'Sells far tins' names no page")

    def test_a_source_address_may_hold_a_comma_or_a_bracket(self):
        for known in ("https://a.example/media/w_120,h_60/logo.png", "https://a.example/img/team(1).jpg", "https://a.example/a;b[2].png"):
            for source in (known, "%s and https://b.example/" % known, "(%s)" % known):
                self.assertIsNone(check_folder.source_problem(source, "from-site", {known: known}), source)
            for source in (known + "x", "x" + known, known[:-1]):
                self.assertIn("names no page", check_folder.source_problem(source, "from-site", {known: known}), source)
        for known in ("https://a.example/a", "https://a.example/a;b"):
            self.assertIn("names no page", check_folder.source_problem("https://a.example/a;b[2].png", "from-site", {known: known}), known)

    def test_a_page_that_reaches_outside_itself(self):
        bad_svg = "data:image/svg+xml;base64," + base64.b64encode(BAD_SVG).decode()
        for add in ('<img src="https://a.example/x.png">', '<img src="brand/logos/mark.svg">', '<link rel="stylesheet" href="//a.example/x.css">',
                    '<img srcset="/x.png 2x">', '<style>@import "x.css";</style>', "<style>p{background:url(x.png)}</style>",
                    '<p style="background:url(&quot;https://a.example/x.png&quot;)">', "<style>p{background:u\\72l(x.png)}</style>",
                    "<script>1</script>", '<iframe srcdoc="x"></iframe>', '<p onclick="x()">', '<a href="javascript:x()">x</a>',
                    '<meta http-equiv="refresh" content="0;url=https://a.example">', '<svg><image href="https://a.example/x.png"/></svg>',
                    '<img src="%s">' % bad_svg, '<img src="data:image/svg+xml,<svg/>">'):
            with self.subTest(add):
                kept = brandlib.read(self.folder, "brand-page.html")
                self.change("brand-page.html", "</body>", add + "</body>")
                self.fails("brand-page.html", "loads|holds|embeds|runs script|sends the reader|with @import")
                brandlib.write(kept, self.folder, "brand-page.html")
        self.change("brand-page.html", "</body>", '<a href="https://a.example">a link is not a load</a></body>')
        self.assertEqual(check_folder.Outside(brandlib.read(self.folder, "brand-page.html")).found, [])

    def test_a_page_left_behind_by_any_change(self):
        def logo():
            shutil.copyfile(os.path.join(self.folder, "brand/photos/tins.png"), os.path.join(self.folder, "brand/logos/logo-main.png"))
        for change in (lambda: self.tokens(lambda t: t["colors"][0].update(value="#010203")), logo,
                       lambda: self.change("brand/voice.md", "no rush", "no hurry")):
            change()
            self.fails("brand-page.html", "run build_page.py again")
            build_page.build(self.folder)
            self.assertEqual(check_folder.check(self.folder), [])

    def test_a_usable_font_stack_can_be_built_and_passes(self):
        for stack in ('"M+ 1p", sans-serif', "'P&Co', serif", '"St. Ryde"', "'Work  Sans',  serif", " Lora , serif", '"Rockin\'", serif', "-apple-system, 'Segoe UI'"):
            with self.subTest(stack):
                self.tokens(lambda t: t["fonts"][0].update(stack=stack))
                build_page.build(self.folder)
                self.assertEqual(check_folder.check(self.folder), [])
        for stack in ('"a</style>"', '"a;b"', '"a{b"', '"a\\"', '"a', 'a"b', "a\nb", "a,,b", "", "url(x)", "a/*b"):
            with self.subTest(stack), self.assertRaises(ValueError):
                brandlib.token_variables({"colors": [], "fonts": [{"name": "a", "stack": stack}]})

    def test_a_conflict_names_both_sides(self):
        inventory = json.loads(brandlib.read(self.folder, "source/inventory.json"))
        page = inventory["pages"][0]
        self.change("facts/facts.md", " and [about]", " and [%s]" % page["file"])
        self.change("facts/facts.md", "](%sabout) | `conflict`" % page["url"], "](%s) | `conflict`" % page["file"])
        self.fails("facts/facts.md", "'Sells tea . tins' is a conflict, so it must name both")
        self.change("facts/facts.md", " | `conflict`", ", same page | `conflict`")
        self.assertEqual(check_folder.check(self.folder), [])

    def test_evidence_that_is_gone(self):
        page = json.loads(brandlib.read(self.folder, "source/inventory.json"))["pages"][0]
        os.remove(os.path.join(self.folder, page["text_file"]))
        self.fails(page["text_file"], "is missing; the pull saved it")


class PageTest(FinishedFolder):
    """What build_page.py shows."""

    def page(self):
        return brandlib.read(self.folder, "brand-page.html")

    def test_it_shows_every_part_with_everything_embedded(self):
        page = self.page()
        for part in ("logo", "colors", "type", "voice", "photos"):
            self.assertIn('<section id="%s">' % part, page)
        for text in ("<h1>Juniper &amp; Kettle</h1>", "<code>#2f5d50</code>", "<code>#d97742</code>", "Bitter Aa Bb", "<li><strong>Slow:</strong> no rush</li>",
                     "width=device-width"):
            self.assertIn(text, page)
        self.assertEqual(page.count('src="data:image/png;base64,'), 3)
        self.assertIn(base64.b64encode(SAFE_SVG).decode(), page)

    def test_text_is_text(self):
        self.assertIn("Plain &lt;script&gt;", self.page())
        self.assertIn('alt="A &lt;b&gt;picture&lt;/b&gt;"', self.page())

    def test_an_svg_with_script_is_named_and_not_shown(self):
        with open(os.path.join(self.folder, "brand/logos/mark.svg"), "wb") as f:
            f.write(BAD_SVG)
        self.fails("brand/logos/mark.svg", "can't be cleared as a plain drawing")
        self.assertEqual(len(build_page.build(self.folder)), 1)
        self.assertNotIn(base64.b64encode(BAD_SVG).decode(), self.page())
        self.assertIn("not shown: this SVG can&#x27;t be cleared as a plain drawing", self.page())

    def test_fonts_go_by_their_names_then_by_place(self):
        def font(name):
            return {"name": name, "stack": name.title(), "source": "Ada", "status": "confirmed"}
        for names, wanted in ((("body", "heading", "mono"), "--head:Heading;--body:Body"), (("display", "text"), "--head:Display;--body:Text")):
            self.tokens(lambda t: t.update(fonts=[font(n) for n in names]))
            build_page.build(self.folder)
            self.assertIn(wanted, self.page())

    def test_a_picture_outside_brand_is_refused(self):
        self.tokens(lambda t: t["images"][0].update(file="brand/../../../secret.png"))
        with self.assertRaisesRegex(ValueError, "not a file under brand/"):
            build_page.build(self.folder)

    def test_the_same_parts_and_headings_with_nothing_found(self):
        self.tokens(lambda t: t.update(colors=[], fonts=[], images=[]))
        for name in brandlib.IMAGE_FOLDERS:
            for file in os.listdir(os.path.join(self.folder, name)):
                os.remove(os.path.join(self.folder, name, file))
        before = re.findall(r"<h2>.*?</h2>", self.page())
        build_page.build(self.folder)
        self.assertEqual(re.findall(r"<h2>.*?</h2>", self.page()), before)
        self.assertEqual(check_folder.check(self.folder), [])

    def test_tags_are_balanced(self):
        stack = []

        class Balance(HTMLParser):
            def handle_starttag(self, tag, attrs):
                if tag not in pull_site.VOID:
                    stack.append(tag)

            def handle_endtag(self, tag):
                assert stack.pop() == tag, tag

        Balance().feed(self.page())
        self.assertEqual(stack, [])


class SvgTest(unittest.TestCase):
    WHOLE = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:s="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" xmlns:b="urn:b">%s</svg>'

    def test_unsafe(self):
        for inside in ("<script/>", "<s:script/>", '<a onload="x"/>', "<g\nonclick='x'/>", '<use href="javascript:x"/>', '<use href="&#106;avascript:x"/>',
                       '<image href="https://a.example/x.png"/>', '<use xlink:href="other.svg#a"/>', "<foreignObject/>", "<style>@import 'x'</style>", "<style>@\\69mport 'x'</style>", "<style>p{fill:u\\72l(https://a.example/x)}</style>",
                       '<rect fill="url(https://a.example/x)"/>', '<set attributeName="href"/>', '<image href="data:text/html,x"/>',
                       '<style>svg{background:image-set("https://a.example/x.png" 1x)}</style>', '<h:img xmlns:h="http://www.w3.org/1999/xhtml" srcset="https://a.example/x.png 1x"/>',
                       '<path style="fill: url(&quot;https://a.example/x&quot;)"/>', "<style><![CDATA[path{fill:url(&quot;#a&quot;)}]]></style>",
                       """<title>href="#</title><image href='https://a.example/x.png'/><desc>"</desc>""", "<title>url(#</title><style>svg{background:url(https://a.example/x.png)}</style>",
                       "<style>/* url(# */ svg{background:url(https://a.example/x.png)}</style>", '<h:video xmlns:h="http://www.w3.org/1999/xhtml" poster="https://a.example/x.png"/>',
                       '<g xml:base="https://a.example/"/>', "<path>",
                       "<style>svg{background:u\\72&#13;&#10;l(https://a.example/x.png)}</style>", '<g style="background:u\\72&#13;&#10;l(https://a.example/x.png)"/>',
                       "<style>svg{background:image('https://a.example/x.png')}</style>", "<style>@font-face{}</style>", "<style><g/></style>", "<discard/>", '<g cursor="url(https://a.example/x)"/>', '<a href="#a"/>', '<g ping="/x"/>', '<g later="1"/>', '<image href="&#160;#a"/>', '<g xmlns:c="%s"/>' % ("u" * 201),
                       '<rect fill="url(data:image/svg+xml,x)"/>'):
            self.assertTrue(brandlib.svg_is_unsafe((self.WHOLE % inside).encode()), inside)
        self.assertTrue(brandlib.svg_is_unsafe(b'<!DOCTYPE svg [<!ENTITY a "b">]><svg/>'))
        self.assertTrue(brandlib.svg_is_unsafe(b'<!DOCTYPE svg [<!ATTLIST svg onload CDATA "alert(1)">]><svg/>'))
        named = '<!DOCTYPE svg PUBLIC "-//W3C//DTD XHTML 1.0 Strict//EN" "x.dtd"><svg style="fill:url&lpar;https://a.example/x&rpar;"/>'
        self.assertTrue(brandlib.svg_is_unsafe(named.encode()))
        hidden = '<?xml version="1.0" encoding="%s"?><svg><desc><![CDATA[\u00c1]]></desc><!-- ]]></desc><script/><desc> --></svg>'
        self.assertTrue(brandlib.svg_is_unsafe((hidden % "shift_jis").encode()))
        self.assertFalse(brandlib.svg_is_unsafe((hidden % "UTF-8").encode()))
        self.assertTrue(brandlib.svg_is_unsafe("<svg><script/></svg>".encode("utf-16")))

    def test_safe(self):
        self.assertFalse(brandlib.svg_is_unsafe(b'<?xml version="1.0" encoding="iso-8859-1"?><!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd"><svg/>'))
        for inside in ('<path d="M0 0"/>', '<use href="#a"/>', '<rect fill="url(#a)"/>', "<title>Reset on Monday</title>", '<image href="data:image/png;base64,AA"/>',
                       '<path style="fill: url(&quot;#a&quot;)"/>', '<g data-srcset=""/>', '<g b:base="navy"/>', '<b:view b:zoom="fit(all)" showgrid="false"/>', '<g style="filter:brightness(0) invert(1)"/>',
                       '<flowRoot><flowRegion><rect/></flowRegion><flowPara>Tea</flowPara></flowRoot>', '<g cursor="pointer" id="Logo-(white)" class="a(b)" aria-label="Tea(UK)" data-from="https://a.example"/>',
                       '<linearGradient id="a" gradientTransform="rotate(45)"><stop style="stop-color:rgb(1,2,3)"/></linearGradient>',
                       "<style>@media (prefers-color-scheme:dark){path:not(.a){fill:#fff}} .b{clip-path:url( '#a' )}</style>", "<title>How srcset= and url(https://a.example) work</title>", "<path style='fill: url(&#39;#a&#39;)'/>", '<title><![CDATA[Logo]]></title><path fill="url(&quot;#a&quot;)"/>'):
            self.assertFalse(brandlib.svg_is_unsafe((self.WHOLE % inside).encode()), inside)


if __name__ == "__main__":
    unittest.main()
