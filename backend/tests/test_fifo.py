from app.services.fifo import Lot, SaleUnits, allocate, distribute_extra
from app.services.stock import forecast


def test_fifo_consumes_oldest_first():
    lots = [Lot(1, 2, 100), Lot(2, 5, 150)]
    sales = [SaleUnits(10, 1, 0), SaleUnits(11, 2, 0), SaleUnits(12, 1, 0)]
    costs, left = allocate(lots, sales)
    assert costs[10].cogs == 100
    assert costs[11].cogs == 100 + 150  # граница партий
    assert costs[12].cogs == 150
    assert left == {1: 0, 2: 3}
    assert not any(c.estimated for c in costs.values())


def test_fifo_exhausted_uses_last_cost_and_flags():
    costs, left = allocate([Lot(1, 1, 100)], [SaleUnits(1, 3, 0)])
    assert costs[1].cogs == 100 + 2 * 100
    assert costs[1].estimated
    assert left == {1: 0}


def test_fifo_no_lots():
    costs, left = allocate([], [SaleUnits(1, 2, 0), SaleUnits(2, 0, 0)])
    assert costs[1].cogs is None and costs[2].cogs == 0
    assert left == {}


def test_returns_go_back_to_stock():
    _, left = allocate([Lot(1, 5, 100)], [SaleUnits(1, 3, 1)])
    assert left == {1: 3}


def test_distribute_extra():
    assert distribute_extra(1000, [3, 2]) == 200
    assert distribute_extra(1000, []) == 0


def test_forecast():
    assert forecast(10, 1.0, 25, 7)["state"] == "reorder"
    f = forecast(100, 1.0, 25, 7)
    assert f["state"] == "ok" and f["days_left"] == 100
    assert forecast(0, 1.0, 25, 7)["state"] == "out"
    assert forecast(5, 0, 25, 7)["state"] == "no_sales"
    assert forecast(10, 1.0, 25, 7)["reorder_qty"] == 62 - 10
