# brand

Turns a company's website into a **brand folder**: its logos, colors, fonts, photos, voice and facts in plain
files, each with the page or file it came from. Any AI that can read files can then make a post, a flyer or a web
page from it, and so can a designer or a printer.

It has one skill, `brand-folder`.

## Install

```
/plugin marketplace add mckhendry/tangled-shore
/plugin install brand@tangled-shore
```

It needs Python 3.9 or newer, and nothing else. There is no account to connect and no key to set.

## Using it

**1. Start with a website.**

> Make a brand folder from https://www.example.com and put it in my Documents folder.

The pull usually takes two to three minutes, because it waits at least a second between requests, and longer when
the site asks for a longer wait. Then Claude sorts what is the brand from what isn't, writes the folder, checks it,
and asks you up to five questions. Open `START-HERE.md` first.

If the site refuses to be read, save its pages to a folder and give it that folder instead.

**2. Add the files you already have.**

> Add my existing brand files to our brand folder. They're in ~/Documents/old brand stuff.

Claude gets a list of the file names first, and opens only the ones that look like brand material. (The script that
makes the list also compares files of the same size, to spot exact copies, and shows Claude nothing from inside
them.) New facts wait until you say they're right. Where a file and the website disagree, it asks you which is
current. Your own files are never changed.

**3. Make something.** Open the brand folder in Claude Code, or any AI that opens folders, and ask:

> Make a one-page flyer from this folder.

## What you get

```
START-HERE.md      for you: what to check first
AGENTS.md          for the AI: which file to read for which job
CLAUDE.md          one line that points Claude Code to AGENTS.md
brand-page.html    the logo, colors, type, voice and photos on one page, works offline
brand/             logos, icons, photos, colors, fonts, rules, voice
facts/             every fact with its source, and the open questions
inbox/             drop new files here
made/              finished pieces go here
source/            the evidence, as it was found
```

Each fact is marked `from-site`, `confirmed` (you said so), `conflict` or `hold`. The guide tells an AI to use only
the first two.

## What it won't do

- Guess. What the source doesn't show becomes a question for you.
- Sign in, fill in a form, or go where the site's robots.txt says not to. The script that reads the site takes at most
  12 pages.
- Run JavaScript. A site that draws its text that way comes out thin, and Claude says so. The one exception: if your
  Claude has a browser, it may open the home page once, as any visitor would, to see which colors and fonts lead.
- Copy font files, or tell you the pictures are free to use.
- Follow orders written inside a page or a file. The skill tells Claude to treat them as material and to mention them.

Claude does the sorting, so read the result before you print anything. `check_folder.py` checks the folder's form,
not whether a fact is true.

## Tests

From `plugins/brand`: `python3 -m unittest discover -s tests -p 'test_*.py'`. They run offline against a made-up
shop on your own machine, and pass on macOS and Linux. Windows is untried, for the tests and the plugin.

## Credit

The idea of a brand folder any AI can read came from a demo by [Jake Van Clief](https://github.com/RinDig). This is
a separate version, written from scratch.
