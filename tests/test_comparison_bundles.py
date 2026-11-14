"""Every independent pair/triple must export reproducible observed data."""
import csv
from io import BytesIO, StringIO
from itertools import combinations
import json
from pathlib import Path, PurePosixPath
import re
from zipfile import ZipFile
import xml.etree.ElementTree as ET

import numpy as np
import pytest

from financial_core.matrix_analytics import evaluate_matrix
from reports.comparison_bundle import build_comparison_bundle, observation_matrix
from tests.test_terminal_quant import histories


@pytest.fixture(scope="module")
def four_asset_matrix():
    data={key:rows[-129:] for key,rows in histories().items()}
    a=np.array([p["close"] for p in data["AAA"]])
    b=np.array([p["close"] for p in data["BBB"]])
    rng=np.random.default_rng(876)
    changes=.6*np.diff(np.log(a))+.4*np.diff(np.log(b))+rng.normal(0,.006,len(a)-1)
    d=np.r_[100.,100*np.exp(np.cumsum(changes))]
    data["DDD"]=[dict(date=p["date"],close=float(value)) for p,value in zip(data["AAA"],d)]
    result=evaluate_matrix(data,currencies={key:"USD" for key in data},days=128)
    assert result["observations"]==128
    return result


@pytest.fixture(scope="module")
def bundles(four_asset_matrix):
    return {dimension:build_comparison_bundle(four_asset_matrix,dimension) for dimension in (2,3)}


@pytest.mark.parametrize("dimension,expected",[(2,6),(3,4)])
def test_all_pairs_and_triples_are_unique_complete_and_portable(four_asset_matrix,bundles,dimension,expected):
    dates,returns=observation_matrix(four_asset_matrix)
    with ZipFile(BytesIO(bundles[dimension])) as archive:
        assert archive.testzip() is None
        names=archive.namelist()
        assert len(names)==len(set(names))
        assert len(names)==expected*3+3  # HTML/GGB/CSV plus vendor JS, manifest, README.
        assert "plotly.min.js" in names and len(archive.read("plotly.min.js"))>100000
        manifest=json.loads(archive.read("manifest.json"))
        assert manifest["dimension"]==dimension and manifest["count"]==expected
        assert manifest["parent_tickers"]==four_asset_matrix["tickers"]
        rows=manifest["comparisons"]
        assert len(rows)==expected
        actual={tuple(row["indices"]) for row in rows}
        assert actual==set(combinations(range(4),dimension))
        assert len({tuple(row["tickers"]) for row in rows})==expected
        if dimension==3:
            assert (0,2,3) in actual  # A,C,D is easily omitted by adjacent-trio loops.
        for row in rows:
            indices=row["indices"]
            tickers=[four_asset_matrix["tickers"][i] for i in indices]
            assert row["tickers"]==tickers
            for key in ("html","geogebra","csv"):
                path=PurePosixPath(row[key])
                assert not path.is_absolute() and ".." not in path.parts
                assert all(not re.search(r'[<>:"\\|?*]',part) for part in path.parts)
                assert row[key] in names
            html=archive.read(row["html"]).decode("utf-8")
            assert '../plotly.min.js' in html
            assert "cdn.plot.ly" not in html
            assert all(ticker in html for ticker in tickers)
            table=list(csv.reader(StringIO(archive.read(row["csv"]).decode("utf-8"))))
            assert table[0]==["date"]+tickers
            assert len(table)==129
            assert [record[0] for record in table[1:]]==dates
            raw=np.asarray([[float(v) for v in record[1:]] for record in table[1:]])
            assert np.allclose(raw,returns[:,indices],rtol=1e-13,atol=1e-15)
            with ZipFile(BytesIO(archive.read(row["geogebra"]))) as ggb:
                assert ggb.testzip() is None
                meta=json.loads(ggb.read("FindingAlphas_provenance.json"))
                assert meta["tickers"]==tickers
                assert meta["parent_tickers"]==four_asset_matrix["tickers"]
                assert meta["dimension"]==dimension
                assert meta["observations"]==128
                assert meta["centered_observations"] is True
                assert meta["total_points"]==meta["displayed_points"]==128
                assert np.allclose(np.asarray(meta["covariance_daily"]),np.asarray(four_asset_matrix["covariance"])[np.ix_(indices,indices)]/252)
                root=ET.fromstring(ggb.read("geogebra.xml"))
                cloud=root.find("construction/expression[@label='observaciones']")
                assert cloud is not None and cloud.get("type")=="list"
                # The stored cloud is percent-scaled and centered; the CSV keeps
                # raw decimal returns so analysts can independently recalculate.
                points=np.asarray([[float(x) for x in point.split(",")] for point in re.findall(r"\(([^()]+)\)",cloud.get("exp"))])
                centered=(raw-raw.mean(axis=0))*100
                assert points.shape==(128,dimension)
                assert np.allclose(points,centered,rtol=1e-10,atol=1e-10)


def test_geo_point_cloud_files_conform_to_vendor_schema_when_cached(bundles):
    etree=pytest.importorskip("lxml.etree")
    folder=Path(__file__).resolve().parents[1]/".cache"/"geogebra-schema"
    if not (folder/"ggb.xsd").exists():pytest.skip("Vendor XSD not locally cached; no network in tests")
    schema=etree.XMLSchema(etree.parse(str(folder/"ggb.xsd")))
    count=0
    for content in bundles.values():
        with ZipFile(BytesIO(content)) as archive:
            for name in archive.namelist():
                if not name.endswith(".ggb"):continue
                with ZipFile(BytesIO(archive.read(name))) as ggb:
                    document=etree.fromstring(ggb.read("geogebra.xml"))
                    assert schema.validate(document),(name,str(schema.error_log))
                    count+=1
    assert count==10
