"""JSON process boundary for the separately licensed MCMCneuro adaptation."""
import json
from pathlib import Path
import subprocess
import sys

import numpy as np


ROOT=Path(__file__).resolve().parents[3]
ENGINE=ROOT/"integrations"/"mcmcneuro"/"engine.py"
COMMIT="c4432c2592018751de0259c177a88caded6ff91f"


def training_graph(x,groups):
    groups=np.asarray(groups)
    unique=np.unique(groups)
    # Group before binarisation: same-month issuers are not independent macro
    # observations. Only training months supplied by the purged split enter.
    monthly=np.array([np.mean(x[groups==g],axis=0) for g in unique])
    variable=np.flatnonzero(np.std(monthly,axis=0)>1e-8)
    base=dict(status="INSUFFICIENT_VARIABLE_MONTHLY_SIGNALS",projection=np.eye(x.shape[1]).tolist(),
        source_repository="https://github.com/brandimarte/MCMCneuro",upstream_commit=COMMIT,
        training_months=unique.tolist(),signal_columns=variable.tolist(),licensed_worker="GPL-3.0-or-later")
    if len(unique)<12 or len(variable)<2:return base
    # The anchor's missing-value indicators may carry useful information, but
    # constants never acquire artificial edges from equality alone.
    if not ENGINE.is_file():return base|dict(status="MCMCNEURO_WORKER_UNAVAILABLE")
    monthly=monthly[-240:,variable]
    median=np.median(monthly,axis=0)
    bits=(monthly>median).astype(int)
    variable_bits = np.any(bits != bits[0], axis=0)
    variable = variable[variable_bits]
    bits = bits[:, variable_bits]
    base.update(training_months=unique[-240:].tolist(), signal_columns=variable.tolist())
    if len(variable) < 2:
        return base
    if len(variable) > 64:
        return base | dict(status="MCMCNEURO_SIGNAL_BUDGET_EXCEEDED")
    try:
        result=subprocess.run([sys.executable,"-I",str(ENGINE)],input=json.dumps(dict(observations=bits.tolist())),
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding="utf-8",timeout=25,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=="win32" else 0)
        if result.returncode:return base|dict(status="MCMCNEURO_WORKER_FAILED")
        packet=json.loads(result.stdout)
        if not isinstance(packet, dict):
            return base | dict(status="MCMCNEURO_INVALID_RESULT")
        if packet.get("upstream_commit")!=COMMIT or packet.get("status")!="SAMPLED_GRAPH":
            return base|dict(status="MCMCNEURO_SAMPLING_NOT_ACCEPTED",diagnostics=packet)
        posterior=np.asarray(packet.pop("edge_posterior", None),dtype=float)
        if (posterior.shape!=(len(variable),len(variable)) or not np.isfinite(posterior).all()
                or np.any((posterior < 0) | (posterior > 1)) or not np.allclose(posterior, posterior.T)
                or not np.allclose(np.diag(posterior), 1)):
            return base|dict(status="MCMCNEURO_INVALID_RESULT")
        # Keep own signal and well-supported positive edges. This projection is
        # a model feature, never a licence to increase a position's risk limit.
        adjacency=np.where(posterior>=.75,posterior,0.)
        np.fill_diagonal(adjacency,1.)
        adjacency/=adjacency.sum(axis=1,keepdims=True)
        projection=np.eye(x.shape[1])
        projection[np.ix_(variable,variable)]=adjacency
        return base|dict(status="TRAINING_GRAPH_AVAILABLE",projection=projection.tolist(),
            edge_posterior=posterior.tolist(),diagnostics=packet,
            input_basis="Training-month mean standardized financial features, thresholded at training median")
    except (subprocess.TimeoutExpired,OSError):
        return base|dict(status="MCMCNEURO_WORKER_UNAVAILABLE")
    except (TypeError, ValueError):
        return base | dict(status="MCMCNEURO_INVALID_RESULT")
