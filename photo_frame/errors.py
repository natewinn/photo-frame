"""Errors the HTTP layer turns into status codes."""


class BadRequest(Exception):
    """The client sent an upload or path the service will not accept."""


class PayloadTooLarge(Exception):
    """The upload is larger than the configured limit."""
