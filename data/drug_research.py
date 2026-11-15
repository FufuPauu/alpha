"""Public primary-source drug dossier; no medical advice or invented success odds."""
from datetime import datetime,timezone
from urllib.parse import quote
import requests

def research_drug(drug):
    drug=drug.strip()
    if not 2<=len(drug)<=100 or not all(c.isalnum() or c in ' -.' for c in drug):raise ValueError('Nombre de fármaco no válido')
    result=dict(drug=drug,at=datetime.now(timezone.utc).isoformat(),sources=[],studies=[],chemistry={},label={},warnings=[],
        qualification='Coincidencia por nombre, sin verificar titularidad, patentes ni exposición económica del emisor. El registro de un ensayo no demuestra eficacia, aprobación ni probabilidad de éxito.')
    def get(name,url,params=None):
        try:
            r=requests.get(url,params=params,timeout=15);r.raise_for_status()
            data=r.json();result['sources'].append(dict(name=name,url=r.url,status='OK'));return data
        except (requests.RequestException,ValueError) as exc:
            result['sources'].append(dict(name=name,url=url,status='UNAVAILABLE'));result['warnings'].append(name+': '+type(exc).__name__);return {}
    studies=get('ClinicalTrials.gov','https://clinicaltrials.gov/api/v2/studies',{'query.intr':drug,'pageSize':10,'format':'json'})
    for study in studies.get('studies',[]):
        p=study.get('protocolSection',{});identifier=p.get('identificationModule',{});status=p.get('statusModule',{});design=p.get('designModule',{})
        result['studies'].append(dict(id=identifier.get('nctId'),title=identifier.get('briefTitle'),status=status.get('overallStatus'),
            phases=design.get('phases',[]),sponsor=p.get('sponsorCollaboratorsModule',{}).get('leadSponsor',{}).get('name'),
            conditions=p.get('conditionsModule',{}).get('conditions',[]),has_results=bool(study.get('hasResults')),
            source='https://clinicaltrials.gov/study/'+str(identifier.get('nctId',''))))
    chemistry=get('PubChem','https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/'+quote(drug,safe='')+'/property/MolecularFormula,MolecularWeight,IUPACName/JSON')
    records=chemistry.get('PropertyTable',{}).get('Properties',[])
    if len(records)==1:result['chemistry']=records[0]
    else:result['warnings'].append('Identidad química no resuelta de forma única; anticuerpos y mezclas pueden no tener una entidad molecular simple.')
    labels=get('FDA openFDA','https://api.fda.gov/drug/label.json',{'search':'openfda.generic_name:"'+drug+'"','limit':5})
    rows=[r for r in labels.get('results',[]) if any(str(n).strip().casefold()==drug.casefold() for n in r.get('openfda',{}).get('generic_name',[]))]
    rows.sort(key=lambda r:str(r.get('effective_time','')),reverse=True)
    result['label_candidates']=[dict(set_id=r.get('set_id'),effective_time=r.get('effective_time'),generic_name=r.get('openfda',{}).get('generic_name')) for r in rows]
    if rows:
        row=rows[0]
        result['label']={key:row.get(key,[]) for key in ('mechanism_of_action','clinical_pharmacology','indications_and_usage','warnings','contraindications')}
        result['label']['set_id']=row.get('set_id');result['warnings'].append('Primera coincidencia del etiquetado FDA; verificar formulación, jurisdicción e identidad exacta. No es aprobación de todos los ensayos listados.')
    return result
