class Rejected(ValueError):
    def __init__(self, code: str, message: str, *, offset: int | None = None, status: int = 400):
        super().__init__(message)
        self.code = code
        self.offset = offset
        self.status = status

    def view(self):
        result = {"code": self.code, "message": str(self)}
        if self.offset is not None:
            result["offset"] = self.offset
        return result
