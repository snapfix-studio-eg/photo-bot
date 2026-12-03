"""Rebuild fonts/*.ttf from the base64 parts in fontdata/ (run once at build time)."""
import base64, glob, os
os.makedirs("fonts", exist_ok=True)
names = sorted({os.path.basename(p).split(".part.")[0] for p in glob.glob("fontdata/*.part.*")})
for n in names:
    parts = sorted(glob.glob(f"fontdata/{n}.part.*"))
    data = "".join(open(p).read().strip() for p in parts)
    with open(f"fonts/{n}.ttf", "wb") as f:
        f.write(base64.b64decode(data))
    print("wrote", n, len(parts), "parts")
