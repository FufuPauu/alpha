from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from finding_alphas.db import Jsonb
from finding_alphas.research.outcomes import DEFAULT_BENCHMARK
from test_rebuild_integration import services


def test_performance_compares_cash_and_uses_only_complete_adjacent_sessions(services,monkeypatch):
    from finding_alphas.api import app

    client,service = services
    stamp = datetime(2026,12,1,16,tzinfo=timezone.utc)
    monkeypatch.setattr(app,"now",lambda:stamp)
    assert client.get("/api/portfolio/performance").json()["status"]=="NO_COMPLETE_VALUATIONS"
    days = [stamp-timedelta(days=i) for i in range(12,0,-1) if (stamp-timedelta(days=i)).weekday()<5]
    navs = [100000,101000,None,103000,102000,99000,101500,102000]
    assert len(days)==len(navs)
    service.db.execute("INSERT INTO paper_account VALUES(1,100000,97000,500,true,true,NULL,true)")
    for i,(day,nav) in enumerate(zip(days,navs)):
        doc = dict(complete=nav is not None,net_nav_cents=nav,initial_cents=100000,
                   cash_cents=40000-i*500,reserved_cents=500,observed_holdings_cents=60000+i*600)
        service.db.execute("INSERT INTO paper_nav VALUES(%s,%s)",(day,Jsonb(doc)))
    service.db.execute("INSERT INTO paper_nav VALUES(%s,%s)",(days[-1]+timedelta(minutes=1),
                       Jsonb(dict(complete=False,net_nav_cents=200000))))
    service.db.execute("INSERT INTO paper_nav VALUES(%s,%s)",(stamp,Jsonb(dict(complete=True,net_nav_cents=900000))))
    service.db.execute("INSERT INTO evaluation_capture VALUES('cal',%s,%s,%s)",(DEFAULT_BENCHMARK,stamp,
                       Jsonb(dict(base_currency="EUR",prices={str(day.date()):100+i for i,day in enumerate(days)}))))
    service.db.execute("INSERT INTO paper_event VALUES('buy',%s,'BUY','ABC',35000,%s)",
                       (days[3],Jsonb(dict(fees_cents=150))))

    response = client.get("/api/portfolio/performance?days=30")
    assert response.status_code==200
    report = response.json()
    changes = [b/a-1 for a,b in zip(navs,navs[1:]) if a is not None and b is not None]
    assert report["basis"]["intervals"]==len(changes)==5
    assert report["metrics"]["volatility"]==pytest.approx(np.std(changes,ddof=1)*np.sqrt(252))
    assert report["metrics"]["max_drawdown"]==pytest.approx(99000/103000-1)
    assert report["metrics"]["excess_cash_cents"]==2000 and report["metrics"]["sharpe_zero"] is None
    assert [point["cash_reference_cents"] for point in report["points"]]==[100000]*7
    assert report["points"][-1]["available_cash_cents"]==36000
    assert report["points"][-1]["cash_cents"]==36500 and report["points"][-1]["total_value_cents"]==100700
    assert report["current"]["cash_cents"]==report["current"]["total_value_cents"]==97000
    assert report["current"]["available_cash_cents"]==96500
    benchmark = report["benchmark"]
    assert benchmark["observations"]==7 and benchmark["points"][0]["portfolio_index"]==100
    assert benchmark["points"][-1]["benchmark_index"]==107
    assert benchmark["portfolio_return"]==pytest.approx(.007)
    assert benchmark["excess_return"]==pytest.approx(-.063)
    assert str(days[2].date()) not in {point["date"] for point in benchmark["points"]}
    assert report["activity"]["buys"]==1 and report["activity"]["fees_cents"]==150

    service.db.execute("INSERT INTO paper_event VALUES('funding',%s,'DEPOSIT','ABC',50000,'{}')",(days[4],))
    changed = client.get("/api/portfolio/performance").json()
    assert changed["status"]=="EXTERNAL_FLOWS" and changed["metrics"]["net_return"] is None
    assert changed["metrics"]["volatility"] is None and changed["points"][-1]["cash_reference_cents"] is None
    assert changed["benchmark"]["status"]=="EXTERNAL_FLOWS" and changed["benchmark"]["points"]==[]
