from experiments.live_attacks import two_factor_takeover


def test_two_factor_takeover_is_blocked():
    result = two_factor_takeover()
    assert result["status"] == "BLOCKED"
    assert result["details"]["logged_in_as"] is None
