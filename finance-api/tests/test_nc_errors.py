"""ISS-0420: an NC connection failure reads as a sentence on screen; only a
System Admin also sees the driver text. Other errors are untouched."""
from app.services.nc_errors import NC_UNREACHABLE, is_unreachable, shown_error

RAW = ("DPY-6005: cannot connect to database (CONNECTION_ID=abc). "
       "[Errno 111] Connection refused")


def test_connection_failures_are_recognised():
    assert is_unreachable(RAW)
    assert is_unreachable("ORA-12170: TNS:Connect timeout occurred")
    assert is_unreachable("timed out")
    assert not is_unreachable("ORA-00942: table or view does not exist")
    assert not is_unreachable("abandoned")
    assert not is_unreachable(None)


def test_others_see_only_the_sentence():
    assert shown_error(RAW, {"role": "finance_manager"}) == NC_UNREACHABLE
    assert shown_error(RAW) == NC_UNREACHABLE


def test_system_admin_also_sees_the_details():
    got = shown_error(RAW, {"role": "system_admin"})
    assert got.startswith(NC_UNREACHABLE) and RAW in got


def test_other_errors_are_left_alone():
    assert shown_error("abandoned", {"role": "finance_manager"}) == "abandoned"
    assert shown_error(None) is None
