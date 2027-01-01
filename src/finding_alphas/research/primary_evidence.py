"""Bounded primary-document retrieval and extractive observations, not invented news."""
from datetime import datetime
from html.parser import HTMLParser
import ipaddress
import re
import socket
from hashlib import sha256
from urllib.parse import urlsplit,urljoin,urldefrag
from finding_alphas.db import Jsonb,now
from .alphas import digest

TOPICS={"REFINANCING":"refinanc|maturit|vencimiento|liquidity|liquidez|covenant",
    "COMPETITION":"competit|competition|pricing pressure|market share|competencia",
    "DILUTION_GOVERNANCE":"dilut|stock.based compensation|remuneraci|related.party|share.based",
    "SUPPLY_GEOGRAPHY":"tariff|supply chain|geopolit|currency risk|foreign exchange|arancel",
    "CASH_QUALITY":"receivabl|inventor|impairment|working capital|cash flow|circulante"}
FINANCIAL_SECTIONS=(r"financial statements|estados financieros",r"balance sheets?|balance consolidado",
    r"cash flows?|flujos de efectivo",r"notes to|notas a los estados",r"risk factors|factores de riesgo")


class DocumentText(HTMLParser):
    def __init__(self):super().__init__();self.parts=[];self.links=[];self.skip=0
    def handle_starttag(self,tag,attrs):
        if tag in {"script","style","noscript","nav","header","footer","aside"}:self.skip+=1
        if tag=="a":
            href=dict(attrs).get("href")
            if href:self.links.append(href)
    def handle_endtag(self,tag):
        if tag in {"script","style","noscript","nav","header","footer","aside"}:self.skip=max(0,self.skip-1)
    def handle_data(self,text):
        if not self.skip:self.parts.append(text)


def public_issuer_host(url,website):
    endpoint=urlsplit(url);base=urlsplit(website)
    host=(endpoint.hostname or "").lower();root=(base.hostname or "").lower().removeprefix("www.")
    if endpoint.scheme!="https" or endpoint.username or endpoint.password or endpoint.port not in {None,443}:
        raise ValueError("HTTPS issuer URL required")
    if not root or not (host==root or host.endswith("."+root)):raise ValueError("Unverified issuer origin")
    if host=="localhost" or host.endswith((".local",".internal")):raise ValueError("Private origin")
    answers=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
    if not answers or any(not ipaddress.ip_address(a[4][0]).is_global for a in answers):raise ValueError("Private origin")
    return endpoint.netloc


def extract_document(body,url, *, published_on,retrieved_at):
    if body.lstrip().startswith(b"%PDF"):
        from io import BytesIO
        from pypdf import PdfReader
        reader=PdfReader(BytesIO(body));count=len(reader.pages)
        # Read the opening and sample through the notes within a fixed budget.
        indices=list(range(min(10,count)))
        if count>10:indices+=sorted({10+(count-11)*i//19 for i in range(20)})
        text=" ".join(reader.pages[i].extract_text() or "" for i in indices);links=[]
        scope="SELECTED_30_PAGES_MAX"
    else:
        parser=DocumentText();parser.feed(body.decode("utf-8",errors="replace"));text=" ".join(parser.parts);links=parser.links
        scope="BOUNDED_HTML_BODY";indices=None
    text=re.sub(r"\s+"," ",text).strip()[:350000]
    topics=[topic for topic,pattern in TOPICS.items() if re.search(pattern,text,re.I)]
    # At most 22 source words are reproduced per document, regardless of topics.
    match=re.search("|".join(TOPICS.values()),text,re.I)
    excerpt=" ".join(text[max(0,match.start()-50):].split()[:22]) if match else " ".join(text.split()[:22])
    return dict(id=digest([url,sha256(body).hexdigest()]),url=url,published_on=published_on,
        retrieved_at=retrieved_at.isoformat(),body_sha256=sha256(body).hexdigest(),
        extraction_scope=scope,text_characters=len(text),topic_mentions=topics,excerpt=excerpt,
        pages_read=[i+1 for i in indices] if indices is not None else None,
        financial_sections_detected=sum(bool(re.search(pattern,text,re.I)) for pattern in FINANCIAL_SECTIONS),
        interpretation="Mención documental, no verificación de que un riesgo se materialice ni de que el relato del emisor sea cierto"),links


def collect_primary_evidence(db,http,snapshot, *, budget=4):
    if not 1<=budget<=4:raise ValueError("Evidence budget outside domain")
    documents=[];failures=[];candidates=[]
    cik=snapshot.get("cik");website=(snapshot.get("company") or {}).get("website")
    for f in snapshot.get("filings",[]):
        url=f.get("url","");e=urlsplit(url)
        if (cik and e.scheme=="https" and e.netloc=="www.sec.gov" and
            re.match(r"^/Archives/edgar/data/0*"+str(int(cik))+r"/",e.path)):
            candidates.append((url,"sec_directory",f.get("date"),None))
    if website:
        candidates=candidates[:1]
        try:candidates.append((website,"issuer_docs",None,public_issuer_host(website,website)))
        except (ValueError,OSError):failures.append(dict(source=website,status="ISSUER_ORIGIN_UNVERIFIED"))
    seen=set();attempts=0
    while candidates and attempts<budget:
        url,provider,published,origin=candidates.pop(0)
        if url in seen:continue
        seen.add(url);attempts+=1
        try:
            extra=dict(approved_origin=origin) if origin else {}
            packet=http.get(provider,url,ttl=86400,max_bytes=6_000_000 if provider=="sec_directory" or urlsplit(url).path.lower().endswith(".pdf") else 2_000_000,**extra)
            doc,links=extract_document(packet.body,url,published_on=published,retrieved_at=packet.retrieved_at)
            doc["source_kind"]="REGULATORY_FILING" if provider=="sec_directory" else "ISSUER_REPORT" if re.search(r"annual|report|resultados|informe",url,re.I) else "ISSUER_SITE"
            doc["financial_disclosure"]=(doc["source_kind"] in {"REGULATORY_FILING","ISSUER_REPORT"}
                and doc["financial_sections_detected"]>=2 and doc["text_characters"]>=1000)
            if doc["text_characters"]<300:raise ValueError("Insufficient readable document")
            documents.append(doc)
            if provider=="issuer_docs":
                ranked=sorted(links,key=lambda link:0 if re.search(r"annual.report|financial.report|informe.anual",link,re.I) else 1)
                for link in ranked[:80]:
                    target=urldefrag(urljoin(url,link))[0]
                    if target in seen:continue
                    if re.search(r"investor|annual.report|financial.report|resultados|informe.anual",target,re.I):
                        try:candidates.insert(0,(target,"issuer_docs",None,public_issuer_host(target,website)))
                        except (ValueError,OSError):continue
                        break
        except Exception as exc:failures.append(dict(source=url,status="SOURCE_UNAVAILABLE",reason=type(exc).__name__))
    report=dict(version="primary-evidence-1",symbol=snapshot["symbol"],cik=cik,isin=snapshot.get("isin"),
        source_analysis_id=snapshot["id"],observed_at=now().isoformat(),documents=documents,failures=failures,attempts=attempts,
        status="EXTRACTED_PRIMARY_OBSERVATIONS" if documents else "PRIMARY_DOCUMENTS_UNAVAILABLE",
        limitations=["Lectura extractiva y acotada; no certifica auditoría forense ni lectura completa del documento.",
            "No se incorporan cifras del texto al modelo contable sin reconciliarlas."])
    identity=digest(report)
    with db.transaction() as conn:
        conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",("company_evidence:archive:"+identity,Jsonb(report)))
        conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=now()",
            ("company_evidence:"+snapshot["symbol"],Jsonb(report)))
    return report
