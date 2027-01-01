export type Job = {
  payload?: {symbol?:string};
  id: string; kind: string; state: string; attempts: number; error?: string; symbol?: string;
  country?: string; created_at?: string; due_at?: string; result?: Record<string, unknown>;
};
export type Summary = {
  revision_of?:string; version?:string;
  id: string; symbol: string; name: string; status: string; as_of: string;
  currency?: string; price?: string; upside?: number; joint_upside?:number; opinion_upside?:number;
};
export type Listing = {
  symbol: string; name: string; exchange?: string; country?: string; country_basis?: string;
  currency?: string; isin?: string; cik?: number; provider_pe?: number; source_url: string; observed_at: string;
};
export type ListingResult = { items:Listing[]; next_offset?:number; exact_symbol?:string };
export type MarketDepth = {
  captured_at?:string;
  listings:number; markets:number; dated_quotes:number; dated_quote_target:number|null;
  legal_records_local:number; regional_coverage_factor:number; regional_page_budget:number;
  registry?:{entities:number;as_of:string;source:string};
};
export type Account = {
  cash_cents: number; initial_cents: number; reserve_cents: number; available_cents: number;
  lots: number; enabled: boolean; effective_authority: boolean; write_authority?: boolean; imported_from?: string;
  managed?: boolean;
};
export type Overview = {
  totals: { instruments: number; countries: number; analyses: number; pending: number };
  coverage: { country: string; listings: number }[]; recent: Summary[]; account?: Account;
};
export type Annual = {
  period_end: string; published_on?: string; currency: string; balance: string;
  values: Record<string, number>; observations: Record<string, {
    source: string; tag: string; currency?: string; unit?:string; value: number; published_on?: string; accession?: string;
  }>;
};
export type MacroIndicator = {series:string;label:string;unit:string;value:number|null;status:string;
  observed_on:string|null;source:string};
export type MacroGeography = {available_at:string;market_country:string|null;exchange:string|null;issuer_country:string|null;
  global_indicators:MacroIndicator[];market_indicators:MacroIndicator[]};
export type Snapshot = {
  thesis?:import("./valuation-review").Thesis; macro?:import("./valuation-review").Macro;
  pre_delivery_audit?:{agent_synthesis:{net_ev:number;conservative_ev:number;horizon_sessions:number}};
  macro_geography?: MacroGeography;
  investment_memo?:{status:string;narrative:string[];supporting_arguments:{id:string;title:string;observed:number;observed_text?:string;period_label?:string;implication:string}[];
    challenging_arguments:{id:string;title:string;observed:number;observed_text?:string;period_label?:string;implication:string}[];
    data_requests:{code:string;priority:number;question:string;preferred_source:string;blocks:boolean}[]};
  primary_evidence?:{documents:{id:string;url:string;retrieved_at:string;excerpt:string;topic_mentions:string[]}[]};
  quant_diagnostics?:{status:string;currency?:string;assumed_growth?:number;implied_growth?:number|null;inverse_status?:string;
    reproduced_base_price?:number;roic_fade_upside?:number;joint_stress_upside?:number;
    discount_sensitivity?:{discount_rate:number;price:number|null;upside:number|null}[]};
  peer_context?:{status:string;peer_issuers:number;available_at:string;
    metrics:Record<string,{percentile:number;observations:number}>};
  shadow_analysis?: {mode:string;status:string;executable:boolean;production_price?:number;roic_fade_price?:number;
    joint_stress_price?:number;historical_change_observations?:number;uncertainty_status?:string;
    uncertainty?:{p10:number;p50:number;p90:number}|null};
  research_scope?: { asset_label:string;sector_label:string;drivers:string;evidence:string;model:string;asset_method:string;knowledge_status:string };
  information_audit?: {blocking:boolean;checks:{code:string;state:string;detail:string}[]};
  biomedical?: {scope:string;warnings:string[];trials:{nct:string;title:string;phases:string[];status:string;source:string}[];
    labels:{brand:string[];generic:string[];mechanism:string;pharmacodynamics:string;pharmacokinetics:string;indications:string;source:string}[]};
  id: string; symbol: string; name: string; sector?: string; as_of: string; reporting_currency?: string;
  quote: { price: string; currency: string; observed_at: string; provider: string; source: string } | null;
  issuer?: { lei:string;status?:string;source:string };
  valuation: { status: string; price?: number; upside?: number; reason?: string; method?: string;
    assumptions: Record<string, unknown>;
    scenarios?: Record<string, { price: number; ev?:number; terminal_pv?:number; terminal_share?: number }>;
    projections?: {revenue?:number}[];
    uncertainty?: { p10: number; p50: number; p90: number; accepted: number; rejected: number;
      relative_interval_width?:number;numerical_median_dispersion?:number };
  };
  annual: Annual[]; metrics: Record<string, number | null>; risks: Record<string, number | string | null>;
  controls: { balance: string; coverage: number; publication_dated: boolean; conflicting_fields: string[] };
  warnings: string[]; sparkline: { date: string; close: number }[];
  company?: { description:string; source:string; sector?:string; industry?:string; employees?:number; country?:string;
    officers:{name:string;role:string;fiscal_year?:number}[] };
  signals?:Record<string,number|null>;
};

export async function api<T>(path: string, data?: unknown, signal?: AbortSignal, headers?: HeadersInit): Promise<T> {
  const response = await fetch("/api" + path, data === undefined ? { signal } : {
    signal, method: "POST", headers: { "Content-Type": "application/json", ...headers }, body: JSON.stringify(data),
  });
  if (!response.ok) {
    let problem;
    try { problem = await response.json(); } catch { /* proxy errors can be plain text */ }
    if (Array.isArray(problem?.detail)) throw new Error(problem.detail.map((e: { msg: string }) => e.msg).join(" · "));
    throw new Error(problem?.detail || "No se pudo completar la solicitud.");
  }
  return response.json();
}

export async function follow(id: string, status: (job: Job) => void, signal: AbortSignal) {
  while (!signal.aborted) {
    const job = await api<Job>("/jobs/" + id, undefined, signal);
    status(job);
    if (job.state === "DONE") return job.result || {};
    if (job.state === "FAILED") throw new Error(job.error || "El trabajo falló.");
    await new Promise(resolve => setTimeout(resolve, job.state === "RETRY" ? 4500 : 1100));
  }
  throw new DOMException("Cancelado", "AbortError");
}

export const nf = new Intl.NumberFormat("es-ES", { maximumFractionDigits: 2 });
export const integer = new Intl.NumberFormat("es-ES", { maximumFractionDigits: 0 });
export const compact = new Intl.NumberFormat("es-ES", { maximumFractionDigits: 2, notation: "compact" });
const df = new Intl.DateTimeFormat("es-ES", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
const day = new Intl.DateTimeFormat("es-ES", { day: "2-digit", month: "short", year: "numeric" });
export const date = (value?: string) => value ? (value.length === 10 ? day : df).format(new Date(value)) : "—";
export const pc = (value?: number | null) => typeof value === "number" ? nf.format(value * 100) + "%" : "—";
export const valuationGap = (value?:number|null) =>
  value!=null && value<=-1 ? "Sin valor residual positivo" : pc(value);
export const num = (value?: number | null) => typeof value === "number" ? nf.format(value) : "—";
export const eur = (value?: number | null) => typeof value === "number" ? nf.format(value / 100) + " €" : "—";
const names = new Intl.DisplayNames("es", { type: "region" });
export function country(value?: string) {
  if (!value || !/^[A-Z]{2}$/.test(value)) return "Sin mercado";
  return names.of(value) || value;
}
