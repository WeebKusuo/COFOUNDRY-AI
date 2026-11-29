"""Engine errors, mapped to HTTP status codes by the server."""


class EngineUnavailable(Exception):
    """The model is not loaded or cannot run (reported as HTTP 503)."""


class AudioRejected(Exception):
    """The audio cannot be decoded, is not an accepted format or is too long (HTTP 422)."""
