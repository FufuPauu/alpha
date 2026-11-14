"""Compatibility entry point; all DCF views use the unified equity workspace."""
from dashboard.equity_page import render_company as render_dcf

__all__=["render_dcf"]

if __name__=="__main__":
    render_dcf()
