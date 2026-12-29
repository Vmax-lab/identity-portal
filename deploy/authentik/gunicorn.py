"""Keep the pinned upstream hooks, loading Django only in the web worker.

The upstream configuration must be copied from the same pinned image to
/data/gunicorn-upstream.py before startup. Migrations run separately; otherwise
Gunicorn's master also loads Django and fork cleanup exceeds the memory cap.
"""
from pathlib import Path

_source = Path('/data/gunicorn-upstream.py')
exec(compile(_source.read_text(), str(_source), 'exec'), globals())
preload_app = False
