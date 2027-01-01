import { lazy, Suspense, useEffect, useRef, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { Activity, BrainCircuit, Archive, BarChart3, Menu, Search, ShieldCheck, WalletCards, X } from "lucide-react";
import { ArchivePage } from "./pages";
import { Loading, useQuery } from "./components";
import "./styles.css";

const ResearchPage = lazy(() => import("./research").then(module => ({default:module.ResearchPage})));
const SnapshotPage = lazy(() => import("./research").then(module => ({default:module.SnapshotPage})));
const PortfolioPage = lazy(() => import("./portfolio-page"));
const FinancialScreener = lazy(() => import("./financial-screener").then(module => ({default:module.FinancialScreenerPage})));
const PartialPage = lazy(() => import("./hub-engines").then(module=>({default:module.PartialPage})));
const EnginesPage = lazy(() => import("./hub-engines"));
const Brain = lazy(() => import("./brain"));
const items = [
  ["gestor","Gestor y cartera",WalletCards],
  ["screener","Buscar acciones",Search],
  ["investigacion","Análisis",BarChart3],
  ["cerebro","Cerebro y aprendizaje",BrainCircuit],
  ["motores","Motores y datos",Activity],
  ["archivo","Archivo histórico",Archive],
] as const;
function readRoute() {
  const parts = window.location.hash.replace(/^#/,"").split("/");
  const decode = (s?:string) => { try { return decodeURIComponent(s || ""); } catch { return ""; } };
  const aliases:Record<string,string>={universo:"screener",cartera:"gestor",resumen:"gestor",actividad:"motores",laboratorio:"motores"};
  return {page: parts[0]==="gestor" && parts[1]==="conexiones"?"motores":aliases[parts[0]] || parts[0] || "gestor", sub: parts[0]==="gestor"?"":decode(parts[1]), extra: decode(parts[2])};
}

function Terminal() {
  const [route, setRoute] = useState(readRoute);
  const [query,setQuery] = useState("");
  const [nav,setNav] = useState(false);
  const globalSearch = useRef<HTMLInputElement>(null);
  const main = useRef<HTMLElement>(null);
  const health = useQuery<{authenticated:boolean}>("/sources/financial-hub-mcp",180);
  useEffect(() => {
    const navigate = () => { setRoute(readRoute()); setNav(false); window.scrollTo(0,0); main.current?.focus(); };
    const keyboard = (event:KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase()==="k") {
        event.preventDefault(); globalSearch.current?.focus();
      }
      if (event.key==="Escape") setNav(false);
    };
    window.addEventListener("hashchange",navigate);
    window.addEventListener("keydown",keyboard);
    return () => { window.removeEventListener("hashchange",navigate); window.removeEventListener("keydown",keyboard); };
  }, []);
  function openSearch(event:FormEvent) {
    event.preventDefault(); if (query.trim()) window.location.hash = "screener/"+encodeURIComponent(query.trim());
  }
  const current = items.find(([key])=>key===route.page)?.[1] || "Gestor y cartera";
  return <div className="terminal">
    <a className="skip" href="#content" onClick={e => {e.preventDefault(); main.current?.focus();}}>Saltar al contenido</a>
    <aside className={"sidebar "+(nav?"opened":"")} id="navigation">
      <a className="brand" href="#gestor"><span className="brand-mark">α</span><span>Finding <b>Alphas</b><small>Terminal de inversión</small></span></a>
      <nav aria-label="Navegación principal">
        {items.map(([key,label,Icon])=><a key={key} href={"#"+key} className={current===label?"active":""} aria-current={current===label?"page":undefined}>
          <Icon size={18} strokeWidth={1.8}/><span>{label}</span></a>)}
      </nav>
      <div className="sidebar-bottom"><div className="sidebar-mode"><ShieldCheck size={18} /><div><strong>Modo simulado</strong><small>Cartera en EUR</small></div></div></div>
    </aside>
    <div className="shell">
      <header className="topbar">
        <div className="current"><button className="menu-button" onClick={()=>setNav(!nav)} aria-expanded={nav} aria-controls="navigation" aria-label={nav?"Cerrar menú":"Abrir menú"}>
          {nav?<X size={22}/>:<Menu size={22}/>}</button><span>{current}</span></div>
        <form className="global-search" onSubmit={openSearch}><Search size={17}/><input ref={globalSearch} aria-label="Buscar en el universo"
          placeholder="Buscar empresa, ticker o ISIN" value={query} maxLength={80} onChange={e=>setQuery(e.target.value)} /><kbd>Ctrl K</kbd></form>
        <a href="#motores" className="connection"><span className={health.data?.authenticated && !health.error?"status-dot ready":"status-dot"} />{health.error?"Revisar MCP":health.data?.authenticated?"Financial Hub MCP":health.data?"Autorizar MCP":"Conectando"}</a>
      </header>
      <main id="content" tabIndex={-1} ref={main}>
        <Suspense fallback={<Loading/>}>
          {route.page==="screener"?<FinancialScreener key={route.sub} initial={route.sub}/>:
           route.page==="investigacion"?(route.sub==="trabajo"?<ResearchPage key={"job-"+route.extra} initial="" resume={route.extra}/>:
             route.sub && route.sub!=="ticker"?<SnapshotPage key={route.sub} id={route.sub}/>:<ResearchPage key={route.extra} initial={route.extra}/>):
           route.page==="cerebro"?<Brain/>:route.page==="motores"?(route.sub?<PartialPage id={route.sub}/>:<EnginesPage/>):route.page==="archivo"?<ArchivePage/>:<PortfolioPage/>}
        </Suspense>
      </main>
    </div>
  </div>;
}
createRoot(document.getElementById("root")!).render(<Terminal/>);
