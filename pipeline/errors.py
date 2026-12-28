"""What ends a pipeline command before the pull request is there."""


class ActionNeededError(Exception):
    """The pipeline cannot go on by itself; the text says what to do next."""
