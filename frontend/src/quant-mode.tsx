import {useState} from "react";
import {api,date,follow,num,pc,type Job} from "./api";
import {Badge,Empty,ErrorBox,Panel,useQuery} from "./components";

type Method={status:string;interpretation?:string;pairs_tested?:number;pairs?:{left:string;right:string;qvalue:number;current_z:number|null;statistically_supported:boolean}[];
  test_pinball?:number;baseline_test_pinball?:number;test_interval_coverage?:number;
  nonoverlapping_test_dates?:number;nonoverlapping_test_interval_coverage?:number;baseline_kind?:string;
  symbols?:string[];chosen_on_validation?:string;preferred_on_validation?:string;
  test?:{total_return:number;benchmark_ten_percent_return:number};current_probabilities?:Record<string,number>;
  noise_modes?:number;signal_modes?:number;weights?:number[]|Record<string,number>;fraction?:number;reason?:string;
  assets?:Record<string,{rsi14:number;ema20:number;macd:number;bollinger_lower:number;bollinger_upper:number}>;
  test_start?:string;test_end?:string;test_mse?:number;baseline_test_mse?:number;test_qlike?:number;baseline_test_qlike?:number;
  last_forecast_annual_volatility?:number;frontier?:{train_return:number;train_volatility:number}[];
  holdout?:{total_return:number;annualized_volatility:number;max_drawdown:number};equal_weight_holdout?:{total_return:number};
  variance_contributions?:Record<string,number>};
type State={profiles:{full:boolean;numerical:boolean};report:null|{as_of:string;status:string;symbols:string[];observations:number;methods:Record<string,Method>;
  panel_engine?:string;packages?:Record<string,string|null>;
  economic_factors:{status:string;assets?:unknown[]};macro_vintages:Record<string,{status:string}>;
  catalysts:{status:string;observations:number;events:number}}};
const labels:Record<string,string>={COINTEGRATION_OU:"Cointegración, Johansen y OU",HMM:"Regímenes ocultos de Markov",
  FRACTIONAL_KELLY:"Kelly fraccional",SVD_PCA:"Factores y residuos SVD/PCA",ALMGREN_CHRISS:"Planificación de ejecución Almgren–Chriss",
  HAWKES:"Intensidad de eventos Hawkes",FFT_HAAR:"FFT y ondículas Haar",GRU:"Red temporal GRU",CAUSAL_ATTENTION:"Atención temporal causal",
  LSTM:"Red temporal LSTM",TCN:"Red convolucional temporal",DQN:"Aprendizaje por refuerzo DQN",RMT:"Limpieza de matrices aleatorias",
  TA_LIB:"Indicadores TA-Lib",ARIMA:"ARIMA de retornos",GARCH:"GARCH de volatilidad",PYPFOPT:"Frontera eficiente (PyPortfolioOpt)",
  RISKFOLIO:"Paridad de riesgo (Riskfolio-Lib)"};
const states:Record<string,string>={RESEARCH_ONLY:"En investigación",FITTED:"Ajustado",AVAILABLE:"Calculado",
  SCENARIO_SIZING_REFERENCE:"Referencia de tamaño por escenarios",RESEARCH_SCHEDULE:"Trayectoria simulada",
  RESEARCH_FEATURES:"Características calculadas",GENUINE_TIMESTAMPED_EVENTS_REQUIRED:"Necesita eventos de negociación u órdenes fechados",
  INSUFFICIENT_COMMON_DAILY_HISTORY:"Faltan cierres comunes",INSUFFICIENT_TEMPORAL_DATA:"Falta histórico temporal",
  PYTORCH_REQUIRED:"Dependencia de redes pendiente",STATSMODELS_REQUIRED:"Dependencia estadística pendiente",
  INVALID_TEMPORAL_DATES:"Fechas duplicadas, inválidas o fuera de orden",NONFINITE_NEURAL_FIT:"Ajuste neuronal inválido",
  NONFINITE_NEURAL_TEST:"Evaluación neuronal inválida",INSUFFICIENT_PURGED_TEMPORAL_SPLIT:"Faltan fechas tras la purga temporal",
  NEURAL_RESEARCH_NOT_REQUESTED:"Redes no solicitadas en esta ejecución",CONSTANT_SERIES:"Serie sin variación",
  INSUFFICIENT_ASSETS:"Faltan dos o más activos con histórico común",DEPENDENCY_UNAVAILABLE:"Dependencia ausente o incompatible",
  FIT_FAILED:"El ajuste no superó los controles"};

export function QuantMode(){
  const [profile,setProfile]=useState("latest");
  const suffix=profile==="latest"?"":`?neural=${profile==="full"}`;
  const query=useQuery<State>(`/portfolio/quant-mode${suffix}`,60);
  const [job,setJob]=useState<Job>(),[neural,setNeural]=useState(true);
  const [pending,setPending]=useState(false),[error,setError]=useState("");
  async function run(){
    setPending(true);setError("");
    try{const queued=await api<Job>("/portfolio/quant-mode",{neural});setJob(queued);
      await follow(queued.id,setJob,AbortSignal.timeout(600000));setProfile(neural?"full":"numerical");query.reload();}
    catch(e){setError((e as Error).message);}finally{setPending(false);}
  }
  const report=query.data?.report;
  return <Panel title="Modo quant" meta={<button className="button secondary small" onClick={run} disabled={pending}>{pending?"Investigando…":"Ejecutar modo quant"}</button>}>
    <div className="panel-body">
      <p className="muted">Contrasta métodos matemáticos sobre históricos en EUR. Cada experimento registra datos y resultados. Este panel investiga; las órdenes conservan sus controles de tesis, riesgo, efectivo y ejecución.</p>
      <label className="check-label"><input type="checkbox" checked={neural} disabled={pending} onChange={e=>setNeural(e.target.checked)}/> Incluir GRU, atención causal, LSTM, TCN y DQN</label>
      <label>Informe <select value={profile} onChange={e=>setProfile(e.target.value)}>
        <option value="latest">Informe más completo disponible</option>
        <option value="full" disabled={!query.data?.profiles.full}>Con redes neuronales</option>
        <option value="numerical" disabled={!query.data?.profiles.numerical}>Solo métodos numéricos</option>
      </select></label>
      {(error||query.error)&&<ErrorBox error={error||query.error}/>}
      {pending&&job&&<p role="status"><Badge state={job.state}/>{job.error||"Experimentos en curso; el gestor continúa por su vía operativa"}</p>}
      {!report?<Empty>El primer estudio quant todavía no está disponible.</Empty>:<>
        <p>{report.symbols.length} activos · {report.observations} cierres comunes · {date(report.as_of)}
          {report.panel_engine==="POLARS_LAZY"&&" · panel alineado con Polars"}</p>
        <div className="table-scroll"><table><thead><tr><th>Método</th><th>Estado</th><th>Resultado y alcance</th></tr></thead><tbody>
          {Object.entries(report.methods).map(([name,method])=><tr key={name}><td>{labels[name]??name}</td><td>{states[method.status]??method.status}</td>
            <td><details><summary>{method.pairs_tested!=null?`${method.pairs_tested} pares contrastados`:method.test_pinball!=null?"Validación temporal y errores":method.current_probabilities?"Probabilidades de estado":method.noise_modes!=null?`${method.noise_modes} modos de ruido` : "Consultar método"}</summary>
              {method.interpretation&&<p className="muted">{method.interpretation}</p>}
              {method.pairs&&<p>{method.pairs.filter(p=>p.statistically_supported).slice(0,6).map(p=>`${p.left}/${p.right} · q ${num(p.qvalue)} · z ${num(p.current_z)}`).join("; ")||"Ningún par supera todos los contrastes de estabilidad y selección."}</p>}
              {method.current_probabilities&&<p>{Object.entries(method.current_probabilities).map(([k,v])=>`${k}: ${pc(v)}`).join(" · ")}</p>}
              {method.test_pinball!=null&&<p>Pérdida cuantílica en test {method.test_pinball.toFixed(5)} · referencia {method.baseline_kind==="TRAINING_EMPIRICAL_QUANTILES_PER_ASSET"?"histórica por activo ":""}{method.baseline_test_pinball?.toFixed(5)} · cobertura observada {pc(method.test_interval_coverage)}.</p>}
              {method.nonoverlapping_test_dates!=null&&<p>Cobertura en {method.nonoverlapping_test_dates} fechas con ventanas sin solapamiento: {pc(method.nonoverlapping_test_interval_coverage)}.</p>}
              {method.symbols&&<p>Activos evaluados: {method.symbols.join(" · ")}.</p>}
              {method.chosen_on_validation===name&&<p>{method.preferred_on_validation==="TRAINING_EMPIRICAL_QUANTILES_PER_ASSET"
                ?"La referencia histórica obtuvo menor pérdida en validación.":"Menor pérdida entre las redes en el periodo de validación."}</p>}
              {method.test&&<p>Variación en el entorno proxy de test: {pc(method.test.total_return)} · referencia al 10 % de exposición {pc(method.test.benchmark_ten_percent_return)}. Pendiente de reproducción en el libro completo.</p>}
              {name==="TA_LIB"&&method.assets&&Object.entries(method.assets).slice(0,8).map(([symbol,a])=><p key={symbol}>
                {symbol} · RSI14 {num(a.rsi14)} · EMA20 {num(a.ema20)} · MACD {num(a.macd)} · Bollinger {num(a.bollinger_lower)} a {num(a.bollinger_upper)}</p>)}
              {method.test_start&&<p>Test del {date(method.test_start)} al {date(method.test_end)}.</p>}
              {method.test_mse!=null&&<p>Error cuadrático en test {method.test_mse.toExponential(3)} · retorno cero {method.baseline_test_mse?.toExponential(3)}.</p>}
              {method.test_qlike!=null&&<p>Pérdida QLIKE {num(method.test_qlike)} · varianza constante {num(method.baseline_test_qlike)} · volatilidad anualizada siguiente {pc(method.last_forecast_annual_volatility)}.</p>}
              {method.holdout&&<p>Test de comprar y mantener · retorno {pc(method.holdout.total_return)} · equiponderada {pc(method.equal_weight_holdout?.total_return)} · volatilidad {pc(method.holdout.annualized_volatility)} · caída máxima {pc(method.holdout.max_drawdown)}. Antes de gastos.</p>}
              {method.frontier&&<ul>{method.frontier.map((p,i)=><li key={i}>Retorno estimado {pc(p.train_return)} · volatilidad estimada {pc(p.train_volatility)}</li>)}</ul>}
              {method.variance_contributions&&<p>Aportación a varianza en entrenamiento · {Object.entries(method.variance_contributions).map(([k,v])=>`${k} ${pc(v)}`).join(" · ")}</p>}
            </details></td></tr>)}
        </tbody></table></div>
        <p className="muted">Los pares requieren cortos y préstamo de títulos que el libro actual no utiliza. Hawkes y ejecución intradía necesitan datos de eventos y liquidez verificables. Las redes usan cierres diarios, sin presentar sus resultados como predicciones de minutos.</p>
        <details><summary>Factores económicos, macro y catalizadores</summary>
          <p>Exposiciones económicas: {report.economic_factors.assets?.length??0} activos con series coincidentes.</p>
          {Object.entries(report.macro_vintages).map(([series,data])=><p key={series}>{series}: {data.status==="FRED_API_KEY_NOT_CONFIGURED"?"Conexión FRED con clave pendiente":data.status==="AVAILABLE"?"Versión fechada disponible":data.status}</p>)}
          <p>Divulgaciones corporativas: {report.catalysts.events}; seguimientos evaluables: {report.catalysts.observations}. Su relación con precios es descriptiva.</p>
        </details>
        {report.packages&&<details><summary>Versiones del laboratorio</summary><p>{Object.entries(report.packages).map(([name,value])=>`${name} ${value??"pendiente"}`).join(" · ")}</p></details>}
        <a className="text-link" href={`/api/portfolio/quant-mode/download${suffix}`}>Descargar métodos, métricas y limitaciones</a>
      </>}
    </div>
  </Panel>;
}
