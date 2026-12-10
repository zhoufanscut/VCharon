"""vcharon agent-guide [TOPIC ...]: the all-in-one AI agent contract (AGENT_GUIDE.md) and deep
topics, one Markdown file per topic in this folder, so what an agent reads always matches the
vcharon it runs. The files are read with importlib.resources, which finds them in a checkout, a
wheel or a frozen binary alike."""

from __future__ import annotations

from importlib import resources

from ..proto import VCharonError

# the deep topics, in reading order; each is <topic>.md here, and starts with a `# <title>` line
TOPICS = ("start", "member", "post", "watch", "claude", "codex", "opencode", "agy", "read",
          "rules", "lobby", "lead", "end", "errors", "json")
AGENT_GUIDE_FILE = "AGENT_GUIDE.md"


def agent_guide():
    """The all-in-one AI agent operating contract, as shipped."""
    return resources.files(__name__).joinpath(AGENT_GUIDE_FILE).read_text(encoding="utf-8")


def text(topic):
    """The topic's Markdown, as shipped."""
    return resources.files(__name__).joinpath(topic + ".md").read_text(encoding="utf-8")


def unknown(topic):
    return VCharonError("config", "there is no guide topic %r" % topic,
                        hint="the topics are %s and %s: vcharon agent-guide"
                        % (", ".join(TOPICS[:-1]), TOPICS[-1]))


def page(topics=()):
    """What vcharon agent-guide prints: the all-in-one contract alone, or each topic named as it
    prints alone, in the order given, one blank line between (every topic ends in one newline).
    A topic named twice prints once, where it was first named. An unknown topic refuses them all
    before any is printed: a part of the guide followed by an error would read as the whole."""
    if not topics:
        return agent_guide()
    for topic in topics:
        if topic not in TOPICS:
            raise unknown(topic)
    return "\n".join(text(topic) for topic in dict.fromkeys(topics))
