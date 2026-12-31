import pytest

from kite_cli_trader import app
from kite_cli_trader.core import config


def test_edit_save_and_keep_comments():
    config.save({"max_trades": 1, "daily_loss_on": True})
    assert config.load()["max_trades"] == 1 and config.load()["daily_loss_on"]
    assert "# filled trades per day" in open("config.yaml", encoding="utf-8").read()


@pytest.mark.parametrize("line", ["max_trade: 1", "max_trades: many", "daily_loss_on: 1",
                                  "max_trades: 1\nmax_trades: 9", "safe_zone_percent: -1"])
def test_wrong_rules_are_refused(line):
    open("config.yaml", "w").write(line)
    with pytest.raises(ValueError):
        config.load()


def test_old_settings_are_copied_and_unquoted_time_works():
    open("auto_settings.json", "w").write('{"max_trades": 2}')
    assert config.load()["max_trades"] == 2
    open("config.yaml", "w").write("last_entry: 14:30")
    assert config.load()["last_entry"] == "14:30"


def test_missing_file_is_created_once_and_never_overwritten(capsys):
    app.apply_rules()
    assert "was created" in capsys.readouterr().out
    config.save({"max_trades": 1})
    app.apply_rules()
    assert config.load()["max_trades"] == 1
    assert "was created" not in capsys.readouterr().out
