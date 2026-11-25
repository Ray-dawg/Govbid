"""Repository-level errors. Callers translate these to HTTP codes; none are swallowed."""


class NotFound(LookupError):
    pass


class Conflict(RuntimeError):
    """The requested change conflicts with current state (e.g. approval already decided)."""
