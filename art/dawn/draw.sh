#!/bin/sh
# Draws every picture of the site again, in the order they need each other. Nothing here runs on the server.
#   python3.12 -m venv DIR && DIR/bin/pip install numpy scipy numba pillow     PYTHON=DIR/bin/python
#   python3.13 -m venv DIR && DIR/bin/pip install bpy                          BLENDER=DIR/bin/python   (Blender 5 as a module)
# Without BLENDER the models in work/ are used as they are; without PLAYWRIGHT so is work/knot.png.
set -e
cd "$(dirname "$0")"
: "${PYTHON:?the Python that has numpy, scipy, numba and pillow}"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p work
if [ -n "$BLENDER" ]; then
  "$PYTHON" models/people.py                                    # who sits behind Mission's paper doors
  "$BLENDER" models/hut.py 1696 1120 90 work/hut.png            # Mission's house, and hut.json: where its doors are
  "$BLENDER" models/screen.py 1696 1120 110 work/screen.png     # Emby's screen
  for which in a b c d e; do "$BLENDER" models/sat.py 1400 840 110 "work/sat-$which.png" "$which"; done
fi
"$PYTHON" world.py && "$PYTHON" country.py                      # the world, wide and tall
"$PYTHON" layers.py && "$PYTHON" publish.py                     # one layer for every platform -> dist/dawn
"$PYTHON" west.py                                               # the night the camera passes on its way to STARGATE
[ -z "$PLAYWRIGHT" ] || node knot.mjs
"$PYTHON" inner.py && "$PYTHON" scene.py                        # inner pages, the account panel's windows, the grain
