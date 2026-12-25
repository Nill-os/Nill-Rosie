from fastapi import HTTPException
from fastapi.responses import JSONResponse

LIMITS = {"/api/transcribe": 50_000_000, "/api/login": 4_096}
FORM_SLACK = 100_000
NO_SLACK = {"/api/login"}
TOO_LARGE = "That upload is too large."


class BodyCap:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        limit = LIMITS.get(scope.get("path")) if scope["type"] == "http" else None
        if limit is None:
            return await self.app(scope, receive, send)
        most = limit + (0 if scope["path"] in NO_SLACK else FORM_SLACK)
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > most:
            refusal = JSONResponse({"detail": TOO_LARGE, "error": TOO_LARGE}, status_code=413)
            return await refusal(scope, receive, send)
        seen = 0

        async def counted():
            nonlocal seen
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > most:
                raise HTTPException(status_code=413, detail=TOO_LARGE)
            return message

        await self.app(scope, counted, send)
