from app.services.runtime_settings import DEFAULT_SETTINGS


def test_default_cash_and_stars_payout_policy_matches_customer_request():
    assert DEFAULT_SETTINGS["cash_payout_enabled"] == "1"
    assert DEFAULT_SETTINGS["stars_payout_enabled"] == "1"
    assert DEFAULT_SETTINGS["stars_min_referrals"] == "20"
    assert DEFAULT_SETTINGS["stars_per_withdrawal"] == "100"
