"""robots.txt, read the way RFC 9309 says to.

The Python standard library's parser has no ``*`` / ``$`` wildcards and does not pick the most
specific rule, so this is a small, tested implementation of the parts that matter:

  * the group whose ``User-agent`` names this client's product token wins; otherwise ``*``;
  * within a group the LONGEST matching path rule wins, ``Allow`` beating ``Disallow`` on a tie;
  * ``*`` matches any run of characters and a trailing ``$`` anchors the end;
  * no matching rule means allowed, and an empty ``Disallow`` allows everything.

Fetching the file is not done here (see ``fetch.py``): this module only answers "may I?".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit


@dataclass(frozen=True)
class Rule:
    allow: bool
    pattern: str

    def matches(self, path: str) -> bool:
        if self.pattern == "":
            return False  # an empty Disallow means "nothing is disallowed"
        anchored = self.pattern.endswith("$")
        body = self.pattern[:-1] if anchored else self.pattern
        regex = "".join(".*" if ch == "*" else re.escape(ch) for ch in body)
        return re.match(regex + ("$" if anchored else ""), path) is not None

    @property
    def specificity(self) -> int:
        return len(self.pattern.rstrip("$"))


@dataclass
class Group:
    agents: list[str] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    crawl_delay: float | None = None


@dataclass(frozen=True)
class RobotsDecision:
    allowed: bool
    rule: str  # the rule that decided it, or "" when none matched
    agent_group: str  # which User-agent group applied


class Robots:
    def __init__(self, groups: list[Group], *, text: str = "") -> None:
        self.groups = groups
        self.text = text

    @classmethod
    def parse(cls, text: str) -> Robots:
        groups: list[Group] = []
        current: Group | None = None
        last_was_agent = False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line or ":" not in line:
                continue
            name, _, value = line.partition(":")
            name, value = name.strip().lower(), value.strip()
            if name == "user-agent":
                if current is None or not last_was_agent:
                    current = Group()
                    groups.append(current)
                current.agents.append(value.lower())
                last_was_agent = True
                continue
            last_was_agent = False
            if current is None:
                continue
            if name in ("allow", "disallow"):
                current.rules.append(Rule(name == "allow", value))
            elif name == "crawl-delay":
                try:
                    current.crawl_delay = float(value)
                except ValueError:
                    pass
        return cls(groups, text=text)

    def _group_for(self, product: str) -> tuple[Group | None, str]:
        product = product.lower()
        specific = [g for g in self.groups if product and product in g.agents]
        if specific:
            return _merge(specific), product
        star = [g for g in self.groups if "*" in g.agents]
        if star:
            return _merge(star), "*"
        return None, ""

    def decide(self, url: str, product: str) -> RobotsDecision:
        parts = urlsplit(url)
        path = unquote(parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        group, which = self._group_for(product)
        if group is None:
            return RobotsDecision(True, "", "")
        best: Rule | None = None
        for rule in group.rules:
            if not rule.matches(path):
                continue
            if (
                best is None
                or rule.specificity > best.specificity
                or (rule.specificity == best.specificity and rule.allow and not best.allow)
            ):
                best = rule
        if best is None:
            return RobotsDecision(True, "", which)
        verb = "Allow" if best.allow else "Disallow"
        return RobotsDecision(best.allow, f"{verb}: {best.pattern}", which)

    def crawl_delay(self, product: str) -> float | None:
        group, _ = self._group_for(product)
        return group.crawl_delay if group else None


def _merge(groups: list[Group]) -> Group:
    merged = Group()
    for g in groups:
        merged.agents += g.agents
        merged.rules += g.rules
        if g.crawl_delay is not None:
            merged.crawl_delay = g.crawl_delay
    return merged


def product_token(user_agent: str) -> str:
    """``"GovBid-ingest/1.0 (contact)"`` -> ``"govbid-ingest"``: the name robots.txt groups match."""
    parts = user_agent.strip().split()
    return parts[0].split("/", 1)[0].lower() if parts else ""
