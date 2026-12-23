class DocumentError(Exception):
    """A problem with the file itself. Retrying will not help, so the job fails at once."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message
