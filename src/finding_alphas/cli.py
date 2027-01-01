import argparse
import json
import logging
import os
from pathlib import Path
import signal
from threading import Event

from .runtime import configure_environment

# Apply before importing API/services, which load NumPy/SciPy and their native pools.
configure_environment()

from .api.app import build_app
from .config import ROOT, Settings
from .jobs.worker import Worker
from .migration import activate_managed, migrate
from .services import Services


def main():
    parser = argparse.ArgumentParser(prog="finding-alphas")
    commands = parser.add_subparsers(dest="command",required=True)
    serve = commands.add_parser("serve",help="Inicia la API y la interfaz.")
    serve.add_argument("--host",default="127.0.0.1")
    serve.add_argument("--with-worker",action="store_true")
    commands.add_parser("worker",help="Inicia el trabajador y el planificador persistente.")
    commands.add_parser("init",help="Crea el esquema y una cartera simulada nueva si procede.")
    depth = commands.add_parser("market-sync",help="Amplía el catálogo y captura cotizaciones fechadas.")
    depth.add_argument("--pages",type=int,choices=range(1,61),default=16,metavar="1..60")
    import_command = commands.add_parser("migrate",help="Importa el libro y snapshots de la versión anterior.")
    import_command.add_argument("--root",default=str(ROOT))
    transfer = commands.add_parser("transfer-paper-authority",help="Transfiere el permiso de escritura de una cuenta importada.")
    transfer.add_argument("--previous-writer-stopped",action="store_true",required=True)
    transfer.add_argument("--checkpoint",type=Path)
    transfer.add_argument("--revision")
    transfer.add_argument("--local-persistence",action="store_true")
    fit = commands.add_parser("quant-fit",help="Entrena y evalúa las señales con un panel histórico PIT.")
    fit.add_argument("dataset",type=Path)
    fit.add_argument("--horizon",type=int,default=21,choices=range(1,253),metavar="1..252")
    fit.add_argument("--threshold",type=float,default=.02)
    fit.add_argument("--output",type=Path)
    fit.add_argument("--publish",action="store_true",help="Archiva el diagnóstico y publica la última calibración para el gestor simulado.")
    broker = commands.add_parser("broker-paper",help="Concilia y ejecuta en una cuenta paper de Interactive Brokers.")
    broker.add_argument("--state",type=Path,required=True)
    broker.add_argument("--contracts",type=Path,required=True)
    broker.add_argument("--calendar",default="XNYS")
    broker.add_argument("--port",type=int,choices=(4002,7497),default=4002)
    broker.add_argument("--client-id",type=int,default=37)
    broker.add_argument("--submit",action="store_true")
    broker.add_argument("--once",action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = Settings()
    stop = Event()
    if args.command=="quant-fit":
        _quant_fit(settings,args)
        return
    if args.command=="serve":
        import uvicorn
        uvicorn.run(build_app(settings,with_worker=args.with_worker),host=args.host,port=settings.port)
        return
    if args.command in {"worker","broker-paper"}:
        for name in (signal.SIGINT,signal.SIGTERM):
            signal.signal(name,lambda *_:stop.set())
        if args.command=="worker":
            _worker(settings,stop)
            return
    services = Services(settings)
    services.db.open()
    try:
        if args.command=="broker-paper":
            from .portfolio.broker_daemon import run_paper_broker
            result = run_paper_broker(services.db,stop,state=args.state,contracts_file=args.contracts,
                calendar_name=args.calendar,port=args.port,client_id=args.client_id,allow_orders=args.submit,once=args.once)
            if result:
                print(json.dumps(result))
                if result["status"].endswith("BLOCKED"):
                    raise SystemExit(1)
        elif args.command=="migrate":
            print(json.dumps(migrate(services.db,Path(args.root)),default=str,ensure_ascii=False,indent=2))
        elif args.command=="market-sync":
            print(json.dumps(services.universe.sync_depth(args.pages),default=str,ensure_ascii=False,indent=2))
        elif args.command=="init":
            if (ROOT/".cache"/"manager"/"paper.sqlite").exists():
                raise SystemExit("Hay un libro anterior. Usa migrate para importarlo.")
            services.db.execute("""
                INSERT INTO paper_account(id,initial_cents,cash_cents,reserve_cents,write_authority,enabled,managed)
                VALUES(1,2500000,2500000,0,true,false,true)
                ON CONFLICT(id) DO NOTHING
            """)
            print("Esquema y cuenta disponibles.")
        elif args.command=="transfer-paper-authority":
            if args.local_persistence and (os.getenv("ALPHAS_DATABASE_URL") or not args.checkpoint):
                raise SystemExit("La persistencia local requiere el clúster local y un checkpoint validado.")
            if not settings.launch_authority:
                raise SystemExit("Configura ALPHAS_ENABLE_PAPER_WRITES=1 en la instancia elegida.")
            if args.checkpoint:
                if not args.revision:
                    raise SystemExit("Indica la revisión Git del checkpoint.")
                proven = activate_managed(services.db,args.checkpoint,args.revision)
                if args.local_persistence:
                    marker = ROOT/".runtime"/"paper-authority"
                    marker.parent.mkdir(parents=True,exist_ok=True)
                    marker.write_text(args.revision+"\n",encoding="ascii")
                print(json.dumps(proven,indent=2))
                return
            account = services.db.one("SELECT imported_from FROM paper_account WHERE id=1")
            if account and account["imported_from"]=="legacy-cloud-copy":
                raise SystemExit("El libro cloud requiere su checkpoint final y revisión Git.")
            updated = services.db.execute("""
                UPDATE paper_account SET write_authority=true, enabled=false, managed=true
                WHERE id=1 AND imported_from IS NOT NULL
            """)
            if updated!=1:
                raise SystemExit("Cuenta importada no encontrada.")
            print("Autoridad transferida. El gestor queda en pausa hasta activarlo.")
    finally:
        services.db.close()


def _worker(settings,stop):
    services = Services(settings)
    services.db.open()
    try:
        Worker(services).run(stop)
    finally:
        services.db.close()


def _quant_fit(settings,args):
    from .db import Database,Jsonb,now
    from .research.alphas import digest
    from .research.cross_section import MODEL_KEY,PENALTIES,VERSION,fit_cross_section
    from .research.pit_panel import build_pit_panel
    clock=now()
    packet=json.loads(args.dataset.read_text(encoding="utf-8"))
    rows,audit=build_pit_panel(packet,as_of=clock,horizon=args.horizon)
    protocol=dict(version=VERSION,data_id=audit["data_id"],horizon=args.horizon,threshold=args.threshold,penalties=PENALTIES)
    trial_id=digest(protocol)

    def train(count):
        return fit_cross_section(rows,as_of=clock,horizon=args.horizon,threshold=args.threshold,
            inputs_verified=audit["inputs_verified"],other_trials=count) | dict(data_audit=audit,input_kind="HISTORICAL_PIT",trial_id=trial_id)

    if args.publish:
        db=Database(settings)
        db.open()
        try:
            for penalty in PENALTIES:
                db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
                    (f"quant_trial:cross:{trial_id}:{penalty}",Jsonb(protocol|dict(penalty=penalty,registered_at=clock.isoformat()))))
            count=db.one("SELECT count(*) AS n FROM app_config WHERE key LIKE 'quant_trial:%%' OR key LIKE 'quant_method_trial:%%' OR key LIKE 'alpha_formula_trial:%%'")["n"]
            result=train(max(0,count-len(PENALTIES)))
            with db.transaction() as conn:
                conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
                    ("quant_cross_section:archive:"+trial_id,Jsonb(result)))
                conn.execute("""INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE
                    SET value=excluded.value,updated_at=now() WHERE app_config.value->>'fitted_at' <= excluded.value->>'fitted_at'""",
                    (MODEL_KEY,Jsonb(result)))
        finally:
            db.close()
    else:
        result=train(0)
    output=json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)
    if args.output:
        args.output.write_text(output+"\n",encoding="utf-8")
    else:
        print(output)


if __name__=="__main__":
    main()
