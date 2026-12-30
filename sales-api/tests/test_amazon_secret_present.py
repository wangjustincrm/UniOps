"""The page's "secret present" for Amazon: its secret name is the prefix of three server variables (user 2026-12-17:
the Amazon connections showed "secret missing" though the three variables were set)."""
from app.domain.connections import secret_variables


def test_amazon_secret_name_is_a_prefix_of_three_variables():
    want = ("SALES_SECRET_AMAZON_CLIENT_ID", "SALES_SECRET_AMAZON_CLIENT_SECRET", "SALES_SECRET_AMAZON_REFRESH_TOKEN")
    assert secret_variables("AMAZON", "SALES_SECRET_AMAZON") == want
    assert secret_variables("AMAZON_SETTLEMENT", " SALES_SECRET_AMAZON ") == want


def test_other_kinds_name_one_variable_and_no_name_names_none():
    assert secret_variables("SHOPIFY", "SALES_SECRET_SHOPIFY") == ("SALES_SECRET_SHOPIFY",)
    assert secret_variables("SFTP", "X") == ("X",)
    assert secret_variables("AMAZON", None) == ()
    assert secret_variables("AMAZON", "  ") == ()
