from app.engine.redact import preview_head_tail, preview_with_budget


def test_preview_with_budget_keeps_moderately_sized_results_complete():
    data = {"main": [{"records": [{"Id": f"id_{i}"} for i in range(50)]}]}
    out = preview_with_budget(data, max_bytes=100_000)
    assert len(out["main"][0]["records"]) == 50
    assert all(not record.get("_truncated") for record in out["main"][0]["records"])


def test_preview_head_tail_keeps_first_five_and_last_three():
    out = preview_head_tail(list(range(100)))
    assert out[:5] == [0, 1, 2, 3, 4]
    assert out[5]["_truncated"] is True
    assert out[5]["_total_count"] == 100
    assert out[5]["_omitted"] == 92
    assert out[-3:] == [97, 98, 99]


def test_preview_with_budget_falls_back_when_payload_is_large():
    data = {"records": [{"value": "x" * 1000} for _ in range(1000)]}
    out = preview_with_budget(data, max_bytes=10_000)
    records = out["records"]
    assert len(records) == 9
    assert records[5]["_truncated"] is True
    assert records[5]["_total_count"] == 1000
