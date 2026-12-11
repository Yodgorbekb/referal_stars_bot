from app.services.referrals import new_referral_code


def test_referral_code_is_ten_alphanumeric_characters():
    code = new_referral_code()
    assert len(code) == 10
    assert code.isalnum()
