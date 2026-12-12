class Rejected(ValueError):
    def __init__(self, code: str, message: str, *, offset: int | None = None,
                 status: int = 400, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.offset = offset
        self.status = status
        self.details = details

    def view(self):
        result = {"code": self.code, "message": str(self)}
        if self.offset is not None:
            result["offset"] = self.offset
        if self.details:
            result["details"] = self.details
        return result
