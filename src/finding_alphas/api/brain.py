from datetime import date

from fastapi import HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool

from ..research import hub_brain, hub_memory


def register(app, services, authorize, price_audit):
    db = services.db

    @app.get("/api/brain")
    def brain(request: Request):
        authorize(request)
        return hub_brain.diagnostics(db)

    @app.get("/api/brain/transfer")
    def transfer(request: Request):
        authorize(request)
        from ..research.hub_transfer import report
        return report(db) or {"outputs": []}

    @app.get("/api/brain/failures")
    def failures(request: Request, q: str = Query("",max_length=80),
                 offset: int = Query(0,ge=0), limit: int = Query(30,ge=1,le=100)):
        authorize(request)
        from ..research.hub_failures import failures
        return failures(db,q.strip(),offset,limit)

    @app.get("/api/brain/history")
    def history(request: Request):
        authorize(request)
        return hub_brain.history(price_audit())

    @app.get("/api/brain/documents")
    def memory(request: Request, q: str = Query("", max_length=120)):
        authorize(request)
        return db.all(
            """SELECT digest,filename,symbol,isin,published,received,topics,
            jsonb_array_length(facts) observations FROM hub_document
            WHERE strpos(lower(filename||' '||symbol||' '||isin||' '||body),lower(%s))>0
            ORDER BY received DESC LIMIT 100""",
            (q,),
        )

    @app.post("/api/brain/documents")
    async def upload(
        request: Request,
        published: date,
        filename: str = Query(min_length=1, max_length=180),
        symbol: str = Query("", max_length=80),
    ):
        authorize(request)
        if request.headers.get("content-type") != "application/octet-stream":
            raise HTTPException(415, "Se requiere un archivo binario")
        buf = bytearray()
        async for part in request.stream():
            if len(buf) + len(part) > hub_memory.MAX_BYTES:
                raise HTTPException(413, "Máximo 8 MiB")
            buf.extend(part)
        try:
            return await run_in_threadpool(
                hub_memory.ingest, services, bytes(buf), filename, symbol, published
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/brain/documents/{digest}")
    def document(request: Request, digest: str):
        authorize(request)
        try:
            doc = hub_memory.inspect(db, digest)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if not doc:
            raise HTTPException(404, "Documento no encontrado")
        return doc

    @app.delete("/api/brain/documents/{digest}")
    def forget(request: Request, digest: str):
        authorize(request)
        with db.transaction() as conn:
            removed = conn.execute(
                "DELETE FROM hub_document WHERE digest=%s RETURNING digest", (digest,)
            ).fetchone()
        if not removed:
            raise HTTPException(404, "Documento no encontrado")
        return dict(removed=True)
