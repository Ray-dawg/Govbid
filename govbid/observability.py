"""Request IDs, structured log fields, and a small metrics registry in the Prometheus text format.

* Every request has an ID: the caller's ``X-Request-ID`` when it is a sane token, otherwise a new one. It is
  returned in the response and written on every log line made while the request is handled, so one failing request
  can be followed through the logs. Every line also names the business the work is for (an id, never a name or
  any content) so a business's lines can be pulled out, and nothing else of anyone's.
* The metrics are counts and timings of the service itself, never of any business's content.
* Metrics are served only to a holder of ``METRICS_TOKEN`` (see ``routes_health``); with no token set, they are not served.
"""

from __future__ import annotations

import re
import threading
from collections import defaultdict
from contextvars import ContextVar

request_id_var: ContextVar[str] = ContextVar("govbid_request_id", default="")

_SANE_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


def accept_request_id(value: str | None) -> str | None:
    """The caller's request ID if it is safe to put in a log line and a header, else None."""
    return value if value and _SANE_ID.fullmatch(value) else None


def route_template(scope: dict) -> str:
    """The matched route as a template (``/api/bids/{bid_id}``), never the raw path: a label made of raw paths would
    hold ids and guesses, and would grow without limit. Routes included under a prefix report only their own part,
    so the prefix is recovered by finding where the route's own pattern matches the real path."""
    route = scope.get("route")
    own = getattr(route, "path", None)
    regex = getattr(route, "path_regex", None)
    if not own or regex is None:
        return "unmatched"
    path = scope.get("path", "")
    for i, ch in enumerate(path):
        if ch == "/" and regex.match(path[i:]):
            return path[:i] + own
    return own


METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"})
MAX_SERIES = (
    2000  # the most distinct (method, route, status) combinations the registry will ever hold
)

# The upper bounds, in seconds, of the request-duration histogram.
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


def _labels(pairs: tuple[tuple[str, str], ...]) -> str:
    if not pairs:
        return ""
    inner = ",".join(f'{k}="{_escape(v)}"' for k, v in pairs)
    return "{" + inner + "}"


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class Metrics:
    """Counters and one histogram. Small on purpose: it is read once a scrape, written once a request."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests: dict[tuple[tuple[str, str], ...], int] = defaultdict(int)
        self._duration: dict[tuple[tuple[str, str], ...], list[float]] = {}

    def reset(self) -> None:
        """Forget every count (for tests that count requests; the service itself never resets)."""
        with self._lock:
            self._requests.clear()
            self._duration.clear()

    def observe_request(self, method: str, route: str, status: int, seconds: float) -> None:
        # A label value comes from the outside world (a method a client invents, a route nobody wrote), so every
        # one is bounded: the method is one of a fixed set, the status is a real HTTP status, and however many
        # distinct combinations arrive the registry never holds more than MAX_SERIES (the rest are counted together).
        method = method if method in METHODS else "other"
        status = status if 100 <= status <= 599 else 599
        key = (("method", method), ("route", route), ("status", str(status)))
        dkey = (("method", method), ("route", route))
        with self._lock:
            if key not in self._requests and len(self._requests) >= MAX_SERIES:
                route = "overflow"
                key = (("method", method), ("route", route), ("status", str(status)))
                dkey = (("method", method), ("route", route))
            self._requests[key] += 1
            cells = self._duration.setdefault(
                dkey, [0.0] * (len(BUCKETS) + 2)
            )  # buckets, +Inf, sum
            for i, bound in enumerate(BUCKETS):
                if seconds <= bound:
                    cells[i] += 1
            cells[len(BUCKETS)] += 1  # +Inf = the count
            cells[len(BUCKETS) + 1] += seconds

    def render(self, extra: str = "") -> str:
        lines = [
            "# HELP govbid_http_requests_total Requests handled, by method, route template and status.",
            "# TYPE govbid_http_requests_total counter",
        ]
        with self._lock:
            for key, n in sorted(self._requests.items()):
                lines.append(f"govbid_http_requests_total{_labels(key)} {n}")
            lines += [
                "# HELP govbid_http_request_duration_seconds Request time in seconds.",
                "# TYPE govbid_http_request_duration_seconds histogram",
            ]
            for key, cells in sorted(self._duration.items()):
                for i, bound in enumerate(BUCKETS):
                    lines.append(
                        f"govbid_http_request_duration_seconds_bucket{_labels((*key, ('le', str(bound))))} {int(cells[i])}"
                    )
                lines.append(
                    f"govbid_http_request_duration_seconds_bucket{_labels((*key, ('le', '+Inf')))} {int(cells[len(BUCKETS)])}"
                )
                lines.append(
                    f"govbid_http_request_duration_seconds_sum{_labels(key)} {cells[len(BUCKETS) + 1]:.6f}"
                )
                lines.append(
                    f"govbid_http_request_duration_seconds_count{_labels(key)} {int(cells[len(BUCKETS)])}"
                )
        return "\n".join(lines) + "\n" + extra


metrics = Metrics()

# A gauge the daily audit-chain check sets: how many businesses' chains failed verification at the last check.
_gauges: dict[str, float] = {}
_gauge_lock = threading.Lock()


def set_gauge(name: str, value: float) -> None:
    with _gauge_lock:
        _gauges[name] = value


def gauge(name: str, default: float = 0.0) -> float:
    with _gauge_lock:
        return _gauges.get(name, default)


def exposition(
    name: str, kind: str, help_text: str, samples: list[tuple[dict[str, str], float]]
) -> str:
    """One metric family in the text format."""
    out = [f"# HELP {name} {help_text}", f"# TYPE {name} {kind}"]
    for labels, value in samples:
        out.append(
            f"{name}{_labels(tuple(sorted(labels.items())))} {value:.12g}"
        )  # a timestamp needs 10+ digits
    return "\n".join(out) + "\n"
