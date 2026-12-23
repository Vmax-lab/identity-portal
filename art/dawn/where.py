"""Where things are. Big in-between files go into work/, which git ignores; what the site serves goes into dist/."""
from pathlib import Path
import numba
HERE = Path(__file__).resolve().parent
WORK, DIST = HERE / 'work', HERE.parents[1] / 'dist'
DAWN, PLACES = DIST / 'dawn', DIST / 'places'
WORK.mkdir(exist_ok=True)
numba.set_num_threads(2)
