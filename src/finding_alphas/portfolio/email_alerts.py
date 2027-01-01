"""Persistent email outbox. Unknown delivery is never blindly resent."""
from datetime import timedelta
from email.message import EmailMessage
from email.utils import format_datetime,parseaddr
import json
import os
from pathlib import Path
import smtplib
import ssl
from uuid import uuid4
from hashlib import sha256
import ctypes
from ctypes import wintypes
from finding_alphas.config import ROOT
from finding_alphas.db import now
from finding_alphas.db import Jsonb

CONFIG=ROOT/".runtime"/"email-notifications.dpapi"


def _crypt(value, *, decrypt=False):
    if os.name!="nt":raise ValueError("Use SMTP environment variables outside Windows")
    class Blob(ctypes.Structure):_fields_=[("size",wintypes.DWORD),("data",ctypes.POINTER(ctypes.c_ubyte))]
    buffer=ctypes.create_string_buffer(value);source=Blob(len(value),ctypes.cast(buffer,ctypes.POINTER(ctypes.c_ubyte)));target=Blob()
    function=ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    if not function(ctypes.byref(source),None,None,None,None,0x1,ctypes.byref(target)):
        raise ValueError("Windows credential protection failed")
    try:return ctypes.string_at(target.data,target.size)
    finally:ctypes.windll.kernel32.LocalFree(target.data)


def load_settings():
    settings={}
    if CONFIG.is_file():
        try:settings=json.loads(_crypt(CONFIG.read_bytes(),decrypt=True))
        except Exception:return dict(enabled=False,status="CREDENTIAL_STORE_UNAVAILABLE")
    mappings={"host":"ALPHAS_SMTP_HOST","username":"ALPHAS_SMTP_USERNAME","password":"ALPHAS_SMTP_PASSWORD",
        "recipient":"ALPHAS_ALERT_EMAIL","sender":"ALPHAS_SMTP_FROM"}
    for name,key in mappings.items():
        if os.getenv(key):settings[name]=os.environ[key]
    if os.getenv("ALPHAS_SMTP_PORT"):settings["port"]=int(os.environ["ALPHAS_SMTP_PORT"])
    if os.getenv("ALPHAS_EMAIL_ALERTS"):settings["enabled"]=os.environ["ALPHAS_EMAIL_ALERTS"]=="1"
    return settings


def validate_settings(settings):
    out=dict(settings)
    for field in ("recipient","sender"):
        value=out.get(field,"")
        if any(c in value for c in "\r\n") or parseaddr(value)[1]!=value or "@" not in value:
            raise ValueError("Dirección de correo inválida")
    if out.get("port") not in {465,587}:raise ValueError("SMTP requiere TLS en 465 o 587")
    host=out.get("host","")
    if not host or any(c in host for c in "/:@\r\n "):raise ValueError("Servidor SMTP inválido")
    if out.get("enabled") and (not out.get("username") or not out.get("password")):
        raise ValueError("Falta autorizar la cuenta de envío")
    return out


def save_settings(settings):
    previous=load_settings()
    if not settings.get("password"):settings=dict(settings,password=previous.get("password",""))
    settings=validate_settings(settings)
    CONFIG.parent.mkdir(parents=True,exist_ok=True)
    temporary=CONFIG.with_suffix(".tmp")
    temporary.write_bytes(_crypt(json.dumps(settings).encode("utf8")))
    temporary.replace(CONFIG)
    return public_settings(settings)


def public_settings(settings=None):
    s=load_settings() if settings is None else settings
    return {k:s.get(k) for k in ("enabled","host","port","username","recipient","sender")}|dict(
        password_configured=bool(s.get("password")),ready=bool(s.get("enabled") and s.get("password")),
        credential_storage="WINDOWS_DPAPI_CURRENT_USER" if os.name=="nt" else "ENVIRONMENT")


def message_for(document,settings):
    from .decision_labels import transaction_action
    msg=EmailMessage();action=(document.get("action_type") or transaction_action(document,document["side"]))["label"]
    msg["Subject"]=f"[Finding Alphas · simulación] {action} de {document['symbol']}"
    msg["From"]=settings["sender"];msg["To"]=settings["recipient"]
    msg["Message-ID"]="<"+sha256(document["event_id"].encode()).hexdigest()+"@finding-alphas.local>"
    msg["Date"]=format_datetime(now())
    reason="\n".join("- "+str(r) for r in document["reasons"])
    learning=document.get("learning_at_decision") or {}
    case=document.get("investment_case") or {};value=(case.get("valuation") or {}).get("upside")
    value_text=f"Brecha de valoración condicionada: {value:.1%}; no es una rentabilidad bursátil prevista.\n" if value is not None else ""
    msg.set_content(f"{action} SIMULADA de {document['symbol']}\n"
        f"Fecha: {document['at']}\nAcciones: {document.get('quantity')}\n"
        f"Importe: {document['amount_cents']/100:.2f} EUR\nPrecio ejecutado: {document.get('fill_eur')} EUR\n"
        f"Comisiones: {document.get('fees_cents')} céntimos\n\nJustificación registrada:\n{reason}\n\n"
        +value_text+
        f"Aprendizaje aplicado: {learning.get('status','NO_REGISTRADO')}. Ajuste: {learning.get('adjustment',0)}.\n"
        +( "Se retira capital y se conserva una posición residual expuesta a pérdidas; no es una ganancia garantizada.\n" if document.get("action_type",{}).get("code")=="FREE_CALL" else "")+
        "El resultado a 21, 63 y 252 sesiones se registrará cuando madure; no se atribuye éxito antes de observarlo.\n"
        f"Expediente: {document['event_id']}\nAnálisis: {document.get('analysis_id')}\n"
        "Consulta la pestaña Actividad del gestor para escenarios, umbrales, costes y evidencia.\n")
    from finding_alphas.reporting.decision_report import decision_report
    msg.add_attachment(decision_report(document),maintype="application",subtype="pdf",filename="memoria-operacion.pdf")
    return msg


def send_email(document,settings):
    context=ssl.create_default_context();message=message_for(document,settings)
    cls=smtplib.SMTP_SSL if settings["port"]==465 else smtplib.SMTP
    kwargs=dict(timeout=12)
    if settings["port"]==465:kwargs["context"]=context
    with cls(settings["host"],settings["port"],**kwargs) as smtp:
        if settings["port"]==587:smtp.ehlo();smtp.starttls(context=context);smtp.ehlo()
        smtp.login(settings["username"],settings["password"])
        smtp.send_message(message)
    return dict(message_id=message["Message-ID"],smtp_accepted=True,
        interpretation="Aceptado por SMTP; no certifica lectura ni llegada a bandeja de entrada")


def check_connection(settings=None):
    settings=load_settings() if settings is None else settings
    validate_settings(settings)
    if not settings.get("password"):return dict(status="EMAIL_CONFIGURATION_REQUIRED",mail_sent=False)
    try:
        context=ssl.create_default_context()
        cls=smtplib.SMTP_SSL if settings["port"]==465 else smtplib.SMTP
        kwargs=dict(timeout=12)
        if settings["port"]==465:kwargs["context"]=context
        with cls(settings["host"],settings["port"],**kwargs) as smtp:
            if settings["port"]==587:smtp.ehlo();smtp.starttls(context=context);smtp.ehlo()
            smtp.login(settings["username"],settings["password"])
        return dict(status="SMTP_AUTHENTICATED",mail_sent=False)
    except Exception:return dict(status="SMTP_CONNECTION_OR_AUTHORIZATION_FAILED",mail_sent=False)


def activate_settings(settings):
    """Verify the proposed credential before making it available to the sender."""
    proposed=dict(settings)
    if not proposed.get("password"):proposed["password"]=load_settings().get("password","")
    # Google displays app passwords in groups; spaces are not part of the key.
    if proposed.get("host")=="smtp.gmail.com":proposed["password"]=proposed.get("password","").replace(" ","")
    proposed=validate_settings(dict(proposed,enabled=True))
    checked=check_connection(proposed)
    if checked["status"]!="SMTP_AUTHENTICATED":
        return dict(status=checked["status"],activated=False,mail_sent=False)
    saved=save_settings(proposed)
    return dict(status="EMAIL_ACTIVATED",activated=True,mail_sent=False,settings=saved)


def dispatch_email(db, *, sender=send_email,settings=None):
    settings=load_settings() if settings is None else settings
    if not settings.get("enabled") or not settings.get("password"):
        return dict(status="EMAIL_CONFIGURATION_REQUIRED",sent=0)
    validate_settings(settings);token=uuid4();stamp=now()
    with db.transaction() as conn:
        conn.execute("UPDATE trade_notification SET state='UNKNOWN',error_code='DELIVERY_INTERRUPTED' WHERE state='SENDING' AND lease_until<now()")
        row=conn.execute("""WITH item AS (SELECT id FROM trade_notification WHERE channel='EMAIL'
            AND state IN ('READY','WAITING_CONFIG') AND due_at<=now() ORDER BY created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED)
            UPDATE trade_notification n SET state='SENDING',attempts=attempts+1,lease_token=%s,lease_until=%s,destination=%s
            FROM item WHERE n.id=item.id RETURNING n.*""",(token,stamp+timedelta(minutes=2),settings["recipient"])).fetchone()
        if not row:return dict(status="NO_PENDING_EMAIL",sent=0)
        document=conn.execute("SELECT document FROM trade_journal WHERE event_id=%s",(row["event_id"],)).fetchone()["document"]
    state,error,receipt="SENT",None,None
    try:receipt=sender(document,settings)
    except smtplib.SMTPAuthenticationError:state,error="FAILED","SMTP_AUTHORIZATION_FAILED"
    except smtplib.SMTPRecipientsRefused:state,error="FAILED","RECIPIENT_REJECTED"
    except (smtplib.SMTPException,OSError):state,error="UNKNOWN","DELIVERY_UNCONFIRMED_NO_AUTOMATIC_RETRY"
    except Exception:state,error="UNKNOWN","DELIVERY_UNCONFIRMED_NO_AUTOMATIC_RETRY"
    db.execute("""UPDATE trade_notification SET state=%s,error_code=%s,sent_at=%s,lease_until=NULL,receipt=%s
        WHERE id=%s AND lease_token=%s""",(state,error,now() if state=="SENT" else None,Jsonb(receipt),row["id"],token))
    return dict(status=state,sent=int(state=="SENT"))
