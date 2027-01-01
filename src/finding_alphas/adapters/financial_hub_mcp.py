"""Authenticated MCP client for Financial Hub's Streamable HTTP endpoint."""

from __future__ import annotations

import json
import threading
from urllib.parse import urlsplit

import requests


DEFAULT_ENDPOINT = "https://mcp.financial-hub.es/mcp"
PROTOCOL_VERSION = "2025-03-26"
MAX_RESPONSE_BYTES = 8_000_000


class FinancialHubMCPError(RuntimeError):
    """A safe, user-displayable Financial Hub MCP connection error."""


class ExpiredSession(FinancialHubMCPError):
    """The provider discarded the streamable HTTP session."""


class FinancialHubMCP:
    """Small MCP transport client; tool results are returned without cleaning."""

    def __init__(self, endpoint=DEFAULT_ENDPOINT, token=None, *, token_provider=None,
                 timeout=(5, 25), session=None):
        parsed = urlsplit(endpoint)
        if (parsed.scheme != "https" or parsed.netloc != "mcp.financial-hub.es"
                or parsed.path != "/mcp" or parsed.username or parsed.password
                or parsed.query or parsed.fragment):
            raise ValueError("El MCP debe usar https://mcp.financial-hub.es/mcp.")
        self.endpoint = endpoint
        self.token = token
        self.token_provider = token_provider
        self.timeout = timeout
        self.session = session or requests.Session()
        self._session_id = None
        self._request_id = 0
        self._lock = threading.RLock()
        self._initialized = False
        self._protocol_version = None
        self.server_info = None

    def _post(self, payload, *, notification=False):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        token = self.token_provider() if self.token_provider else self.token
        if token:
            headers["Authorization"] = "Bearer " + token
        if self._protocol_version:
            headers["MCP-Protocol-Version"] = self._protocol_version
        if self._session_id:
            headers["MCP-Session-Id"] = self._session_id
        try:
            response = self.session.post(self.endpoint, json=payload, headers=headers,
                                         timeout=self.timeout, allow_redirects=False)
        except requests.RequestException as exc:
            raise FinancialHubMCPError("No se pudo conectar con Financial Hub MCP.") from exc
        if response.status_code == 404 and self._session_id:
            raise ExpiredSession("Sesión MCP caducada.")
        if response.status_code == 401:
            raise FinancialHubMCPError("Financial Hub MCP requiere credenciales válidas (HTTP 401).")
        if response.status_code in {301, 302, 307, 308}:
            raise FinancialHubMCPError("Financial Hub MCP respondió con una redirección no permitida.")
        if response.status_code >= 400:
            raise FinancialHubMCPError(f"Financial Hub MCP respondió HTTP {response.status_code}.")
        session_id = response.headers.get("MCP-Session-Id")
        if session_id:
            self._session_id = session_id
        if notification and response.status_code in {202, 204}:
            return None
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise FinancialHubMCPError("La respuesta de Financial Hub MCP supera 8 MB.")
        if not response.content:
            return None
        content_type = response.headers.get("Content-Type", "")
        try:
            if "text/event-stream" in content_type:
                events = [line[6:].strip() for line in response.text.splitlines()
                          if line.startswith("data:") and line[5:].strip() != "[DONE]"]
                if not events:
                    return None
                return json.loads(events[-1])
            return response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise FinancialHubMCPError("Financial Hub MCP devolvió una respuesta MCP no válida.") from exc

    def _rpc(self, method, params=None):
        self._request_id += 1
        response = self._post({"jsonrpc": "2.0", "id": self._request_id,
                               "method": method, "params": params or {}})
        if not isinstance(response, dict) or response.get("id") != self._request_id:
            raise FinancialHubMCPError("La respuesta MCP no coincide con la petición.")
        if response.get("error"):
            error = response["error"]
            message = error.get("message", "error MCP") if isinstance(error, dict) else "error MCP"
            raise FinancialHubMCPError("Financial Hub MCP: " + str(message)[:300])
        return response.get("result") or {}

    def connect(self):
        with self._lock:
            if self._initialized:
                return self.server_info or {}
            result = self._rpc("initialize", {"protocolVersion": PROTOCOL_VERSION,
                "capabilities": {}, "clientInfo": {"name": "finding-alphas", "version": "2.0.0"}})
            self.server_info = result.get("serverInfo", {})
            negotiated = result.get("protocolVersion")
            self._protocol_version = negotiated
            if negotiated != PROTOCOL_VERSION:
                raise FinancialHubMCPError("Financial Hub MCP negoció una versión de protocolo no compatible.")
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
                       notification=True)
            self._initialized = True
            return self.server_info

    def _read(self, method, params=None):
        self.connect()
        try:
            return self._rpc(method, params)
        except ExpiredSession:
            self._initialized = False
            self._session_id = self._protocol_version = None
            self.connect()
            return self._rpc(method, params)

    def list_tools(self):
        with self._lock:
            result = self._read("tools/list")
            tools = result.get("tools")
            if not isinstance(tools, list):
                raise FinancialHubMCPError("El servidor no devolvió un catálogo de herramientas válido.")
            return tools

    def call_tool(self, name, arguments):
        if not isinstance(name, str) or not name.strip() or not isinstance(arguments, dict):
            raise ValueError("La herramienta MCP y sus argumentos deben ser válidos.")
        with self._lock:
            from ..research.financial_hub_pipeline import READ_TOOLS
            if name not in READ_TOOLS:
                raise ValueError("Solo se admiten lecturas de Financial Hub.")
            result = self._read("tools/call", {"name": name, "arguments": arguments})
            if result.get("isError"):
                # MCP tool failures are returned in content rather than JSON-RPC's
                # error slot. Preserve the useful provider message for diagnosis,
                # while bounding it and never exposing request credentials.
                details = " ".join(str(item.get("text", "")) for item in result.get("content", [])
                                   if isinstance(item, dict) and item.get("type") == "text")
                raise FinancialHubMCPError("Financial Hub: " + (details[:400] or "error de herramienta"))
            return result

