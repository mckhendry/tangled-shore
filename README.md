# tangled-shore

A Claude Code plugin marketplace. Its first plugin, Spider, posts a digest of what changed in AI to a Slack
channel twice a day: new models, dev-tool releases, breakout papers, big business moves and new videos from the
creators you follow, each with a checked link. The other plugins have their own sections below.

## Install

```
/plugin marketplace add mckhendry/tangled-shore
/plugin install brand@tangled-shore
/plugin install spider@tangled-shore
/plugin install vanguard@tangled-shore
```

Spider is a scheduled job, not a skill, so installing the plugin only fetches its files. Its setup (a Slack app,
a Keychain item, one login and a settings file) is in [`plugins/spider/README.md`](plugins/spider/README.md).

## brand

Give it a company's website and it makes a folder with the logos, colors, fonts, photos, voice and facts, each with
where it came from, so any AI can make things that look and sound like that company. Nothing to set up beyond
Python 3.9. See [`plugins/brand/README.md`](plugins/brand/README.md).

## What a Spider run does

At each slot, Spider:

1. pulls lab feeds, GitHub releases, Hacker News, Hugging Face daily papers and YouTube creators, with no model;
2. runs one `claude -p` session that searches the web for what the feeds miss, groups the same event, drops what
   it already posted, and scores the rest against a taste profile;
3. checks every link answers, or was listed by its own publisher's feed this run, and drops any it already posted;
4. posts up to 8 items to Slack, each marked shipped or announced, and records them only after Slack says ok.

The rubric: models and labs first, then dev tools, breakout papers, big business moves and new videos.
Popularity is evidence, not importance, and announced is not shipped. The full rubric and the main limits are in
the plugin's README.

## What's rough in Spider

- macOS only: it runs under launchd and reads its token from the Keychain.
- Slack only: there's no other place to post yet.
- The judge (one Sonnet 5.5 session) needs a one-time login for its own blank Claude profile
  (`~/.claude-clean`), covered in setup.

## Vanguard

Ask Claude to "convene the Vanguard" on one decision that matters, and three Claude judges read the same brief and
evidence blind, then answer each other by name and return a verdict: where they agreed, where they split, who moved
and why. If a split stands, a fresh judge checks the call you make on it. Claude also starts it on its own for
high-stakes work, unless you tell it not to. It needs Python 3.9 or later. See
[`plugins/vanguard/README.md`](plugins/vanguard/README.md).

## Forks and clones

Forks and clones are welcome. This repo is here for people to read and learn from, so take what's useful. Issues
are off, and the only contributor is the owner.

## The names

The names come from Destiny. The Tangled Shore is a lawless reef where the Spider, a Fallen crime lord, runs a
network of informants and trades in what they bring him. An agent that goes out every morning and afternoon to
gather what happened, then reports back, seemed to belong there. The Vanguard is Destiny's council of three,
who weigh in before anyone moves; here, three judges read before they rule.

## License

MIT. See [`LICENSE`](LICENSE).
