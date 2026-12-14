"""Home Assistant uses isolated configuration directories in integration tests."""

import pytest


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir):
    return hass_tmp_config_dir
