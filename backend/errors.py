class ApiError(Exception):
    """An error that is returned to the frontend as {"error": message}."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message
