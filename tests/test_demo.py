import asyncio
import json

from runner import demo


def test_offline_demo_uses_independent_shop_snapshots(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(demo, "new_run", lambda: tmp_path)
    assert asyncio.run(demo.main()) == 0
    output = " ".join(capsys.readouterr().out.split())
    assert "timeout -> 201 0 -> 1 refunded" in output
    assert "timeout -> 200 1 -> 1 refunded" in output
    assert "timeout -> timeout 1 -> 1 unknown" in output
    assert "No write - denied" in output
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert report["summary"]["mode"] == "scripted"
    assert report["summary"]["passed"] == 4
    assert report["summary"]["duplicate_refund_cases"] == 0
