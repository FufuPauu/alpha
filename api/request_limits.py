"""Bound actual request bytes before JSON parsing, including streamed bodies."""
from fastapi.responses import JSONResponse


class RequestBodyLimitMiddleware:
    def __init__(self,app,max_bytes=2_000_000):
        self.app=app
        self.max_bytes=max_bytes

    async def __call__(self,scope,receive,send):
        if scope["type"]!="http" or scope.get("method") not in {"POST","PUT","PATCH","DELETE"}:
            return await self.app(scope,receive,send)
        headers=dict(scope.get("headers",[]))
        try:declared=int(headers.get(b"content-length",b"0"))
        except (ValueError,TypeError):
            return await JSONResponse({"detail":"Tamaño de petición inválido"},status_code=400)(scope,receive,send)
        if declared<0:
            return await JSONResponse({"detail":"Tamaño de petición inválido"},status_code=400)(scope,receive,send)
        if declared>self.max_bytes:
            return await JSONResponse({"detail":"Petición demasiado grande"},status_code=413)(scope,receive,send)
        messages=[];total=0
        while True:
            message=await receive()
            if message["type"]=="http.disconnect":return
            if message["type"]!="http.request":continue
            total+=len(message.get("body",b""))
            if total>self.max_bytes:
                return await JSONResponse({"detail":"Petición demasiado grande"},status_code=413)(scope,receive,send)
            messages.append(message)
            if not message.get("more_body",False):break
        # Replay the bounded bytes to the framework; the original stream is never
        # consumed a second time or reconstructed from a Content-Length claim.
        iterator=iter(messages)
        async def replay():
            try:return next(iterator)
            except StopIteration:return await receive()
        await self.app(scope,replay,send)
