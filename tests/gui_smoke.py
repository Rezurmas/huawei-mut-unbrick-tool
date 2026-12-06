"""GUI smoke test: otwiera okno, czeka na kontrole w tle, zamyka. Opcjonalnie: --shot plik.png"""
import os
import sys
import time
import tkinter as tk

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from huawei_mut.gui import UnbrickGUI                      # noqa: E402
from huawei_mut.models import MODELS                       # noqa: E402

if "--shot" in sys.argv:
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
root = tk.Tk()
root.attributes("-topmost", True)
app = UnbrickGUI(root)
end = time.time() + 6
while time.time() < end:
    root.update()
    time.sleep(0.02)
print(f"models={len(MODELS)} checks={len(app.checks)} adapters={len(app.adapters)}")
for c in app.checks:
    print(f"  [{c.status}] {c.name}")
if "--shot" in sys.argv:
    from PIL import ImageGrab
    root.lift()
    for _ in range(30):
        root.update()
        time.sleep(0.03)
    x, y, w, h = root.winfo_rootx(), root.winfo_rooty(), root.winfo_width(), root.winfo_height()
    ImageGrab.grab((x, y, x + w, y + h)).save(sys.argv[sys.argv.index("--shot") + 1])
root.destroy()
assert app.checks, "kontrole nie zadzialaly"
print("GUI smoke test PASSED")
