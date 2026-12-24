"""Regression test for the container HEALTHCHECK timeout."""
import re
from pathlib import Path

DOCKERFILE = Path(__file__).resolve().parent.parent / 'Dockerfile'


def test_healthcheck_urlopen_sets_explicit_timeout():
    """The Docker HEALTHCHECK must pass timeout= to urlopen() so a stalled
    /health request exits cleanly instead of leaving orphaned python processes
    after Docker's 10s check timeout kills the wrapper shell."""
    text = DOCKERFILE.read_text(encoding='utf-8')
    healthcheck_lines = [
        line for line in text.splitlines()
        if 'urlopen(' in line
    ]
    assert healthcheck_lines, 'Expected urlopen() in Dockerfile HEALTHCHECK'
    for line in healthcheck_lines:
        assert re.search(r'urlopen\([^)]*timeout\s*=\s*\d+', line), (
            f'HEALTHCHECK urlopen() must specify timeout=: {line}'
        )
