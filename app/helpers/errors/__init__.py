# errors submodule for agent-zero extensions


class HandledException(Exception):
    """Raised when an extension handles an error internally."""


class RepairableException(Exception):
    """Raised when an extension detects a recoverable problem and wants the agent to fix it."""