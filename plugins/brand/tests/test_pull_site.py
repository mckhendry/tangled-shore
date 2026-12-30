#!/usr/bin/env python3
"""The pull script against a made-up site on loopback: what it finds, and every limit it keeps.

Run from plugins/brand: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import contextlib
import gzip
import io
import json
import os
import re
import shutil
import signal
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from xml.etree import ElementTree

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from made_up_site import ABOUT, FILES, Site, png  # noqa: E402  (it puts the scripts on the path)

import brandlib  # noqa: E402
import pull_site  # noqa: E402


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="brand-test-")
        self.addCleanup(shutil.rmtree, self.tmp)
        self.assertGreaterEqual(pull_site.MIN_DELAY, 1.0)  # what a user runs with
        patch = mock.patch.object(pull_site, "MIN_DELAY", 0)
        patch.start()
        self.addCleanup(patch.stop)

    def pull(self, source, name="out", **more):
        more.setdefault("allow_loopback", True)
        return pull_site.pull(source, os.path.join(self.tmp, name), say=lambda line: None, **more)

    def pull_files(self, extra, redirects=None):
        with Site(dict(FILES, **extra), redirects) as site:
            return site, self.pull(site.url)[1]


class WhatItFindsTest(Case):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        with mock.patch.object(pull_site, "MIN_DELAY", 0), Site() as site:
            cls.site = site
            cls.folder, cls.inv = pull_site.pull(site.url, os.path.join(cls.dir.name, "jk"), allow_loopback=True, say=lambda s: None)

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def one(self, key, name, value):
        found = [x for x in self.inv[key] if x[name] == value]
        self.assertEqual(len(found), 1, (value, self.inv[key]))
        return found[0]

    def test_pages_with_their_words(self):
        self.assertEqual({p["url"] for p in self.inv["pages"]}, {self.site.url, self.site.url + "about", self.site.url + "shop/"})
        home = self.one("pages", "url", self.site.url)
        self.assertEqual(home["description"], "Small-batch tea from a made-up town.")
        self.assertEqual(home["headings"], [{"level": 1, "text": "Tea, slowly"}])
        self.assertEqual(home["site_name"], "Juniper Kettle")
        self.assertIn("a shed behind the shop", brandlib.read(self.folder, home["text_file"]))
        self.assertNotIn("stock-amber", brandlib.read(self.folder, home["text_file"]))

    def test_a_drawing_in_the_page_is_saved_as_a_file_that_opens(self):
        drawing = '<svg class="logo"%s><path id="a" d="M0 0h9v9z"/><use xlink:href="#a"/></svg>'
        for name, declared in (("missing", ""), ("named", ' aria-label="Logo xmlns = a, xmlns:xlink = c > b"'), ("there", ' xmlns:xlink = "http://www.w3.org/1999/xlink"')):
            page = "<title>Juniper Kettle</title><p>Tea.</p>" + drawing % declared
            with Site({"/": ("text/html", page)}) as site, tempfile.TemporaryDirectory() as tmp:
                folder, inv = pull_site.pull(site.url, os.path.join(tmp, name), allow_loopback=True, say=lambda s: None)
                saved = [i for i in inv["images"] if i["where"] == "inline"]
                self.assertEqual(len(saved), 1, name)
                use = ElementTree.fromstring(brandlib.read(folder, saved[0]["file"])).find("{http://www.w3.org/2000/svg}use")
                self.assertEqual(use.get("{http://www.w3.org/1999/xlink}href"), "#a", name)
                self.assertFalse(saved[0]["unsafe_svg"], name)

    def test_a_drawing_only_a_page_can_read_is_listed_and_not_saved(self):
        good = '<svg class="logo"><path d="M0 0h9v9z"/></svg>'
        page = "<title>Juniper Kettle</title><p>Tea.</p><svg class=logo><path d='M0 0h9v9z'/></svg>" + good
        with Site({"/": ("text/html", page)}) as site, tempfile.TemporaryDirectory() as tmp:
            folder, inv = pull_site.pull(site.url, os.path.join(tmp, "out"), allow_loopback=True, say=lambda s: None)
            saved = [brandlib.read(folder, i["file"]) for i in inv["images"] if i["where"] == "inline"]
        self.assertEqual(saved, [good.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"')])
        self.assertEqual([x["kind"] for x in inv["skipped"] if "file of its own" in x["why"]], ["a drawing in the page"])

    def test_colors_in_linked_styles_are_counted_with_where_they_were_seen(self):
        green = self.one("colors", "value", "#2f5d50")
        # In the stylesheet: the variable, h1 and .hero. In the page's style block: .hero again.
        self.assertEqual((green["count"], green["through_variables"], green["variables"]), (4, 1, ["--brand-green"]))
        self.assertEqual(set(green["seen_in"]), {self.site.url + "css/site.css", self.site.url + " (style block)"})
        self.assertEqual(self.one("colors", "value", "#d97742")["count"], 2)  # rgb() in a style attribute is the same color
        self.one("colors", "value", "#0a0b0c")  # reached through @import
        values = {c["value"] for c in self.inv["colors"]}
        self.assertNotIn("#123456", values)  # a comment
        self.assertNotIn("#fade", values)  # an id in a selector
        self.assertEqual(self.one("variables", "name", "--brand-green")["uses"], 1)

    def test_fonts(self):
        self.assertEqual(self.one("fonts", "name", "Bitter")["count"], 1)
        work = self.one("fonts", "name", "Work Sans")
        self.assertEqual([f["setting"] for f in self.inv["font_settings"]], ['font: 400 16px/1.5 "Work Sans",sans-serif'])
        self.assertIn("fonts.googleapis.com", work["loaded_from"][0])
        self.assertEqual(self.one("fonts", "name", "Kettle Icons")["loaded_from"], [self.site.url + "fonts/icons.woff2"])
        self.assertNotIn("/fonts/icons.woff2", self.site.asked)

    def test_the_same_styles_on_two_pages_count_once_but_keep_both_pictures(self):
        styles = pull_site.Styles()
        for page in ("shop", "about"):
            styles.read("a{color:#010203;background:url(back.png)}", page, "https://a.example/%s/" % page)
        self.assertEqual(styles.colors["#010203"]["count"], 1)
        self.assertEqual([i[0] for i in styles.images], ["https://a.example/shop/back.png", "https://a.example/about/back.png"])

    def test_the_same_styles_on_two_pages_name_both_pages(self):
        styles = pull_site.Styles()
        for page in ("home", "about", "about"):
            styles.read(":root{--a:#010203}p{color:var(--a);font-family:Lora}b{font:var(--b)}", page, "https://a.example/")
        self.assertEqual([(c["seen_in"], c["count"], c["through_variables"], c["used_for"]) for c in styles.color_list()], [(["home", "about"], 1, 1, {"variable": 1})])
        self.assertEqual([(f["seen_in"], f["count"]) for f in styles.font_list()], [(["home", "about"], 1)])
        self.assertEqual([f["seen_in"] for f in styles.font_setting_list() + styles.variable_list()], [["home", "about"]] * 2)

    def test_a_class_on_the_body_does_not_make_every_image_a_logo(self):
        page = pull_site.Page("https://a.example/", '<body class="has-logo"><div><img src="/x.png"></div><div class="logo"><img src="/y.png"></div></body>')
        self.assertEqual([pull_site.guess_role(i)[0] for i in page.images], ["photo", "logo"])

    def test_a_class_about_the_whole_page_puts_no_image_in_the_header(self):
        for names in ("home page has-header-image", "ast-header-break-point", "sticky-header", "footer-dark"):
            page = pull_site.Page("https://a.example/", '<html class="%s"><body class="%s"><div class="site has-header"><a href="/"><img src="/x.png"></a></div>'
                                  '<div class="site-header"><img src="/y.png"></div><footer><img src="/z.png"></footer></body></html>' % (names, names))
            self.assertEqual([i["where"] for i in page.images], ["body", "header", "footer"], names)
            self.assertEqual(pull_site.guess_role(page.images[0])[0], "photo", names)

    def test_a_picture_with_no_size_and_contacts_in_links(self):
        for srcset, url in (("logo.webp", "logo.webp"), ("a.png, b.png 2x", "a.png"), ("a,b.png 700w, c.png", "c.png"), ("data:image/gif;base64,R0", None)):
            self.assertEqual(pull_site.best_of(srcset), url, srcset)
        inv = self.pull_files({"/": ("text/html", '<a href="mailto:hello%40shop.example?subject=Hi">Email us</a><a href=" TEL:+1 555 0100"></a><a href="mailto:?body=x">Send</a>')})[1]
        self.assertEqual([(c["kind"], c["value"]) for c in inv["contacts"]], [("email", "hello@shop.example"), ("phone", "+1 555 0100")])

    def test_a_lazy_picture_with_a_placeholder_keeps_its_real_address(self):
        blank = "data:image/gif;base64,R0lGOD"
        for tag in ('srcset="%s 1w" data-srcset="/team.jpg 800w"', 'srcset="%s 1w" data-src="/team.jpg"', 'src="%s" data-src="/team.jpg"',
                    'data-src="%s" src="/team.jpg"', 'srcset="%s 900w, /team.jpg 800w"'):
            page = pull_site.Page("https://a.example/", "<img %s>" % (tag % blank))
            self.assertEqual([i["url"] for i in page.images], ["https://a.example/team.jpg"], tag)
        self.assertEqual(pull_site.Page("https://a.example/", '<img src="%s">' % blank).images, [])

    def test_an_address_a_script_fills_in_comes_last(self):
        for form in ('srcset="/team_300x.jpg 300w" data-src="/team_{width}x.jpg"', 'src="/team_300x.jpg" data-src="/team_{width}x.jpg"',
                     'src="/team_300x.jpg" data-srcset="/%7Bw%7D/team.jpg 300w"', 'data-src="/team_300x.jpg" src="/t.jpg?w={w}"'):
            page = pull_site.Page("https://a.example/", "<img %s>" % form)
            self.assertEqual([i["url"] for i in page.images], ["https://a.example/team_300x.jpg"], form)

    def pictures(self, tags, extra=()):
        files = dict({"/": ("text/html", tags), "/real.png": ("image/png", png(1, 9)), "/two.png": ("image/png", png(2, 9)), "/g.png": ("image/png", png(3)),
                      "/wide.png": ("image/png", png(0, 600)), "/none.svg": ("image/svg+xml", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"></svg>')}, **dict(extra))
        with Site(files, {}) as site:
            inv = self.pull(site.url, "p%d" % len(os.listdir(self.tmp)))[1]
        return site, [(i["url"].replace(site.url, "/"), bool(i["file"])) for i in inv["images"]], [s["url"].replace(site.url, "/") for s in inv["skipped"]]

    def test_the_first_address_that_proves_a_picture_is_taken(self):
        for first in ("/gone_WIDTH.jpg", "/g.png", "/none.svg", "http://elsewhere.example/a.png", "/"):
            for real in ("srcset", "src"):
                with self.subTest(first=first, real=real):
                    site, found, skipped = self.pictures('<img data-src="%s" %s="/real.png" alt="Us">' % (first, real))
                    self.assertEqual(found, [("/real.png", True)])
                    self.assertEqual(skipped, [] if first in ("/g.png", "/none.svg") else [first])
        self.assertEqual(self.pictures('<img data-src="/g.png" src="/none.svg">')[1], [("/g.png", True)])  # nothing better
        self.assertEqual(self.pictures('<img data-src="/gone.png" src="/gone2.png">')[1], [("/gone.png", False)])

    def test_a_large_flat_logo_is_not_blank(self):
        self.assertGreater(600 * 600, 258 * len(png(0, 600)))  # so few bytes for its size that a test by bytes would call it blank
        for tag in ('<img srcset="/real.png 400w, /wide.png 1600w" src="/real.png">', '<img data-src="/wide.png" src="/real.png">'):
            self.assertEqual(self.pictures(tag)[1:], ([("/wide.png", True)], []), tag)

    def test_tags_that_share_an_address_keep_their_own_pictures(self):
        site, found, _ = self.pictures('<img data-src="/g.png" src="/real.png"><img data-src="/g.png" src="/two.png"><img src="/real.png" alt="Us">')
        self.assertEqual(sorted(found), [("/real.png", True), ("/two.png", True)])
        self.assertEqual(len(site.asked), len(set(site.asked)))

    def test_the_address_that_is_taken_says_what_the_picture_is(self):
        logo = ("image/png", png(4, 9))
        for tags, wanted in (('<img data-src="/real.png" src="/logo.png">', [("/real.png", "photo")]), ('<img data-src="/gone.png" src="/logo.png">', [("/logo.png", "logo")]),
                             ('<img data-src="/logo.png" src="/real.png"><img src="/real.png">', [("/logo.png", "logo"), ("/real.png", "photo")]),
                             ('<img data-src="/g.png" src="/real.png"><header><a href="/"><img src="/real.png" alt="Us"></a></header>', [("/real.png", "logo")])):
            with self.subTest(tags), Site({"/": ("text/html", tags), "/logo.png": logo, "/real.png": ("image/png", png(1, 9)), "/g.png": ("image/png", png(3))}, {}) as site:
                inv = self.pull(site.url, "r%d" % len(os.listdir(self.tmp)))[1]
                self.assertEqual(sorted((i["url"].replace(site.url, "/"), i["role"]) for i in inv["images"]), wanted)

    def test_one_tag_has_few_tries(self):
        names = ("data-srcset", "data-lazy-srcset", "data-src", "data-lazy-src", "data-original", "srcset", "src")
        site, found, _ = self.pictures("<img %s>" % " ".join('%s="/gone%d.png"' % (name, n) for n, name in enumerate(names)))
        self.assertEqual(len([p for p in site.asked if "gone" in p]), 3)

    def test_a_real_picture_wins_over_a_placeholder_wherever_each_is(self):
        def found(tag):
            return [i["url"] for i in pull_site.Page("https://a.example/", tag).images]
        real, lazy, plain = "https://a.example/team.jpg", ("data-srcset", "data-lazy-srcset", "data-src", "data-lazy-src", "data-original"), ("srcset", "src")
        for blank in ("/blank.gif", "/img/placeholder.png?v=2", "/a/lazy-load.svg", "/1x1.png", "data:image/gif;base64,R0lGOD", "about:blank"):
            for one in lazy + plain:
                for other in lazy + plain:
                    if one != other:
                        with self.subTest(blank=blank, real=one, placeholder=other):
                            self.assertEqual(found('<img %s="/team.jpg" %s="%s">' % (one, other, blank)), [real])
                            self.assertEqual(found('<picture><source %s="%s" %s="/team.jpg"></picture>' % (other, blank, one)), [real])
        for one in lazy:  # a placeholder whose name doesn't say so
            for other in plain:
                self.assertEqual(found('<img %s="/g.gif" %s="/team.jpg">' % (other, one)), [real], (one, other))
        self.assertEqual(found('<img srcset="/placeholder.jpg 900w, /team.jpg 800w">'), [real])
        self.assertEqual(found('<img src="/blank.gif">'), ["https://a.example/blank.gif"])
        for name in ("/greyhound.jpg", "/pixels.jpg", "/unloading.jpg", "/team.jpg"):
            self.assertFalse(pull_site.is_placeholder(name), name)

    def test_images_with_alt_and_role(self):
        got = {i["url"].rsplit("/", 1)[-1]: (i["role"], i["alt"], bool(i["file"])) for i in self.inv["images"]}
        self.assertEqual(got, {
            "jk-main.png": ("logo", "Juniper Kettle", True), "mark.svg": ("logo", "", True), "bad-logo.svg": ("logo", "", True),
            "favicon.png": ("icon", "", True), "visa.png": ("icon", "Visa", True), "tins.png": ("photo", "Tins on a shelf", True),
            "leaves.png": ("photo", "", True), "not-really.png": ("photo", "", False), "far.png": ("photo", "far", False)})
        for image in self.inv["images"]:
            if image["file"]:
                self.assertTrue(os.path.isfile(os.path.join(self.folder, image["file"])))

    def test_an_svg_with_script_is_marked(self):
        marks = {i["url"].rsplit("/", 1)[-1]: i["unsafe_svg"] for i in self.inv["images"] if "unsafe_svg" in i}
        self.assertEqual(marks, {"mark.svg": False, "bad-logo.svg": True})

    def test_social_profiles_and_not_share_buttons(self):
        self.assertEqual({(s["network"], s["url"]) for s in self.inv["social"]}, {
            ("Instagram", "https://www.instagram.com/juniperkettle"), ("Facebook", "https://www.facebook.com/juniperkettle")})

    def test_it_never_asks_for_what_it_must_not_and_says_so(self):
        for path in ("/cart/", "/my-account/", "/checkout", "/secret/plans", "/?add-to-cart=7", "/menu.pdf", "/join"):
            self.assertNotIn(path, self.site.asked)
        why = {s["url"].replace(self.site.url, "/"): s["why"] for s in self.inv["skipped"]}
        self.assertIn("cart, account", why["/cart/"])
        self.assertIn("cart, account", why["/my-account/"])
        self.assertIn("robots.txt", why["/secret/plans"])
        self.assertIn("form", why["/join"])
        self.assertIn("query", why["/?add-to-cart=7"])
        self.assertIn("another site (elsewhere.example)", why["/away"])
        self.assertIn("cart, account", why["/sneaky"])
        self.assertIn("another site", why["https://cdn.example/far.png"])
        self.assertIn("not a picture", why["/img/not-really.png"])

    def test_only_get_under_its_own_name(self):
        self.assertEqual(self.site.methods, {"GET"})
        self.assertTrue(all(a.startswith("brand-folder/") for a in self.site.agents))
        self.assertEqual(len(self.site.asked), len(set(self.site.asked)))

    def test_the_folder_is_laid_out(self):
        for name in brandlib.FILES:
            if name not in ("brand-page.html", "brand/tokens.css"):  # build_page.py makes these two
                self.assertTrue(os.path.isfile(os.path.join(self.folder, name)), name)


class LimitsTest(Case):
    def test_twelve_pages(self):
        links = "".join('<a href="/p%d">p</a>' % i for i in range(30))
        site, inv = self.pull_files(dict({"/": ("text/html", links)}, **{"/p%d" % i: ("text/html", "page %d" % i) for i in range(30)}), {})
        self.assertEqual(len([p for p in site.asked if p != "/robots.txt"]), 12)
        self.assertEqual(inv["skipped_by_reason"]["past the 12-page limit"], 19)

    def test_sixty_assets_with_room_kept_for_images(self):
        page = "".join('<link rel=stylesheet href="/s%d.css"><img src="/i%d.png">' % (i, i) for i in range(70))
        files = {"/s%d.css" % i: ("text/css", "a{color:red}") for i in range(70)}
        files.update({"/i%d.png" % i: ("image/png", png(i)) for i in range(70)})
        site, inv = self.pull_files(dict(files, **{"/": ("text/html", page)}), {})
        self.assertEqual(len([p for p in site.asked if p not in ("/", "/robots.txt")]), 60)
        self.assertEqual(len([p for p in site.asked if p.endswith(".css")]), 25)
        self.assertEqual(inv["skipped_by_reason"]["past the 60-asset limit"], 35)

    def test_a_second_between_requests(self):
        clock, starts = [100.0], []
        real = socket.create_connection

        def connect(*args, **kw):
            starts.append(clock[0])
            return real(*args, **kw)

        with mock.patch.object(pull_site, "MIN_DELAY", 1.0), mock.patch.object(pull_site.time, "monotonic", lambda: clock[0]), \
                mock.patch.object(pull_site.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s)), \
                mock.patch.object(pull_site.socket, "create_connection", connect), Site() as site:
            self.pull(site.url)
        self.assertEqual(len(starts), len(site.asked))
        self.assertGreaterEqual(min(b - a for a, b in zip(starts, starts[1:])), 1.0)

    def test_a_longer_crawl_delay_is_kept(self):
        fetch = pull_site.Fetcher("http://127.0.0.1/")
        with mock.patch.object(fetch, "get", return_value=("", b"User-agent: *\nCrawl-delay: 7", {})):
            fetch.robots_for("http://127.0.0.1/")
        self.assertEqual(fetch.delay, 7)

    def test_size_limit_plain_and_packed(self):
        big = b"\x89PNG\r\n\x1a\n" + bytes(3000)
        with mock.patch.dict(pull_site.MAX_BYTES, image=2000):
            _, inv = self.pull_files({"/img/tins.png": ("image/png", big), "/img/visa.png": (
                "image/png", gzip.compress(big), {"Content-Encoding": "gzip"})})
        why = {s["url"].rsplit("/", 1)[-1]: s["why"] for s in inv["skipped"]}
        self.assertIn("larger than", why["tins.png"])
        self.assertIn("larger than", why["visa.png"])

    def test_robots_that_cannot_be_read_stops_the_pull(self):
        for answer in (500, 429, 401, 403):
            with Site(dict(FILES, **{"/robots.txt": answer})) as site, self.assertRaisesRegex(pull_site.Fatal, "robots.txt could not be read"):
                self.pull(site.url, "r%d" % answer)
            self.assertEqual(site.asked, ["/robots.txt"])

    def test_an_answer_cut_short_is_not_read(self):
        whole = "User-agent: *\nDisallow: /about\n" * 9
        for name, cut in (("plain", ("text/plain", whole[:20], {"Content-Length": str(len(whole))})),
                          ("packed", ("text/plain", gzip.compress(whole.encode())[:-12], {"Content-Encoding": "gzip"}))):
            with self.subTest(name), Site(dict(FILES, **{"/robots.txt": cut})) as site, self.assertRaisesRegex(pull_site.Fatal, "cut short"):
                self.pull(site.url, name)

    def test_stylesheets_that_fail_still_leave_room_for_images(self):
        page = "".join('<link rel=stylesheet href="/s%d.css">' % i for i in range(70)) + '<img src="/a.png">'
        site, _ = self.pull_files({"/": ("text/html", page), "/a.png": ("image/png", png(1))}, {})
        self.assertIn("/a.png", site.asked)
        self.assertEqual(len([p for p in site.asked if p.endswith(".css")]), 25)

    def test_many_partner_logos_still_leave_room_for_photos(self):
        page = "".join('<img src="/logo%d.png">' % i for i in range(70)) + '<img src="/a.png">'
        site, _ = self.pull_files(dict({"/logo%d.png" % i: ("image/png", png(i)) for i in range(70)},
                                       **{"/": ("text/html", page), "/a.png": ("image/png", png(200))}), {})
        self.assertIn("/a.png", site.asked)

    def test_a_robots_file_that_was_not_read_is_never_called_a_refusal(self):
        fetch = pull_site.Fetcher("https://a.example/", asset_hosts=["cdn.example"])
        with mock.patch.object(fetch, "request", return_value=(500, {}, b"")), \
                self.assertRaisesRegex(pull_site.Skip, r"its robots.txt could not be read: the site answered 500"):
            fetch.refuse("https://cdn.example/a.png", "image")

    def test_an_asset_host_that_shows_no_robots_file_is_read(self):
        for answer in (401, 403, 404):
            fetch = pull_site.Fetcher("https://a.example/", asset_hosts=["cdn.example"])
            fetch.refusals["cdn.example"] = 1
            with mock.patch.object(fetch, "request", return_value=(answer, {}, b"")):
                fetch.refuse("https://cdn.example/a.png", "image")
            self.assertEqual(fetch.refusals["cdn.example"], 1)
        fetch = pull_site.Fetcher("https://a.example/", asset_hosts=["cdn.example"])
        with mock.patch.object(fetch, "request", return_value=(429, {}, b"")), self.assertRaisesRegex(pull_site.Skip, "answered 429"):
            fetch.refuse("https://cdn.example/a.png", "image")
        self.assertEqual(fetch.refusals["cdn.example"], pull_site.MAX_REFUSALS)

    def test_an_asset_host_that_refuses_does_not_stop_the_site(self):
        fetch = pull_site.Fetcher("https://www.a.example/", asset_hosts=["cdn.example"])
        fetch.robots = {"https://cdn.example": pull_site.Robots(""), "https://a.example": pull_site.Robots("")}
        with mock.patch.object(fetch, "request", return_value=(403, {}, b"")):
            for _ in range(3):
                with self.assertRaisesRegex(pull_site.Skip, "answered 403"):
                    fetch.get("https://cdn.example/a.png", "image")
        with self.assertRaisesRegex(pull_site.Skip, "cdn.example had started refusing"):
            fetch.refuse("https://cdn.example/b.png", "image")
        fetch.refuse("https://a.example/b.png", "image")

    @unittest.skipUnless(hasattr(signal, "setitimer"), "this system has no timer to interrupt with")
    def test_a_site_that_drips_its_headers_is_not_waited_for(self):
        server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(server.close)

        def drip():
            with server.accept()[0] as conn:
                try:
                    for _ in range(100):
                        conn.sendall(b"H")
                        time.sleep(0.05)
                except OSError:
                    pass  # the reader gave up, as it should

        threading.Thread(target=drip, daemon=True).start()
        url = "http://127.0.0.1:%d/" % server.getsockname()[1]
        fetch = pull_site.Fetcher(url, allow_loopback=True)
        fetch.robots[url[:-1]] = pull_site.Robots("")
        with mock.patch.object(pull_site, "REQUEST_DEADLINE", 0.5), self.assertRaisesRegex(pull_site.Skip, "took longer"):
            fetch.get(url, "page")

    def test_long_lists_are_cut_and_said_so(self):
        css = "".join("p{color:#%06x;font:var(--a%d)}" % (n, n) for n in range(400)) + "b{font:var(--%s)}" % ("x" * 5000)
        inv = self.pull_files({"/css/site.css": ("text/css", css)})[1]
        self.assertEqual((len(inv["colors"]), len(inv["font_settings"])), (300, 300))
        self.assertEqual(len([n for n in inv["notes"] if re.match(r"\d+ (colors|font settings) found; the first 300 are listed", n)]), 2)
        self.assertNotIn("--" + "x" * 5000, inv["named_variables"])

    def test_a_page_already_read_is_not_also_listed_as_skipped(self):
        site, inv = self.pull_files({"/": ("text/html", '<a href="/en">x</a>'), "/en": ("text/html", '<a href="/more">x</a><a href="/send">x</a>'),
                                     "/more": ("text/html", '<form action="/en"></form><form action="/send"></form><p>More</p>')}, {})
        self.assertIn(site.url + "en", [p["url"] for p in inv["pages"]])
        self.assertEqual([s["url"] for s in inv["skipped"] if "form" in s["why"]], [site.url + "send"])

    def test_no_robots_file_means_no_rules(self):
        site, inv = self.pull_files({"/robots.txt": 404})
        self.assertIn("/", site.asked)

    def test_a_site_that_refuses_stops_the_pull_and_leaves_no_half_source(self):
        with Site(dict(FILES, **{"/": 403})) as site, self.assertRaisesRegex(pull_site.Fatal, "answered 403"):
            self.pull(site.url)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "out", "source")))

    def test_it_stops_asking_a_site_that_keeps_refusing(self):
        page = "".join('<a href="/p%d">p</a>' % i for i in range(9))
        for answer, asked in ((403, 3), (429, 1)):
            files = dict({"/": ("text/html", page), "/robots.txt": FILES["/robots.txt"]}, **{"/p%d" % i: answer for i in range(9)})
            with self.subTest(answer), Site(files, {}) as site:
                _, inv = self.pull(site.url, "refused%d" % answer)
                self.assertEqual(len(site.asked), 2 + asked)
                self.assertIn("started refusing", inv["notes"][-1])

    def test_a_refusal_here_and_there_does_not_stop_it(self):
        site, inv = self.pull_files({"/shop/": 403, "/css/more.css": 403})
        self.assertIn("/img/tins.png", site.asked)
        self.assertFalse([n for n in inv["notes"] if "refusing" in n])

    def test_photos_take_turns_by_page(self):
        home = '<a href="/about">About</a>' + "".join('<img src="/h%d.png">' % i for i in range(70))
        files = {"/h%d.png" % i: ("image/png", png(i)) for i in range(70)}
        files.update({"/": ("text/html", home), "/about": ("text/html", '<img src="/a1.png"><img src="/a2.png">'),
                      "/a1.png": ("image/png", png(200)), "/a2.png": ("image/png", png(201))})
        site, _ = self.pull_files(files, {})
        self.assertIn("/a2.png", site.asked)

    def test_an_asset_host_must_be_named(self):
        fetch = pull_site.Fetcher("https://juniper.example/", asset_hosts=["cdn.example"])
        fetch.robots["https://cdn.example"] = pull_site.Robots("")
        fetch.refuse("https://cdn.example/a.png", "image")
        with self.assertRaisesRegex(pull_site.Skip, "another site"):
            fetch.refuse("https://cdn.example/a", "page")
        with self.assertRaisesRegex(pull_site.Skip, "another site"):
            fetch.refuse("https://other.example/a.png", "image")

    def test_loopback_and_private_addresses_are_refused(self):
        with Site() as site, self.assertRaisesRegex(pull_site.Fatal, "private or local"):
            self.pull(site.url, allow_loopback=False)
        self.assertEqual(site.asked, [])
        for bad in ("127.0.0.1", "10.1.2.3", "192.168.0.9", "169.254.169.254", "100.64.0.1", "0.0.0.0", "::1", "fe80::1", "fd00::1",
                    "::ffff:10.0.0.1", "64:ff9b::a00:1", "2002:a00:1::", "224.0.0.1"):
            self.assertFalse(pull_site.is_public(bad), bad)
            fetch = pull_site.Fetcher("https://juniper.example/")
            with mock.patch.object(pull_site.socket, "getaddrinfo", return_value=[(0, 0, 0, "", ("93.184.216.34", 443)), (0, 0, 0, "", (bad, 443))]), \
                    self.assertRaisesRegex(pull_site.Skip, "private or local"):
                fetch.addresses("juniper.example", 443)
        for good in ("93.184.216.34", "2606:2800:220:1::1", "64:ff9b::5db8:d822"):
            self.assertTrue(pull_site.is_public(good), good)

    def test_allowing_loopback_does_not_allow_private(self):
        fetch = pull_site.Fetcher("https://juniper.example/", allow_loopback=True)
        with mock.patch.object(pull_site.socket, "getaddrinfo", return_value=[(0, 0, 0, "", ("10.0.0.1", 443))]), \
                self.assertRaisesRegex(pull_site.Skip, "private or local"):
            fetch.addresses("juniper.example", 443)

    def test_no_option_allows_loopback(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(sys, "argv", ["pull_site.py", "-h"]), self.assertRaises(SystemExit):
            pull_site.main()
        self.assertEqual(set(re.findall(r"--[\w-]+", out.getvalue())), {"--help", "--asset-host", "--allow-git"})


class AddressRulesTest(unittest.TestCase):
    def test_off_limits(self):
        for path in ("/cart", "/en/Cart/", "/cart.php", "/shopping-cart/", "/my-account/orders", "/wp-login.php", "/check%6Fut/", "/sign-in",
                     "/orders/7", "/img.php?action=delete", "/account"):
            self.assertTrue(pull_site.off_limits("https://a.example" + path), path)
        for path in ("/", "/about", "/cartoons", "/accountants", "/plugins/woo/cart.css", "/order-online", "/image?id=3"):
            self.assertIsNone(pull_site.off_limits("https://a.example" + path), path)

    def test_robots_longest_rule_wildcards_and_groups(self):
        robots = pull_site.Robots("User-agent: other\nDisallow: /\n\nUser-agent: a\nUser-agent: *\nDisallow: /x\nAllow: /x/ok\nDisallow: /*.php$\nDisallow: /*?peek=\n")
        for path, allowed in (("/", True), ("/x", False), ("/x/ok/1", True), ("/a.php", False), ("/a.php5", True), ("/q?peek=1", False), ("/q?p=1", True)):
            self.assertEqual(robots.allows("https://a.example" + path), allowed, path)
        coded = pull_site.Robots("User-agent: *\nDisallow: /about\nDisallow: /%7Eme\nDisallow: /caf%c3%a9\n")
        for path in ("/%61bout", "/~me", "/caf%C3%A9", "/café"):
            self.assertFalse(coded.allows(pull_site.clean("https://a.example" + path)), path)
        longest = pull_site.Robots("User-agent: *\nAllow: /%61\nDisallow: /ab\n")
        self.assertEqual([longest.allows("https://a.example" + path) for path in ("/ab", "/ac")], [False, True])
        named = pull_site.Robots("User-agent: *\nDisallow:\n\nUser-agent: Brand-Folder\nDisallow: /")
        self.assertFalse(named.allows("https://a.example/"))

    def test_clean(self):
        self.assertEqual(pull_site.clean("../b c#d", "https://A.example/x/y"), "https://a.example/b%20c")
        for bad in ("ftp://a.example/", "https://me:pw@a.example/", "javascript:alert(1)", "https://[bad/", "mailto:a@b.example"):
            self.assertIsNone(pull_site.clean(bad), bad)

    def test_colors(self):
        for given, code in (("#ABC", "#aabbcc"), ("#11223344", "#11223344"), ("#112233ff", "#112233"), ("rgb(1,2,3)", "#010203"),
                            ("rgba(255, 0, 0, .5)", "#ff000080"), ("rgb(1 2 3 / 100%)", "#010203"), ("hsl(9, 9%, 9%)", "hsl(9, 9%, 9%)")):
            self.assertEqual(pull_site.color_code(given), code)

    def test_colors_written_with_variables(self):
        styles = pull_site.Styles()
        styles.read(":root{--Primary:160 33% 27%;--ink:rgb(1 2 3 / var(--o))}.a{background-color:rgb(47 93 80 / var(--tw-bg-opacity, 1))}"
                    ".b{color:rgba(47,93,80,var(--tw-text-opacity))}.c{color:hsl(var(--Primary))}.d{color:rgb(9 9 9 / var(--a, var(--b, 1)))}"
                    ".e{color:hsl(var(--Primary) / .5)}", "a.css", "https://a.example/a.css")
        got = {c["value"]: c for c in styles.color_list()}
        self.assertEqual({v: c["count"] for v, c in got.items()}, {"#2f5d50": 2, "hsl(var(--Primary))": 1, "#090909": 1, "#010203": 1, "hsl(var(--Primary) / .5)": 1})
        self.assertEqual(got["hsl(var(--Primary))"]["built_from"], ["--Primary"])
        self.assertEqual(styles.named["--Primary"], ["160 33% 27%"])
        self.assertEqual(got["#010203"]["variables"], ["--ink"])
        self.assertNotIn("built_from", got["#2f5d50"])

    def test_a_variable_written_two_ways_is_one_variable(self):
        styles = pull_site.Styles()
        styles.read(":root{--w:#fff}.x{--w:#FFFFFF}p{color:var(--w)}", "a.css", "https://a.example/a.css")
        self.assertEqual([(c["variables"], c["through_variables"]) for c in styles.color_list()], [(["--w"], 1)])

    def test_a_missing_folder_is_not_taken_for_a_site(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(pull_site, "Fetcher", side_effect=AssertionError("network")):
            for source in ("dist/site", "./site", "~/no-such-folder-here", "site", "example.org/en", "../a.b", __file__):
                with self.assertRaisesRegex(pull_site.Fatal, "is not a folder on this machine", msg=source):
                    pull_site.pull(source, os.path.join(tmp, "out"))
            for source in ("example.org", "www.example.org/", "https://example.org/en"):
                with self.assertRaisesRegex(AssertionError, "network", msg=source):
                    pull_site.pull(source, os.path.join(tmp, "out"))


class BrokenThingsTest(Case):
    """Nothing a site sends may cost more than the page or file it is in, and the summary says what was lost."""

    PAGES = {
        "<![ e": ("text/html", "<p>one</p><![ endif]--><p>kept</p>"), "<![foo": ("text/html", "<p>one</p><![foo]><p>kept</p>"),
        "<![if": ("text/html", "<![if !IE]><p>kept</p><![endif]>"), "<![cut": ("text/html", "<p>kept</p><![ endif"), "<!": ("text/html", "<p>kept</p><!-<!DOCTYPE [<!x"),
        "undefined": ("text/html; charset=undefined", "<p>kept</p>"), "halves": ("text/html; charset=unicode_escape", "<p>kept \\ud83d</p>"),
        "data": ("text/html", '<p>kept</p><script type="application/ld+json">{"sameAs":["https://x.example/\\ud83d","https://www.instagram.com/jk"],"logo":"\\ud83d.png"}</script>'),
        "deep": ("text/html", '<p>kept</p><script type="application/ld+json">%s</script>' % ("[" * 100000)),
        "hrefs": ("text/html", "<p>kept</p>" + "".join('<a href="%s">x</a><img src="%s"><link rel=stylesheet href="%s"><form action="%s">' % ((bad,) * 4) for bad in (
            "http://[bad/", "http://a.example:99999/", "//", "http://\u2100.example/", "http://%s.example/" % ("a" * 70), "http://a..b/", "&#xD83D;", "http://a.example:x/", "\x7f", "?"))),
    }

    def test_broken_pages_cost_nothing_else(self):
        files = {"/b%d" % i: page for i, page in enumerate(self.PAGES.values())}
        files["/"] = ("text/html", "<p>Home</p>" + "".join('<a href="%s">x</a>' % path for path in files) + '<img src="/a.png">')
        site, inv = self.pull_files(dict(files, **{"/a.png": ("image/png", png(1))}), {})
        pages = {p["url"].replace(site.url, "/"): p for p in inv["pages"]}
        for i, name in enumerate(self.PAGES):
            with self.subTest(name):
                self.assertIn("kept", brandlib.read(self.tmp, "out", pages["/b%d" % i]["text_file"]))
        self.assertIn("/a.png", site.asked)
        self.assertEqual([s["url"] for s in inv["social"]], ["https://www.instagram.com/jk"])

    @unittest.skipUnless(hasattr(signal, "setitimer"), "this system has no timer to interrupt with")
    def test_one_that_still_cannot_be_read_is_lost_alone_and_named(self):
        real_page, real_read = pull_site.Page.feed, pull_site.Styles.read

        def feed(page, text):
            if "Our story" in text and "2011" in text:
                raise TypeError("a fault nobody has met yet")
            real_page(page, text)

        def read(styles, css, where, base):
            if ".more" in css:
                raise KeyError("another")
            if "stock-amber" in css:
                time.sleep(5)
            real_read(styles, css, where, base)

        with mock.patch.object(pull_site, "READ_DEADLINE", 0.5), mock.patch.object(pull_site.Page, "feed", feed), \
                mock.patch.object(pull_site.Styles, "read", read), mock.patch.object(brandlib, "svg_is_unsafe", side_effect=ValueError):
            site, inv = self.pull_files({})
        lost = [n.replace(site.url, "/") for n in inv["notes"] if n.startswith("Lost: ")]
        for start in ("Lost: page at /about, broken", "Lost: stylesheet at /css/more.css, broken", "Lost: the page's own styles at /, took longer",
                      "Lost: image at /img/mark.svg, broken"):
            self.assertEqual(len([n for n in lost if n.startswith(start)]), 1, (start, lost))
        self.assertEqual({p["url"].replace(site.url, "/") for p in inv["pages"]}, {"/", "/shop/"})
        self.assertIn("#d97742", {c["value"] for c in inv["colors"]})
        self.assertTrue([i for i in inv["images"] if i["file"]])

    def test_a_disk_error_still_stops_the_pull(self):
        with mock.patch.object(pull_site.Pull, "save", side_effect=OSError("disk full")), Site() as site, self.assertRaises(OSError):
            self.pull(site.url)

    def test_broken_addresses_and_waits(self):
        for bad in ("https://x.example/\ud83d", "https://\ud83d.example/", "http://[bad/", "http://a.example:99999/", "http://\u2100.example/", "http://"):
            self.assertIsNone(pull_site.clean(bad), ascii(bad))
        self.assertEqual(pull_site.Robots("User-agent: *\nCrawl-delay: %s" % ("9" * 400)).delay, 86400)

    def test_a_redirect_sent_as_raw_utf8_is_followed(self):
        site, inv = self.pull_files({"/caf%C3%A9": ("text/html", "<p>Our room</p>"), "/": ("text/html", '<a href="/room">x</a>')}, {"/room": "/caf\u00e9"})
        self.assertIn(site.url + "caf%C3%A9", [p["url"] for p in inv["pages"]])


class HardPagesTest(Case):
    """Valid pages and styles that are easy to misread."""

    def styles(self, css):
        styles = pull_site.Styles()
        styles.read(css, "a.css", "https://a.example/a.css")
        return styles

    def test_an_import_keeps_its_whole_address(self):
        fonts = "https://fonts.googleapis.com/css2?family=Karla:wght@400;700&family=Fira+Sans:wght@400;600&display=swap"
        for form in ("@import url('%s');", '@import url("%s") screen;', "@import url(%s);", "@import '%s';", '@import"%s";'):
            styles = self.styles(form % fonts + "p{color:#010203}")
            self.assertEqual([i[0] for i in styles.imports], [fonts], form)
            self.assertEqual(list(styles.colors), ["#010203"], form)
        inv = self.pull_files({"/css/site.css": ("text/css", "@import url('%s');" % fonts)})[1]
        self.assertEqual({f["name"]: f["loaded_from"] for f in inv["fonts"] if f["name"] in ("Karla", "Fira Sans")},
                         {"Karla": [pull_site.clean(fonts)], "Fira Sans": [pull_site.clean(fonts)]})

    def test_styles_in_a_page_follow_its_base(self):
        page = '<base href="/"><style>.a{background:url(img/hero.png)}</style><p style="background:url(img/side.png)">Tea</p>'
        site, inv = self.pull_files({"/shop/": ("text/html", page), "/img/hero.png": ("image/png", png(31)), "/img/side.png": ("image/png", png(32))})
        got = {i["url"] for i in inv["images"] if i["file"]}
        self.assertLessEqual({site.url + "img/hero.png", site.url + "img/side.png"}, got)

    def test_a_head_left_open_ends_at_the_body(self):
        for body in ("<body>", ""):
            page = pull_site.Page("https://a.example/", "<html><head><title>T</title><noscript><img src=p.gif></noscript><meta name=a content=b>"
                                  + body + "<h1>Our story</h1><p>We opened in 2011.</p></html>")
            self.assertEqual((page.title, page.text()), ("T", "Our story\nWe opened in 2011.\n"))
            self.assertEqual(page.headings, [{"level": 1, "text": "Our story"}])

    def test_every_space_in_an_address_is_kept(self):
        self.assertEqual(pull_site.clean("/img/a  b.png", "https://a.example/"), "https://a.example/img/a%20%20b.png")
        self.assertEqual(pull_site.clean(" \n/img/a\n\tb.png\n", "https://a.example/"), "https://a.example/img/ab.png")

    def test_a_phone_link_adds_nothing_to_the_link_before_it(self):
        page = pull_site.Page("https://a.example/", '<a href="/tea">Tea</a><a href="tel:1">Our story</a><a>About</a>')
        self.assertEqual(page.links, [["https://a.example/tea", "Tea"]])

    def test_colors_written_as_names_or_new_functions(self):
        styles = self.styles("a{color:navy;background:url(red.png) OKLCH(60% .1 20);border:1px solid darkslategray}"
                             ":root{--ink:maroon;--label:red wine}p{font-family:Gold;transition:color 1s;animation:tan 1s;color:var(--ink)}")
        self.assertEqual(set(styles.colors), {"navy", "oklch(60% .1 20)", "darkslategray", "maroon"})
        self.assertEqual({c["value"]: c["variables"] for c in styles.color_list()}["maroon"], ["--ink"])

    def test_a_plainly_named_font_is_listed(self):
        for value, name in (("Lora", "Lora"), ('"Lora, Roman",serif', "Lora, Roman"), ("Open Sans, Arial", "Open Sans"), ("FontAwesome ! IMPORTANT", "FontAwesome"),
                            ('"M+ 1p",serif', "M+ 1p"), ('"\\5FAE\\8F6F"', "\u5fae\u8f6f"), ("Font\\ Awesome\\ 5", "Font Awesome 5"), ('"Rockin\'",serif', "Rockin'"), ('"Work  Sans",  serif', "Work  Sans"), ("Open \n Sans", "Open Sans"),
                            ("Rockin\\'", "Rockin'"), ('"A{B};C",serif', "A{B};C"), ('"Say \\"Hi\\", Bob"', 'Say "Hi", Bob')):
            with self.subTest(value):
                styles = self.styles("p{FONT-family:%s}" % value)
                self.assertEqual(([(f["name"], f["count"]) for f in styles.font_list()], styles.font_settings), ([(name, 1)], {}))

    def test_every_other_font_setting_is_kept_word_for_word(self):
        for setting in ("font-family: var(--a), serif", "font-family: Lora, var(--a)", "font-family: Source Sans 3,serif", "font-family: env(--x)", "font-family: none, Lora",
                        "font: 700 1rem/1.5 Lora, serif", "font: var(--w) var(--s)/1.5 var(--f, Inter)", "font: menu", "font: 0/0 a", 'font: 1rem "Work  Sans"', 'font: 1rem "A;B{C}"'):
            with self.subTest(setting):
                styles = self.styles("p{%s}" % setting)
                self.assertEqual((styles.font_list(), [f["setting"] for f in styles.font_setting_list()]), ([], [setting]))
        styles = self.styles("p{font-family:inherit;font:initial}")
        self.assertEqual((styles.font_list(), styles.font_setting_list()), ([], []))

    def test_a_font_behind_variables_shows_every_value(self):
        long = ",".join(["Arial"] * 60 + ["Karla"])
        styles = self.styles(":root{--_body:Lora;--heading:var(--_body), serif;--loop:var(--loop)}.promo{--heading:%s}"
                             "h1{font-family:var(--heading,Arial)}b{font:var(--loop)}i{font-family:var(--unset)}" % long)
        self.assertEqual({f["setting"]: f["variables"] for f in styles.font_setting_list()}, {
            "font-family: var(--heading,Arial)": ["--heading", "--_body"], "font: var(--loop)": ["--loop"], "font-family: var(--unset)": ["--unset"]})
        self.assertEqual(styles.named, {"--heading": ["var(--_body), serif", long], "--_body": ["Lora"], "--loop": ["var(--loop)"], "--unset": []})

    def test_marks_inside_quotes_hide_no_font(self):
        for before, after in (('input[accept="image/*"]{color:red}', "/* footer */"), ('[style*="url("]{color:red}', "p{color:rgb(0,0,0)}")):
            with self.subTest(before):
                self.assertEqual([f["name"] for f in self.styles(before + "h1{font-family:Lora}" + after).font_list()], ["Lora"])

    def test_a_variable_set_by_a_property_rule(self):
        styles = self.styles('@property --f{syntax:"*";inherits:true;initial-value:Lora,serif}p{font-family:var(--f)}')
        self.assertEqual((styles.font_setting_list()[0]["variables"], styles.named), (["--f"], {"--f": ["Lora,serif"]}))

    def test_where_a_font_face_comes_from(self):
        styles = self.styles("@font-face{font-family:A;src:local('Arial')}@font-face{font-family:B;src:url(data:font/woff2;base64,AA==)}"
                             "@font-face{font-family:C;src:local(C),url(c.woff2)}")
        self.assertEqual({f["name"]: f["loaded_from"] for f in styles.font_list()},
                         {"A": ["the reader's own Arial"], "B": ["inside the stylesheet"], "C": ["https://a.example/c.woff2"]})

    def test_words_right_after_an_open_head(self):
        page = pull_site.Page("https://a.example/", "<html><head> <title>T</title>\nWelcome to our tea shop.<p>Open daily.</p></html>")
        self.assertEqual((page.title, page.text()), ("T", "Welcome to our tea shop.\nOpen daily.\n"))

    def test_lines_show_while_the_pull_runs(self):
        with mock.patch("builtins.print") as shown:
            pull_site.tell("wait")
        shown.assert_called_once_with("wait", flush=True)
        self.assertIs(pull_site.pull.__defaults__[-1], pull_site.tell)

    def test_a_longer_wait_is_said(self):
        said = []
        with mock.patch.object(pull_site.time, "sleep"), Site(dict(FILES, **{"/robots.txt": ("text/plain", "User-agent: *\nCrawl-delay: 10")})) as site:
            pull_site.pull(site.url, os.path.join(self.tmp, "slow"), allow_loopback=True, say=said.append)
        self.assertEqual([line for line in said if "seconds between" in line],
                         ["The site asks for 10 seconds between requests, so this pull can take up to 13 minutes."])

    def test_a_stopped_pull_leaves_no_half_source(self):
        out = os.path.join(self.tmp, "stopped")

        def stop(job):
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(5)
        self.addCleanup(signal.signal, signal.SIGTERM, signal.getsignal(signal.SIGTERM))
        site = os.path.join(self.tmp, "site")
        os.mkdir(site)
        brandlib.write("<p>Tea</p>", site, "index.html")
        with mock.patch.object(pull_site.Pull, "run", stop), mock.patch.object(sys, "argv", ["pull_site.py", site, out]):
            with self.assertRaises(SystemExit) as stopped:
                pull_site.main()
        self.assertEqual((stopped.exception.code, os.path.exists(os.path.join(out, "source"))), (143, False))


class WhereItWritesTest(Case):
    def test_not_in_a_git_repository_unless_told(self):
        repo = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(repo, ".git"))
        with Site() as site:
            with self.assertRaisesRegex(pull_site.Fatal, "inside the git repository"):
                self.pull(site.url, "repo/brands/jk")
            self.assertEqual(site.asked, [])
            self.pull(site.url, "repo/brands/jk", allow_git=True)

    def test_a_second_pull_into_the_same_folder_never_removes_the_first(self):
        other = os.path.join(self.tmp, "out", "source")
        with Site() as site:
            start = pull_site.Fetcher.__init__

            def slow(fetcher, *args, **kw):  # the other pull gets there after this one has checked
                os.makedirs(os.path.join(other, "pages"))
                start(fetcher, *args, **kw)

            with mock.patch.object(pull_site.Fetcher, "__init__", slow), self.assertRaises((pull_site.Fatal, OSError)):
                self.pull(site.url)
        self.assertTrue(os.path.isdir(os.path.join(other, "pages")))

    def test_evidence_and_filled_files_are_never_overwritten(self):
        os.makedirs(os.path.join(self.tmp, "out", "facts"))
        brandlib.write("mine", self.tmp, "out", "facts", "facts.md")
        with Site() as site:
            folder, _ = self.pull(site.url)
            self.assertEqual(brandlib.read(folder, "facts", "facts.md"), "mine")
            before = len(site.asked)
            with self.assertRaisesRegex(pull_site.Fatal, "already holds a source folder"):
                self.pull(site.url)
            self.assertEqual(len(site.asked), before)


class FolderSourceTest(Case):
    def setUp(self):
        super().setUp()
        self.files = os.path.join(self.tmp, "juniper-app")
        for path, (_, body) in dict(((p, f[:2]) for p, f in FILES.items()), **{
                "/index.html": FILES["/"], "/about.html": ("", ABOUT), "/css/loose.css": ("", ".x{color:#445566}"),
                "/node_modules/dep/dep.css": ("", ".x{color:#999999}"), "/img/unused logo.png": ("", png(9))}).items():
            if path.endswith((".html", ".css", ".png", ".svg")):
                full = os.path.join(self.files, path.lstrip("/"))
                os.makedirs(os.path.dirname(full), exist_ok=True)
                with open(full, "wb") as f:
                    f.write(body.encode() if isinstance(body, str) else body)

    def pull_folder(self):
        with mock.patch.object(pull_site.socket, "create_connection", side_effect=AssertionError("network")), \
                mock.patch.object(pull_site.socket, "getaddrinfo", side_effect=AssertionError("network")):
            return self.pull(self.files)

    def test_same_inventory_from_a_folder_with_no_network(self):
        folder, inv = self.pull_folder()
        self.assertEqual([p["url"] for p in inv["pages"]], ["index.html", "about.html"])
        self.assertEqual({s["url"] for s in inv["stylesheets"]}, {"css/site.css", "css/more.css", "css/loose.css"})
        colors = {c["value"]: c for c in inv["colors"]}
        self.assertIn("css/site.css", colors["#2f5d50"]["seen_in"])
        self.assertIn("#445566", colors)
        self.assertNotIn("#999999", colors)
        roles = {i["url"]: i["role"] for i in inv["images"] if i["file"]}
        self.assertEqual((roles["img/jk-main.png"], roles["img/unused%20logo.png"], roles["img/tins.png"]), ("logo", "logo", "photo"))
        self.assertNotIn("folder.invalid", brandlib.read(folder, "source", "inventory.json"))
        with Site() as site:
            _, web = self.pull(site.url, "web")
        self.assertEqual(set(web), set(inv))

    def test_one_file_has_one_address_however_it_is_written(self):
        site = os.path.join(self.tmp, "plain")
        os.makedirs(site)
        for name, body in (("logo@2x, (1).png", png(33)), ("style.css", b"p{color:#010203}"),
                           ("index.html", b'<link rel=stylesheet href="style.css?ver=6.1"><img src="logo@2x, (1).png?v=2"><img src="logo%402x,%20(1).png">')):
            with open(os.path.join(site, name), "wb") as f:
                f.write(body)
        inv = self.pull(site, "plain-out")[1]
        self.assertEqual([i["url"] for i in inv["images"]], ["logo%402x%2C%20%281%29.png"])
        self.assertEqual([(s["url"], s["seen_on"]) for s in inv["stylesheets"]], [("style.css", "index.html")])

    def test_a_linked_stylesheet_is_read_before_the_ones_no_page_links(self):
        site = os.path.join(self.tmp, "many")
        os.makedirs(os.path.join(site, "a"))
        for name, body in [("index.html", '<link rel=stylesheet href="style.css?ver=6"><link rel=stylesheet href="s@2.css">'),
                           ("style.css", "p{color:#010203}"), ("s@2.css", "p{color:#040506}")] + [("a/%02d.css" % n, "p{top:0}") for n in range(30)]:
            brandlib.write(body, site, name)
        inv = self.pull(site, "many-out")[1]
        self.assertEqual([s["url"] for s in inv["stylesheets"]][:2], ["style.css", "s%402.css"])

    def test_what_a_linked_stylesheet_imports_is_read_before_the_ones_no_page_links(self):
        site = os.path.join(self.tmp, "imports")
        os.makedirs(os.path.join(site, "a"))
        for name, body in [("index.html", '<link rel=stylesheet href="style.css">'), ("style.css", "@import 'z/palette.css';p{color:#010203}")] + [
                ("a/%02d.css" % n, "p{top:0}") for n in range(30)]:
            brandlib.write(body, site, name)
        os.makedirs(os.path.join(site, "z"))
        brandlib.write("p{color:#040506}", site, "z/palette.css")
        inv = self.pull(site, "imports-out")[1]
        self.assertEqual([s["url"] for s in inv["stylesheets"]][:2], ["style.css", "z/palette.css"])

    def test_a_file_name_that_is_not_utf8_reads_its_own_file(self):
        site = os.path.join(self.tmp, "names")
        os.makedirs(site)
        try:
            brandlib.write("<p>first</p>", site, "\udcff.html")
            brandlib.write("<p>second</p>", site, "\ufffd.html")
        except (OSError, UnicodeError):
            self.skipTest("this disk takes only UTF-8 names")
        folder, inv = self.pull(site, "names-out")
        self.assertEqual({p["url"]: brandlib.read(folder, p["text_file"]) for p in inv["pages"]}, {"%FF.html": "first\n", "%EF%BF%BD.html": "second\n"})

    def test_a_link_out_of_the_folder_is_not_followed(self):
        outside = os.path.join(self.tmp, "private.png")
        with open(outside, "wb") as f:
            f.write(png(77))
        os.symlink(outside, os.path.join(self.files, "img", "way-out.png"))
        _, inv = self.pull_folder()
        self.assertEqual([i["file"] for i in inv["images"] if "way-out" in i["url"]], [None])

    def test_the_brand_folder_cannot_sit_inside_its_source(self):
        with self.assertRaisesRegex(pull_site.Fatal, "can't sit inside"):
            self.pull(self.files, "juniper-app/brand")

    def test_a_folder_with_nothing_to_read(self):
        os.makedirs(os.path.join(self.tmp, "empty"))
        with self.assertRaisesRegex(pull_site.Fatal, "holds no HTML"):
            self.pull(os.path.join(self.tmp, "empty"))


if __name__ == "__main__":
    unittest.main()
