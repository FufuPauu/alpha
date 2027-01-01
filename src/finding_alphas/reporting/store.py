from hashlib import sha256
from io import BytesIO
import os
from uuid import UUID, uuid4


class Reports:
    def __init__(self,root,*,offline_replay=False):
        self.offline_replay=offline_replay
        # Keep prior reports intact; this edition has a variable page count.
        self.root = root/"dossiers"/("offline-replay" if offline_replay else "financial-hub-v7")

    def path(self,identifier):
        return self.root/(str(UUID(str(identifier)))+".pdf")

    def readable(self, identifier):
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
        try:
            with self.path(identifier).open("rb") as stream:
                if stream.read(5) != b"%PDF-":
                    return False
                stream.seek(0)
                return bool(len(PdfReader(stream).pages))
        except (OSError, PdfReadError, ValueError, KeyError, IndexError):
            return False

    def create(self,snapshot,filters):
        from .dossier import dossier
        from pypdf import PdfReader

        from ..research.math_approval import review_snapshot
        if not self.offline_replay or "data_source_policy" in snapshot or "hub_parameters" in snapshot:
            if not snapshot.get("hub_parameters") or not review_snapshot(snapshot)["delivery_allowed"]:
                raise ValueError("Sin aprobación matemática")
        target = self.path(snapshot["id"])
        if not self.readable(snapshot["id"]):
            content = dossier(snapshot,filters)
            if not len(PdfReader(BytesIO(content)).pages):
                raise ValueError("El informe generado está vacío.")
            self.root.mkdir(parents=True,exist_ok=True)
            temporary = self.root/(uuid4().hex+".tmp")
            try:
                temporary.write_bytes(content)
                os.replace(temporary,target)
            finally:
                temporary.unlink(missing_ok=True)
        content = target.read_bytes()
        return dict(pages=len(PdfReader(BytesIO(content)).pages),sha256=sha256(content).hexdigest(),format="PDF")


def partial_pdf(report):
    """Rebuild the price-only committee from archived observations before export."""
    from datetime import datetime
    from .dossier import Book
    from .committee_report import pct, num
    from ..research.hub_inputs import decode
    from ..research.hub_committee import price_models

    stamp = datetime.fromisoformat(report["as_of"])
    profile, _, quote, _, series, view = decode(report["captures"], report["symbol"], stamp,
        modern=True, allow_partial=True, sector_models=True, forward_inputs=True)
    models, vote = price_models(view)
    estimates = {name: model["result"]["estimate"] for name,model in models.items()}
    if report["synthesis"] != vote or report["models"] != estimates:
        raise ValueError("No se pudo reproducir el comité de precios.")
    book = Book(report)
    book.page("Solo precios", "Estudio parcial de Financial Hub MCP · Sin valoración fundamental",
              title=profile["longName"])
    book.headline(f"Último cierre verificado · {num(series[-1]['close'])} {quote.currency}")
    book.text(f"{view['dates'][-1]} · {len(series)} sesiones cerradas. Precios ajustados por desdoblamientos, sin dividendos.")
    book.plot([(r["at"].date().isoformat(),r["close"]) for r in series[-125:]], "Cierres en "+quote.currency)
    book.headline("Escenario de precio a 63 sesiones")
    book.table(["Retorno bruto","Coste supuesto","Retorno neto","Bajo estrés"],
               [[pct(vote[k]) for k in ("gross","cost","net_ev","conservative_ev")]])
    book.table(["Modelo","Estimación"], [[label,pct(estimates[key])] for key,label in (
        ("quantitative","Cuantitativo"),("heuristic","Heurístico"),("stochastic","Estocástico"),
        ("probabilistic","Probabilístico"),("neural","Red neuronal sin voto"))])
    book.headline("Por qué falta la valoración")
    book.text(profile.get("accounting_error") or report["reason"])
    book.text("La mediana de cuatro modelos resume retornos históricos. No permite estimar un valor intrínseco ni autoriza compras.", small=True)
    return book.finish()
