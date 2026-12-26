"""Shared fixtures for the HomeHoard integration tests.

Runs under `pytest-homeassistant-custom-component` (a real Home Assistant test
environment). This is NOT part of the backend pytest suite — it needs Home
Assistant (Python 3.13+) and runs in its own CI job.
"""
import os
import sys

import habluetooth.util
import pytest

# Put the repo root on sys.path so `from custom_components.homehoard…` resolves
# when pytest is pointed straight at this nested tests directory (conftest.py →
# tests → homehoard → custom_components → repo root).
sys.path.insert(
    0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
)

# The harness's autouse Bluetooth fixture patches habluetooth.util.recover_adapter,
# which habluetooth 10 removed; without the name every test errors in setup.
# Remove once the pinned harness stops patching it.
if not hasattr(habluetooth.util, "recover_adapter"):
    habluetooth.util.recover_adapter = None


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load the custom `homehoard` component in every test."""
    yield
