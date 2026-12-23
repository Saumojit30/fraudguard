import pandas as pd
import pytest

from fraudguard.data.synthetic import make_fixture


@pytest.fixture(scope="session")
def canonical_fixture() -> pd.DataFrame:
    return make_fixture(seed=42)


@pytest.fixture(scope="session")
def raw_fixture() -> pd.DataFrame:
    return make_fixture(seed=42, raw=True)
