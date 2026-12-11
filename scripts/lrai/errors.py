"""Typed errors raised by the lrai library API."""


class LraiError(Exception):
    """Base class for expected engine errors safe for application adapters to handle."""


class ConfigurationError(LraiError):
    """Invalid or unavailable run configuration."""


class RunNotFoundError(LraiError):
    """The requested run does not exist or is incomplete."""


class ValidationError(LraiError):
    """A library operation received invalid user input."""


class CancelledError(LraiError):
    """The run was cancelled by its caller."""


class DeadlineExceededError(LraiError):
    """The run's wall-clock deadline has elapsed."""
