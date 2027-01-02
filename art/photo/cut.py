"""Cuts the photograph the site uses out of the original. Not needed to run the site (needs pillow 11.3+ for AVIF).

python art/photo/cut.py as4-01-410~orig.jpg
"""
from pathlib import Path
import sys

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
whole = Image.open(sys.argv[1]).convert('RGB')
W, H = whole.size
# The crescent with a little of the black around it. Nothing else is changed: the space in the original is already pure black.
earth = whole.crop((round(W * .17), round(H * .375), round(W * .90), H))
for name, wide in (('earth', 1700), ('earth-s', 1000)):
    cut = earth.resize((wide, round(earth.height * wide / earth.width)), Image.LANCZOS)
    cut.save(ROOT / f'dist/photo/{name}.avif', quality=56, speed=3)
    cut.save(ROOT / f'dist/photo/{name}.webp', quality=74, method=6)
    print(name, cut.size, [(ROOT / f'dist/photo/{name}.{kind}').stat().st_size for kind in ('avif', 'webp')])
# The identity service takes one picture for its sign-in pages: the same crescent on a wide black ground, right of where the
# form stands (deploy/authentik; dist/gate.css moves the gate's Earth to the same place).
ground = Image.new('RGB', (2400, 1500))
side = round(earth.width * 1500 / earth.height)
ground.paste(earth.resize((side, 1500), Image.LANCZOS), (1300, 0))
ground.save(ROOT / 'deploy/authentik/brand/earth-bg.webp', quality=70, method=6)
print('earth-bg', ground.size, (ROOT / 'deploy/authentik/brand/earth-bg.webp').stat().st_size)
