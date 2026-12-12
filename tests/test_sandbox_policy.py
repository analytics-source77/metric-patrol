"""Tests for Metric Patrol's pre-flight AST sandbox policy validator."""

from __future__ import annotations

import pytest

from agents.sandbox.policy import SandboxPolicyError, validate_sandbox_code


def test_allows_clean_pandas_and_numpy_code() -> None:
    code = """
import numpy as np
import pandas as pd
from scipy import stats

df = pd.DataFrame({
    "spend_usd": [12000.0, 14500.0, 19800.0],
    "new_customers": [210, 230, 225],
})
df["blended_cac"] = np.where(df["new_customers"] > 0, df["spend_usd"] / df["new_customers"], 0.0)
z_scores = stats.zscore(df["blended_cac"])
print(round(float(z_scores[-1]), 3))
"""
    validate_sandbox_code(code)


def test_allows_open_strictly_inside_workspace() -> None:
    code = """
import json

with open("/workspace/dwh_snapshot.json", "r", encoding="utf-8") as fh:
    payload = json.load(fh)
print(len(payload))
"""
    validate_sandbox_code(code)


@pytest.mark.parametrize(
    "malicious_code",
    [
        "import os\nprint(os.environ)",
        "from os import path\nprint(path.exists('/etc/passwd'))",
        "import socket\ns = socket.socket()",
        "import subprocess\nsubprocess.run(['id'])",
        "import urllib.request\nurllib.request.urlopen('https://example.com')",
        "import requests\nrequests.get('https://example.com')",
        "import http.client\nhttp.client.HTTPSConnection('example.com')",
        "import sys\nprint(sys.modules)",
        "result = eval('1 + 1')",
        "exec('x = 1')",
        "mod = __import__('os')",
        "open('/etc/passwd', 'r')",
        "open('/workspace/../etc/passwd', 'r')",
        "open('relative_file.txt', 'r')",
        "x = ().__class__.__bases__[0].__subclasses__()",
    ],
)
def test_blocks_dangerous_imports_calls_and_paths(malicious_code: str) -> None:
    with pytest.raises(SandboxPolicyError):
        validate_sandbox_code(malicious_code)
