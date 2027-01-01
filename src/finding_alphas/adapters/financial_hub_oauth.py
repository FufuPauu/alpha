"""Browser OAuth 2.0 PKCE flow for the Financial Hub MCP resource."""

from __future__ import annotations

from base64 import urlsafe_b64encode
from hashlib import sha256
import ctypes
import os
import json
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import requests

from .financial_hub_mcp import DEFAULT_ENDPOINT, FinancialHubMCPError


RESOURCE_METADATA = "https://mcp.financial-hub.es/.well-known/oauth-protected-resource/mcp"
AUTHORIZATION_SERVER = "https://clerk.financial-hub.es"
SCOPE = "openid profile email offline_access"
MAX_METADATA_BYTES = 500_000


def _b64(value: bytes) -> str:
    return urlsafe_b64encode(value).decode("ascii").rstrip("=")


class FinancialHubOAuth:
    """Public OAuth client with a DPAPI-protected, refreshable local session."""

    def __init__(self, *, redirect_uri: str, storage: Path, endpoint: str = DEFAULT_ENDPOINT,
                 session=None):
        self.endpoint = endpoint
        self.redirect_uri = redirect_uri
        self.storage = Path(storage)
        self.registration_file = self.storage / "financial-hub" / "oauth-client.json"
        self.session_file = self.storage / "financial-hub" / "oauth-session.dpapi"
        self.session = session or requests.Session()
        self._lock = threading.RLock()
        self._pending = {}
        self._client = None
        self._access_token = None
        self._refresh_token = None
        self._expires_at = 0.0
        self._resource = endpoint
        self._restore_session()

    @staticmethod
    def _dpapi(payload: bytes, *, protect: bool) -> bytes:
        if os.name != "nt":
            raise FinancialHubMCPError("El almacenamiento seguro de OAuth requiere Windows DPAPI.")
        class Blob(ctypes.Structure):
            _fields_ = [("cbData", ctypes.c_ulong), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]
        source = (ctypes.c_ubyte * len(payload)).from_buffer_copy(payload)
        input_blob = Blob(len(payload), ctypes.cast(source, ctypes.POINTER(ctypes.c_ubyte)))
        output_blob = Blob()
        crypt = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        if protect:
            ok = crypt.CryptProtectData(ctypes.byref(input_blob), "Finding Alphas Financial Hub OAuth",
                                        None, None, None, 1, ctypes.byref(output_blob))
        else:
            description = ctypes.c_wchar_p()
            ok = crypt.CryptUnprotectData(ctypes.byref(input_blob), ctypes.byref(description),
                                          None, None, None, 1, ctypes.byref(output_blob))
        if not ok:
            raise OSError(ctypes.get_last_error(), "Windows could not protect OAuth session data")
        try:
            return ctypes.string_at(output_blob.pbData, output_blob.cbData)
        finally:
            kernel.LocalFree(output_blob.pbData)

    def _restore_session(self):
        if os.name != "nt" or not self.session_file.is_file():
            return
        try:
            data = json.loads(self._dpapi(self.session_file.read_bytes(), protect=False))
            self._access_token = data.get("access_token")
            self._refresh_token = data.get("refresh_token")
            self._expires_at = float(data.get("expires_at", 0))
        except (OSError, ValueError, TypeError, FinancialHubMCPError):
            self._access_token = self._refresh_token = None
            self._expires_at = 0

    def _persist_session(self):
        if os.name != "nt" or not self._refresh_token:
            return
        payload = json.dumps({"access_token": self._access_token, "refresh_token": self._refresh_token,
                              "expires_at": self._expires_at}, separators=(",", ":")).encode("utf-8")
        self.session_file.parent.mkdir(parents=True, exist_ok=True)
        self.session_file.write_bytes(self._dpapi(payload, protect=True))

    def _json_get(self, url):
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc not in {
                "mcp.financial-hub.es", "clerk.financial-hub.es"}:
            raise FinancialHubMCPError("Financial Hub publicó una URL OAuth no permitida.")
        try:
            response = self.session.get(url, timeout=(5, 15), allow_redirects=False)
        except requests.RequestException as exc:
            raise FinancialHubMCPError("No se pudo leer el descubrimiento OAuth de Financial Hub.") from exc
        if response.status_code != 200 or len(response.content) > MAX_METADATA_BYTES:
            raise FinancialHubMCPError("No se pudo leer el descubrimiento OAuth de Financial Hub.")
        try:
            return response.json()
        except ValueError as exc:
            raise FinancialHubMCPError("Financial Hub devolvió metadatos OAuth no válidos.") from exc

    def _metadata(self):
        protected = self._json_get(RESOURCE_METADATA)
        if self.endpoint not in {protected.get("resource"), *protected.get("resources", [])}:
            raise FinancialHubMCPError("Los metadatos OAuth no identifican el MCP solicitado.")
        servers = protected.get("authorization_servers") or []
        if AUTHORIZATION_SERVER not in servers:
            raise FinancialHubMCPError("El servidor OAuth anunciado por Financial Hub no coincide.")
        metadata = self._json_get(AUTHORIZATION_SERVER + "/.well-known/oauth-authorization-server")
        for field in ("authorization_endpoint", "token_endpoint", "registration_endpoint"):
            parsed = urlsplit(metadata.get(field, ""))
            if parsed.scheme != "https" or parsed.netloc != "clerk.financial-hub.es":
                raise FinancialHubMCPError("El descubrimiento OAuth no contiene endpoints oficiales válidos.")
        if "S256" not in metadata.get("code_challenge_methods_supported", []):
            raise FinancialHubMCPError("El servidor OAuth no anuncia PKCE S256.")
        self._resource = protected["resource"]
        return metadata

    def _registered_client(self, metadata):
        if self._client:
            return self._client
        path = self.registration_file
        if path.is_file():
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
                if saved.get("redirect_uri") == self.redirect_uri and saved.get("client_id"):
                    self._client = saved
                    return saved
            except (OSError, ValueError, TypeError):
                pass
        body = {
            "client_name": "Finding Alphas local",
            "redirect_uris": [self.redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "scope": SCOPE,
        }
        try:
            response = self.session.post(metadata["registration_endpoint"], json=body,
                                         headers={"Accept": "application/json"}, timeout=(5, 20),
                                         allow_redirects=False)
        except requests.RequestException as exc:
            raise FinancialHubMCPError("No se pudo registrar Finding Alphas como cliente OAuth.") from exc
        if response.status_code not in {200, 201} or len(response.content) > MAX_METADATA_BYTES:
            raise FinancialHubMCPError(f"Financial Hub rechazó el registro OAuth (HTTP {response.status_code}).")
        try:
            registered = response.json()
        except ValueError as exc:
            raise FinancialHubMCPError("Financial Hub devolvió un registro OAuth no válido.") from exc
        if not registered.get("client_id"):
            raise FinancialHubMCPError("Financial Hub no devolvió el identificador OAuth del cliente.")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"client_id": registered["client_id"],
                                    "redirect_uri": self.redirect_uri}, separators=(",", ":")),
                        encoding="utf-8")
        self._client = registered
        return registered

    def authorization_url(self):
        with self._lock:
            metadata = self._metadata()
            client = self._registered_client(metadata)
            state = secrets.token_urlsafe(32)
            verifier = _b64(secrets.token_bytes(48))
            challenge = _b64(sha256(verifier.encode("ascii")).digest())
            self._pending[state] = (verifier, time.time() + 600)
            for key, (_, expiry) in list(self._pending.items()):
                if expiry < time.time():
                    self._pending.pop(key, None)
            query = urlencode({
                "client_id": client["client_id"],
                "redirect_uri": self.redirect_uri,
                "response_type": "code",
                "response_mode": "query",
                "scope": SCOPE,
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": self._resource,
            })
            return metadata["authorization_endpoint"] + "?" + query

    def complete(self, *, code: str, state: str, issuer: str | None = None):
        with self._lock:
            if issuer is not None and issuer != AUTHORIZATION_SERVER:
                raise FinancialHubMCPError("La respuesta de autorización no procede del servidor OAuth esperado.")
            pending = self._pending.pop(state, None)
            if not pending or pending[1] < time.time():
                raise FinancialHubMCPError("La sesión OAuth caducó o no coincide; vuelve a iniciar la conexión.")
            metadata = self._metadata()
            client = self._registered_client(metadata)
            response = self.session.post(metadata["token_endpoint"], data={
                "grant_type": "authorization_code", "code": code,
                "redirect_uri": self.redirect_uri, "client_id": client["client_id"],
                "code_verifier": pending[0], "resource": self._resource,
            }, headers={"Accept": "application/json"}, timeout=(5, 20), allow_redirects=False)
            self._accept_token_response(response)

    def _accept_token_response(self, response):
        if response.status_code != 200 or len(response.content) > MAX_METADATA_BYTES:
            raise FinancialHubMCPError(f"Financial Hub rechazó la sesión OAuth (HTTP {response.status_code}).")
        try:
            data = response.json()
        except ValueError as exc:
            raise FinancialHubMCPError("Financial Hub devolvió una respuesta OAuth no válida.") from exc
        if not isinstance(data.get("access_token"), str):
            raise FinancialHubMCPError("La respuesta OAuth no contiene un token de acceso.")
        self._access_token = data["access_token"]
        self._refresh_token = data.get("refresh_token") or self._refresh_token
        self._expires_at = time.time() + max(30, int(data.get("expires_in", 300)) - 45)
        self._persist_session()

    def access_token(self):
        with self._lock:
            if self._access_token and time.time() < self._expires_at:
                return self._access_token
            if not self._refresh_token:
                raise FinancialHubMCPError("Conecta FinancialHub desde el navegador para autorizar el MCP.")
            metadata = self._metadata()
            client = self._registered_client(metadata)
            response = self.session.post(metadata["token_endpoint"], data={
                "grant_type": "refresh_token", "refresh_token": self._refresh_token,
                "client_id": client["client_id"], "resource": self._resource,
            }, headers={"Accept": "application/json"}, timeout=(5, 20), allow_redirects=False)
            self._accept_token_response(response)
            return self._access_token

    @property
    def connected(self):
        return bool(self._access_token or self._refresh_token)

    @property
    def refresh_persisted(self):
        """Whether this Windows user has an encrypted refresh session on disk."""
        return os.name == "nt" and self.session_file.is_file() and bool(self._refresh_token)

