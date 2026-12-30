"""Offline tests for funding_carry_v2's paper accounting.

No test touches the network: _get is replaced with a function that fails, and
every venue's history is supplied by hand. The point is to pin the ledger rules
the docstring promises: forward-only accrual, honest costs on every open, close
and switch, an acting stand-down, and hysteresis that stops it from churning.
"""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
H = 8 * 3600 * 1000  # one 8h funding period in ms
T0 = 1_760_000_000_000


@pytest.fixture
def fc(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("funding_carry_v2", ROOT / "funding_carry_v2.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "STATE_PATH", str(tmp_path / "state.json"))

    def offline(url):
        raise AssertionError(f"test tried to reach the network: {url}")

    monkeypatch.setattr(module, "_get", offline)
    return module


def rows(rates, start=T0):
    return [{"t": start + i * H, "f": f} for i, f in enumerate(rates)]


def scan(fc, **venues):
    """venue=list of rows (or None for a venue that is down)."""
    out = {}
    for v in fc.VENUES:
        r = venues.get(v)
        if r is None:
            out[v] = {"rows": [], "ann3": None, "err": "down"}
        else:
            out[v] = {"rows": r, "ann3": fc.trailing_ann(r, 3)}
    return out


def open_leg(fc, venue="binance", latest_t=T0):
    return fc._new_leg(venue, latest_t, 50_000.0)


def test_opening_charges_both_legs_and_collects_nothing(fc):
    leg = open_leg(fc)
    assert leg["periods"] == []
    assert leg["costs_usd"] == pytest.approx(fc.NOTIONAL * fc.COST_OPEN)


def test_accrual_is_forward_only_and_priced_on_notional(fc):
    history = rows([0.0001] * 6)
    leg = open_leg(fc, latest_t=history[2]["t"])  # opened at the third print
    fc.leg_cycle("BTC", leg, scan(fc, binance=history, bybit=history, okx=history))
    assert [p["t"] for p in leg["periods"]] == [r["t"] for r in history[3:]]
    assert leg["periods"][0]["carry_usd"] == pytest.approx(0.0001 * fc.NOTIONAL)
    # A second cycle with no new prints adds nothing.
    fc.leg_cycle("BTC", leg, scan(fc, binance=history, bybit=history, okx=history))
    assert len(leg["periods"]) == 3


def test_negative_trailing_funding_stands_down_and_pays_the_close(fc):
    history = rows([-0.0001] * 10)
    leg = open_leg(fc, latest_t=history[0]["t"])
    fc.leg_cycle("BTC", leg, scan(fc, binance=history, bybit=history, okx=history))
    assert leg["status"] == "standdown"
    assert leg["costs_usd"] == pytest.approx(2 * fc.NOTIONAL * fc.COST_OPEN)
    assert leg["events"][-1]["ev"] == "standdown-close"


def test_fewer_than_nine_prints_never_stand_down(fc):
    history = rows([-0.0001] * 8)
    leg = open_leg(fc, latest_t=history[0]["t"] - H)
    fc.leg_cycle("BTC", leg, scan(fc, binance=history, bybit=history, okx=history))
    assert leg["status"] == "active"


def test_re_entry_needs_funding_above_the_hysteresis_floor(fc):
    leg = open_leg(fc)
    leg["status"] = "standdown"
    weak = rows([0.00001] * 5)  # ~1.1%/yr, below the 3%/yr floor
    fc.leg_cycle("BTC", leg, scan(fc, binance=weak, bybit=weak, okx=weak))
    assert leg["status"] == "standdown"
    strong = rows([0.0001] * 5)  # ~11%/yr
    fc.leg_cycle("BTC", leg, scan(fc, binance=weak, bybit=strong, okx=weak))
    assert leg["status"] == "active" and leg["venue"] == "bybit"
    assert leg["last_collected_t"] == strong[-1]["t"], "re-entry must not back-collect"


def test_a_fresh_re_entry_is_not_stood_down_by_pre_stand_down_prints(fc):
    """Hysteresis: the prints that caused the stand-down must not cause the next one.

    Without this, a leg that re-enters on recovered funding is closed again on its
    first positive print, because the trailing window is still full of the old
    negative prints. Each round trip pays open and close, which is pure fee bleed.
    """
    bad = rows([-0.0001] * 9)
    leg = open_leg(fc, latest_t=bad[0]["t"] - H)
    fc.leg_cycle("BTC", leg, scan(fc, binance=bad, bybit=bad, okx=bad))
    assert leg["status"] == "standdown"

    recovered = rows([0.0001] * 3, start=bad[-1]["t"] + H)
    fc.leg_cycle("BTC", leg, scan(fc, binance=bad + recovered, bybit=bad, okx=bad))
    assert leg["status"] == "active"
    costs_after_reentry = leg["costs_usd"]

    one_more = recovered + rows([0.0001], start=recovered[-1]["t"] + H)
    fc.leg_cycle("BTC", leg, scan(fc, binance=bad + one_more, bybit=bad, okx=bad))
    assert leg["status"] == "active", "re-entered leg was closed by its pre-stand-down history"
    assert leg["costs_usd"] == costs_after_reentry


def test_switch_needs_a_gap_over_three_percent_and_is_charged(fc):
    base = rows([0.0001] * 5)        # ~11%/yr
    close = rows([0.000125] * 5)     # ~13.7%/yr: gap under 3%
    far = rows([0.0002] * 5)         # ~21.9%/yr: gap over 3%
    leg = open_leg(fc, latest_t=base[-1]["t"])
    opened_cost = leg["costs_usd"]
    fc.leg_cycle("BTC", leg, scan(fc, binance=base, bybit=close, okx=base))
    assert leg["venue"] == "binance" and leg["costs_usd"] == opened_cost
    fc.leg_cycle("BTC", leg, scan(fc, binance=base, bybit=close, okx=far))
    assert leg["venue"] == "okx"
    assert leg["costs_usd"] == pytest.approx(opened_cost + fc.NOTIONAL * fc.COST_SWITCH)


def test_a_switch_does_not_back_collect_the_new_venues_history(fc):
    base = rows([0.0001] * 5)
    far = rows([0.0003] * 5, start=T0 + 10 * H)  # newer prints on the new venue
    leg = open_leg(fc, latest_t=base[-1]["t"])
    fc.leg_cycle("BTC", leg, scan(fc, binance=base, okx=far))
    assert leg["venue"] == "okx"
    assert leg["periods"] == []
    assert leg["last_collected_t"] == far[-1]["t"]


def test_all_venues_down_changes_nothing_but_logs(fc):
    leg = open_leg(fc)
    before = dict(leg)
    fc.leg_cycle("BTC", leg, scan(fc))
    assert leg["status"] == before["status"] and leg["periods"] == []
    assert leg["errors"][-1]["msg"] == "all venues unreachable"


def test_first_run_opens_forward_only_and_writes_state(fc, monkeypatch, capsys):
    history = rows([0.0001] * 5)
    monkeypatch.setattr(fc, "venue_scan", lambda asset: scan(fc, binance=history, bybit=history, okx=history))
    monkeypatch.setattr(fc, "spot_price", lambda asset: 1.0)
    monkeypatch.setattr(fc, "basis_signal", lambda: None)
    monkeypatch.setattr(fc.sys, "argv", ["funding_carry_v2.py"])
    fc.main()
    state = fc._load_state()
    assert set(state["legs"]) == set(fc.ASSETS)
    for leg in state["legs"].values():
        assert leg["periods"] == []
        assert leg["last_collected_t"] == history[-1]["t"]
    assert "paper-only" in capsys.readouterr().out


DAY = 86_400_000


def _carried_leg(fc, status, collected_days):
    leg = open_leg(fc)
    leg["costs_usd"] = 0.0
    leg["periods"] = [{"t": T0 + DAY, "f": 0.0001, "carry_usd": 50.0}]
    leg["last_collected_t"] = T0 + collected_days * DAY
    leg["status"] = status
    return leg


def test_active_leg_annualises_to_last_print(fc):
    leg = _carried_leg(fc, "active", 36.5)
    s = fc.leg_summary(leg, now_ms=T0 + 100 * DAY)
    assert s["days"] == pytest.approx(36.5)
    assert s["ann_pct"] == pytest.approx(50.0 / fc.NOTIONAL * 10 * 100)


def test_stood_down_leg_counts_idle_days(fc):
    # Same $50 net, but the leg has sat in stand-down until day 365.
    leg = _carried_leg(fc, "standdown", 36.5)
    s = fc.leg_summary(leg, now_ms=T0 + 365 * DAY)
    assert s["days"] == pytest.approx(365)
    assert s["ann_pct"] == pytest.approx(50.0 / fc.NOTIONAL * 100)


def test_report_prints_the_calendar_rate(fc, capsys, monkeypatch):
    leg = _carried_leg(fc, "standdown", 36.5)
    monkeypatch.setattr(fc.time, "time", lambda: (T0 + 365 * DAY) / 1000)
    fc.report({"legs": {fc.ASSETS[0]: leg}})
    out = capsys.readouterr().out
    expected = 50.0 / fc.NOTIONAL * 100
    assert f"({expected:+.2f}%/yr)" in out
