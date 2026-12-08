from bet_app.apps.matches.yellow_card_regimes import evaluate_regimes


def test_regimes_accept_quiet_period_even_after_minute_60_cards():
    history = [(47, (0, 0)), (57, (0, 0)), (60, (1, 1))]
    result = evaluate_regimes(63, (2, 1), history, {})
    assert result["V2"]["lookback_minute"] == history[1][0]
    assert result["V3"]["lookback_minute"] == history[1][0]
    assert set(result["V3"]["probabilities"]) == {"4", "5"}
    assert result["V3"]["low_history"]


def test_recent_provider_correction_blocks_both_regimes():
    history = [(46, (0, 0)), (53, (2, 0)), (56, (1, 1))]
    result = evaluate_regimes(60, (2, 2), history, {})
    assert result == {"V2": "NON_MONOTONIC", "V3": "NON_MONOTONIC"}
