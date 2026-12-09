"""vcharon guide [TOPIC ...]: the agent guide, one Markdown file per topic in this folder, so the
guide an agent reads always matches the vcharon it runs. The files are read with
importlib.resources, which finds them in a checkout, a wheel or a frozen binary alike.

docs/GUIDE.md is made from the same files, for people who read the guide on the web:
`python -m vcharon.guide --write docs/GUIDE.md`; a test fails while the two differ."""

from __future__ import annotations

from importlib import resources

from .. import VERSION
from ..proto import VCharonError

# the topics, in reading order; each is <topic>.md here, and starts with a `# <title>` line
TOPICS = ("start", "member", "post", "watch", "claude", "codex", "opencode", "agy", "read",
          "rules", "lobby", "lead", "end", "errors")
AGENT_GUIDE_FILE = "AGENT_GUIDE.md"
DEFAULT = "start"
GENERATED = ("<!-- Made from src/vcharon/guide/*.md by `python -m vcharon.guide --write "
             "docs/GUIDE.md`: edit those files, then run it again. -->")


def agent_guide():
    """The all-in-one AI agent operating contract, as shipped."""
    return resources.files(__name__).joinpath(AGENT_GUIDE_FILE).read_text(encoding="utf-8")


def text(topic):
    """The topic's Markdown, as shipped."""
    return resources.files(__name__).joinpath(topic + ".md").read_text(encoding="utf-8")


def title(topic):
    """The topic's title: its first line, without the `# `."""
    first = text(topic).split("\n", 1)[0]
    return first.removeprefix("# ")


def index():
    """The topic list that vcharon guide prints when none is named."""
    lines = ["vcharon %s: the agent guide. Read a topic with vcharon guide TOPIC:" % VERSION, ""]
    lines += ["  %-8s %s" % (topic, title(topic)) for topic in TOPICS]
    lines += ["", "Before joining, read member (or lobby), rules and your CLI's topic together.",
              "For example: vcharon guide member rules codex",
              "Setup, names and new sessions: vcharon guide start",
              "Full all-in-one contract: vcharon agent-guide"]
    return "\n".join(lines) + "\n"


def unknown(topic):
    return VCharonError("config", "there is no guide topic %r" % topic,
                        hint="the topics are %s and %s: vcharon guide %s"
                        % (", ".join(TOPICS[:-1]), TOPICS[-1], DEFAULT))


def page(topics=()):
    """What vcharon guide prints: the index alone, or each topic named as it
    prints alone, in the order given, one blank line between (every topic ends in one newline).
    A topic named twice prints once, where it was first named. An unknown topic refuses them all
    before any is printed: a part of the guide followed by an error would read as the whole."""
    if not topics:
        return index()
    for topic in topics:
        if topic not in TOPICS:
            raise unknown(topic)
    return "\n".join(text(topic) for topic in dict.fromkeys(topics))


def _shift(markdown):
    """Every heading one level down, outside fenced code: a topic's `#` becomes `##`."""
    out = []
    fenced = False
    for line in markdown.split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced and line.startswith("#"):
            line = "#" + line
        out.append(line)
    return "\n".join(out)


def document():
    """docs/GUIDE.md: every topic, in order, under one title."""
    parts = [GENERATED, "", "# The vcharon agent guide", "",
             "What `vcharon guide TOPIC` prints, one section per topic. An agent lists them\n"
             "with `vcharon guide`, or prints the full all-in-one contract with\n"
             "`vcharon agent-guide` (`src/vcharon/guide/AGENT_GUIDE.md`), which always matches\n"
             "the vcharon it runs.", ""]
    parts += ["- [%s](#%s): %s" % (topic, _anchor(title(topic)), title(topic))
              for topic in TOPICS]
    for topic in TOPICS:
        parts += ["", _shift(text(topic).rstrip("\n"))]
    return "\n".join(parts) + "\n"


def _anchor(heading):
    """GitHub's anchor for a heading: lowercase, spaces to -, other marks dropped."""
    out = []
    for c in heading.lower():
        if c.isalnum() or c in "-_":
            out.append(c)
        elif c == " ":
            out.append("-")
    return "".join(out)
