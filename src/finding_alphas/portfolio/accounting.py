"""Reconcile the current paper balance against its recorded cash movements."""


# The SQLite import stored gross trade amounts. Native events store the
# total debit for buys and the net credit for sells.
TRADE_CASH_SQL = """CASE
    WHEN payload ? 'price_eur_exact' AND kind='BUY'
        THEN amount_cents+coalesce((payload->>'fees_cents')::bigint,0)
    WHEN payload ? 'price_eur_exact' AND kind='SELL'
        THEN amount_cents-coalesce((payload->>'fees_cents')::bigint,0)
    WHEN kind IN ('BUY','SELL','DIVIDEND') THEN amount_cents END"""


def ledger_balances(conn, account, nav):
    row = conn.execute(f"""
        WITH movements AS (
            SELECT kind,{TRADE_CASH_SQL} AS cash,
                   (payload->>'realized_pnl_cents')::bigint AS pnl,
                   (payload->>'fees_cents')::bigint AS fees
            FROM paper_event WHERE kind IN ('BUY','SELL','DIVIDEND')
        )
        SELECT coalesce(sum(cash) FILTER (WHERE kind='BUY'),0) AS buy_debits_cents,
               coalesce(sum(cash) FILTER (WHERE kind='SELL'),0) AS sell_credits_cents,
               coalesce(sum(cash) FILTER (WHERE kind='DIVIDEND'),0) AS paid_dividends_cents,
               coalesce(sum(fees),0) AS recorded_fees_cents,
               coalesce(sum(pnl) FILTER (WHERE kind='SELL' AND pnl>0),0) AS realized_gains_cents,
               coalesce(sum(pnl) FILTER (WHERE kind='SELL' AND pnl<0),0) AS realized_losses_cents,
               count(*) FILTER (WHERE kind='SELL' AND pnl IS NULL) AS sales_without_pnl,
               count(*) FILTER (WHERE cash IS NULL) AS movements_without_cash
        FROM movements
    """).fetchone()
    result = {key:int(value) for key,value in row.items()}
    expected_cash = (account["initial_cents"]-result["buy_debits_cents"]
                     +result["sell_credits_cents"]+result["paid_dividends_cents"])
    result["cash_difference_cents"] = (account["cash_cents"]-expected_cash
                                       if not result["movements_without_cash"] else None)
    realized = (result["realized_gains_cents"]+result["realized_losses_cents"]
                if not result["sales_without_pnl"] else None)
    unrealized = nav["unrealized_cents"]
    net = nav["net_result_cents"]
    result["pnl_difference_cents"] = (net-(realized+unrealized+result["paid_dividends_cents"]
                                           +nav["dividend_receivables_cents"]-account["reserve_cents"])
                                      if None not in (net,realized,unrealized) else None)
    return realized,result
