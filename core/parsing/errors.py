class FileProblem(Exception):
    """A problem with a file, worded for the person who uploaded it."""

    def __init__(self, message: str, *, code: str = "unreadable"):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsupportedFile(FileProblem):
    """Refused at upload."""

    def __init__(self, message: str):
        super().__init__(message, code="unsupported")


class ParseError(FileProblem):
    """The file was accepted but could not be read. Retrying will not help."""
