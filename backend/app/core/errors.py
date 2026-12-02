class AppError(Exception):
    def __init__(self, message: str, status_code: int = 422, code: str = "validation_error"):
        self.message = message
        self.status_code = status_code
        self.code = code
        super().__init__(message)


class LeaseLost(Exception):
    """A fenced worker must stop writing after another worker takes its lease."""
