"""Run the offline WebView interaction tests wherever Node is available."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_mobile_callbacks():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js required for WebView tests")
    script = Path(__file__).with_name("hub_mobile.cjs")
    page = script.parents[1] / "apps/android-companion/assets/ui/pc.html"
    subprocess.run([node, str(script), str(page)], check=True, timeout=10)
