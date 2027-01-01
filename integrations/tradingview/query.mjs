// One bounded read; never creates a persistent market-wide subscription.
import {getCandles, getSymbolInfo} from '@mathieuc/tradingview/data';
let input='';
for await (const chunk of process.stdin) { input+=chunk; if(input.length>4096) throw new Error('INPUT_LIMIT'); }
const q=JSON.parse(input);
if (!/^[A-Z0-9_]+:[A-Z0-9_.!/-]+$/.test(q.symbol ?? '')) throw new Error('QUALIFIED_SYMBOL_REQUIRED');
const count=Math.max(20,Math.min(1000,Number(q.count)||250));
const query={symbol:q.symbol,timeframe:'D',count,maxCount:1000,timeoutMs:18000,adjustment:'splits',session:'regular'};
try {
  const candles=await getCandles(query);
  const info=await getSymbolInfo({symbol:q.symbol,timeoutMs:12000});
  process.stdout.write(JSON.stringify({status:'RESEARCH_DATA',provider:'TRADINGVIEW_COMMUNITY',
    symbol:q.symbol,resolved_symbol:info.full_name ?? null,source_id:info.source_id ?? null,
    observed_at:new Date().toISOString(),currency:info.currency_code ?? info.currency ?? null,
    source_route_substituted:!!info.full_name && info.full_name!==q.symbol,
    adjustment:'splits',time_basis:'BAR_OPEN_UNIX_SECONDS',realtime_verified:false,
    execution_eligible:false,candles,metadata:info}));
} catch(error) {
  // Do not serialize transport errors, tokens or account details.
  process.stdout.write(JSON.stringify({status:'SOURCE_UNAVAILABLE',provider:'TRADINGVIEW_COMMUNITY',execution_eligible:false}));
  process.exitCode=2;
}
