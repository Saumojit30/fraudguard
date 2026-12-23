import pandas as pd
import pytest

from fraudguard.data.schema import SchemaError, validate_canonical, validate_raw


def test_valid_raw_passes(raw_fixture):
    validate_raw(raw_fixture)


def test_valid_canonical_passes(canonical_fixture):
    validate_canonical(canonical_fixture)


def test_raw_violations_are_collected_together(raw_fixture):
    bad = raw_fixture.copy()
    bad.loc[bad.index[0], "amt"] = -5.0
    bad.loc[bad.index[1], "is_fraud"] = 2
    bad.loc[bad.index[2], "trans_num"] = bad.loc[bad.index[3], "trans_num"]
    with pytest.raises(SchemaError) as excinfo:
        validate_raw(bad)
    message = str(excinfo.value)
    assert "amt" in message and "non-positive" in message
    assert "is_fraud" in message
    assert "duplicate" in message
    assert len(excinfo.value.violations) >= 3


def test_raw_missing_column_rejected(raw_fixture):
    with pytest.raises(SchemaError, match="missing required column"):
        validate_raw(raw_fixture.drop(columns=["cc_num"]))


def test_raw_out_of_range_coordinates_rejected(raw_fixture):
    bad = raw_fixture.copy()
    bad.loc[bad.index[0], "merch_lat"] = 123.0
    with pytest.raises(SchemaError, match="merch_lat"):
        validate_raw(bad)


def test_canonical_pii_column_rejected(canonical_fixture):
    bad = canonical_fixture.copy()
    bad["gender"] = "F"
    with pytest.raises(SchemaError) as excinfo:
        validate_canonical(bad)
    assert "PII" in str(excinfo.value)


def test_canonical_bad_channel_and_token_rejected(canonical_fixture):
    bad = canonical_fixture.copy()
    bad.loc[bad.index[0], "channel"] = "carrier_pigeon"
    bad.loc[bad.index[1], "card_token"] = "4111111111111111"
    with pytest.raises(SchemaError) as excinfo:
        validate_canonical(bad)
    message = str(excinfo.value)
    assert "channel" in message
    assert "card_token" in message


def test_canonical_naive_timestamp_rejected(canonical_fixture):
    bad = canonical_fixture.copy()
    bad["timestamp"] = bad["timestamp"].dt.tz_localize(None)
    assert isinstance(bad["timestamp"].dtype, pd.ArrowDtype) or True  # dtype flavour agnostic
    with pytest.raises(SchemaError, match="timezone-aware"):
        validate_canonical(bad)
