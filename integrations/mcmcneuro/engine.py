#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Financial adaptation of MCMCneuro's graph energy and Metropolis method.
# Original project: Pedro Brandimarte Mendonca, brandimarte/MCMCneuro.
# This Python port and its financial data interface were added in 2026.
# Distributed under the GNU GPL v3 or later; see LICENSE_GPL. No warranty.
"""Bounded JSON worker; never imports the trading application or writes orders.

Unlike the original experimental spike reader, input is a dated training-only
binary matrix. Method 2 rewards equal states, penalising each included edge.
No multi-neuron interaction terms exist: the exact posterior factorises. We
report this analytic reference to test the sampled marginals, not as evidence
of causal connectivity or predictive alpha.
"""
import json
import math
import random
import sys

COMMIT="c4432c2592018751de0259c177a88caded6ff91f"


def infer(packet):
    observations=packet["observations"]
    if not 12<=len(observations)<=240:
        raise ValueError("Expected 12 to 240 training-month states")
    width=len(observations[0])
    if not 2<=width<=64 or any(len(r)!=width or any(v not in (0,1) for v in r) for r in observations):
        raise ValueError("Expected a rectangular binary training matrix, 2 to 64 signals")
    penalty=float(packet.get("penalty",.55))
    if not math.isfinite(penalty) or not 0<penalty<1:raise ValueError("Invalid edge penalty")
    edges=[(i,j) for i in range(1,width) for j in range(i)]
    energy=[sum(r[i]==r[j] for r in observations)-penalty*len(observations) for i,j in edges]
    exact=[1/(1+math.exp(-max(-700,min(700,e)))) for e in energy]
    # Count rejected states too: counting only accepted proposals biases the
    # posterior. Use log acceptance to avoid exponential overflow.
    steps=max(16384,len(edges)*96);burn=len(edges)*24;thin=16
    estimates=[];acceptances=[]
    for seed in (37,71,109,173):
        rng=random.Random(seed)
        state=[rng.randrange(2) for _ in edges]
        counts=[0]*len(edges);draws=0;accepted=0
        for step in range(burn+steps):
            edge=rng.randrange(len(edges))
            log_ratio=(1-2*state[edge])*energy[edge]
            if math.log(max(rng.random(),1e-300))<min(0,log_ratio):
                state[edge]=1-state[edge]
                if step>=burn:accepted+=1
            if step>=burn and (step-burn)%thin==0:
                draws+=1
                for k,value in enumerate(state):counts[k]+=value
        estimates.append([c/draws for c in counts]);acceptances.append(accepted/steps)
    average=[sum(chain[k] for chain in estimates)/len(estimates) for k in range(len(edges))]
    error=max(abs(a-p) for a,p in zip(average,exact))
    posterior=[[float(i==j) for j in range(width)] for i in range(width)]
    for (i,j),probability in zip(edges,average):posterior[i][j]=posterior[j][i]=probability
    return dict(status="SAMPLED_GRAPH" if error<=.12 else "SAMPLING_DIAGNOSTIC_FAILED",
        backend="MCMCNEURO_PYTHON_FINANCIAL_PORT",upstream_commit=COMMIT,upstream_executable_run=False,
        method=2,penalty=penalty,chains=4,steps_per_chain=steps,burn_in_per_chain=burn,thin=thin,
        observations=len(observations),edge_posterior=posterior,acceptance_rates=acceptances,
        max_marginal_error_vs_exact=error,
        model="P(G|X) proportional to exp(sum_edges G_ij*(equal_states_ij-penalty*T))",
        limitations=["Undirected coactivation, not causal direction or a human neural network",
            "Binary monthly states discard magnitude and within-month order",
            "Penalty is an assumed prior; posterior marginals are not return probabilities",
            "Agreement with exact marginals is a numerical check, not proof of chain mixing"])


if __name__=="__main__":
    raw=sys.stdin.read(262145)
    if len(raw)>262144:raise ValueError("Input budget exceeded")
    json.dump(infer(json.loads(raw)),sys.stdout,allow_nan=False,separators=(",",":"))
