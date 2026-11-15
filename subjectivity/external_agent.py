"""Optional provider-neutral JSON research agent transport.

Endpoint and bearer token are read from env, never stored in exported results.
The configured service must accept task/evidence and return a JSON object.
No model or external connection is claimed until configured and called.
"""
import os
import requests
from urllib.parse import urlparse


def evidence_urls(value):
    if isinstance(value,dict):return set().union(*(evidence_urls(v) for v in value.values()),set())
    if isinstance(value,list):return set().union(*(evidence_urls(v) for v in value),set())
    return {value} if isinstance(value,str) and urlparse(value).scheme in {'http','https'} and urlparse(value).netloc else set()


def retrieve_primary_source(url):
    """Read proposed primary citations; retrieval is not verification of a thesis."""
    parsed=urlparse(url);host=(parsed.hostname or '').lower()
    trusted=('sec.gov','ecb.europa.eu','ifrs.org','clinicaltrials.gov','ncbi.nlm.nih.gov','fda.gov','ema.europa.eu')
    if parsed.scheme!='https' or parsed.username or parsed.port not in (None,443) or not any(host==h or host.endswith('.'+h) for h in trusted):
        raise ValueError('New model citations require a permitted public primary source')
    with requests.Session() as session:
        session.trust_env=False
        with session.get(url,timeout=(3,10),allow_redirects=False,stream=True) as response:
            response.raise_for_status()
            if response.status_code!=200:raise ValueError('Citation is not directly retrievable')
            content=next(response.iter_content(65536),b'')
            if len(content)<80:raise ValueError('Citation has insufficient retrievable material')
    return dict(url=url,status='PRIMARY_SOURCE_RETRIEVED',sample_bytes=len(content),
                limitation='Source access confirmed; individual interpretations and causal claims require corroboration')


class JsonResearchAgent:
    def __init__(self, endpoint_env="RESEARCH_AGENT_URL", token_env="RESEARCH_AGENT_TOKEN"):
        self.endpoint = os.getenv(endpoint_env)
        self.token = os.getenv(token_env)

    def analyze(self, task: str, evidence: dict) -> dict:
        if not self.endpoint or not self.endpoint.startswith("https://"):
            raise ValueError("Configure an HTTPS research-agent endpoint")
        if not evidence:
            raise ValueError("Evidence required; model must not invent observations")
        supplied=evidence_urls(evidence)
        if not supplied:raise ValueError('External interpretation requires supplied source URLs')
        headers = {"Authorization": "Bearer "+self.token} if self.token else {}
        response = requests.post(self.endpoint, headers=headers, json={"task": task, "evidence": evidence}, timeout=30)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Research agent must return a JSON object")
        cited=evidence_urls({k:v for k,v in data.items() if k not in {'model_source','origin'}})
        if not cited:raise ValueError('Model citations require a nonempty subset or retrievable primary sources')
        extra=cited-supplied
        if len(extra)>5:raise ValueError('At most five new citations per interpretation')
        data['source_checks']=[retrieve_primary_source(url) for url in sorted(extra)]
        data['origin']='EXTERNAL_MODEL_SOURCED_INTERPRETATION'
        data['evidence_validation']='Supplied citations retained; new primary citations retrieved. Interpretation and causal entailment remain unverified separately.'
        return data
