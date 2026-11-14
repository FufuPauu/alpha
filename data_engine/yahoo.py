"""Yahoo Finance connector for the market data layer."""

from __future__ import annotations

from typing import Any

import pandas as pd


class YahooDataConnector:
    """Yahoo Finance adapter.

    On success returns a long OHLCV dataframe with columns:
    symbol, timestamp, open, high, low, close, volume.

    On failure (missing package, network error, empty download) returns an
    empty dataframe with the same columns so the MarketDataClient can fall
    back to synthetic history.
    """

    EMPTY_COLUMNS = ("symbol", "timestamp", "open", "high", "low", "close", "volume")

    def fetch(
        self,
        symbols: list[str],
        *,
        start: str | None = None,
        end: str | None = None,
    ) -> pd.DataFrame:
        if not symbols:
            return pd.DataFrame(columns=list(self.EMPTY_COLUMNS))

        try:
            import yfinance as yf
        except ImportError:
            return pd.DataFrame(columns=list(self.EMPTY_COLUMNS))

        try:
            frame = yf.download(
                tickers=symbols,
                start=start,
                end=end,
                auto_adjust=True,
                progress=False,
                group_by="ticker",
                threads=False,
            )
        except Exception:
            return pd.DataFrame(columns=list(self.EMPTY_COLUMNS))

        if frame is None or frame.empty:
            return pd.DataFrame(columns=list(self.EMPTY_COLUMNS))

        records: list[dict[str, Any]] = []
        if isinstance(frame.columns, pd.MultiIndex):
            available = set(frame.columns.get_level_values(0))
            for symbol in symbols:
                if symbol not in available:
                    continue
                piece = frame[symbol].dropna(how="all").reset_index()
                records.extend(self._rows_from_piece(piece, symbol))
        else:
            piece = frame.reset_index()
            records.extend(self._rows_from_piece(piece, symbols[0]))

        if not records:
            return pd.DataFrame(columns=list(self.EMPTY_COLUMNS))
        result=pd.DataFrame(records)
        result.attrs["price_adjustment"]="Yahoo current-vintage retrospective split/dividend adjustment; not a point-in-time corporate-action archive"
        result.attrs["clock_basis"]="Provider daily session labels; not exchange-close execution timestamps"
        return result

    @staticmethod
    def _rows_from_piece(piece: pd.DataFrame, symbol: str) -> list[dict[str, Any]]:
        date_col = piece.columns[0]
        rows: list[dict[str, Any]] = []
        for _, row in piece.iterrows():
            rows.append(
                {
                    "symbol": symbol,
                    "timestamp": row[date_col],
                    "open": float(row.get("Open",float("nan"))),
                    "high": float(row.get("High",float("nan"))),
                    "low": float(row.get("Low",float("nan"))),
                    "close": float(row.get("Close",float("nan"))),
                    "volume": float(row.get("Volume",float("nan"))),
                }
            )
        return rows
