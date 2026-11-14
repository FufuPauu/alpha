"""Optional provider-neutral JSON research agent transport.

Endpoint and bearer token are read from env, never stored in exported results.
The configured service must accept task/evidence and return a JSON object.
No model or external connection is claimed until configured and called.
"""
import os
import requests


class JsonResearchAgent:
    def __init__(self, endpoint_env="RESEARCH_AGENT_URL", token_env="RESEARCH_AGENT_TOKEN"):
        self.endpoint = os.getenv(endpoint_env)
        self.token = os.getenv(token_env)

    def analyze(self, task: str, evidence: dict) -> dict:
        if not self.endpoint or not self.endpoint.startswith("https://"):
            raise ValueError("Configure an HTTPS research-agent endpoint")
        if not evidence:
            raise ValueError("Evidence required; model must not invent observations")
        headers = {"Authorization": "Bearer "+self.token} if self.token else {}
        response = requests.post(self.endpoint, headers=headers, json={"task": task, "evidence": evidence}, timeout=30)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Research agent must return a JSON object")
        return data
