import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fake import FakeDesktop


@pytest.fixture
def desktop():
    return FakeDesktop()
