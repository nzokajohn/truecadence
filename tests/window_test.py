"""The window end to end with a real clip: analysis on adding, marks, test render, before/after playback, render.
python tests/window_test.py [folder for screenshots]   (screenshots on Windows, needs Pillow)"""
import pathlib
import shutil
import sys
import tempfile
import time

import _tkinter

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import run_gui

T = pathlib.Path(tempfile.mkdtemp())
shots = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else None
run_gui.PREFS = T / "prefs.json"
clip, city = str(T / "ping pong ąę.mp4"), str(T / "city.mp4")  # a space and Polish letters, as real folders have
shutil.copy(ROOT / "docs/pingpong_original.mp4", clip)
shutil.copy(ROOT / "docs/city_24fps.mp4", city)
app = run_gui.App()
if not shots:
    app.withdraw()


def step():  # one event: while something plays, update() would never come back
    app.dooneevent(_tkinter.DONT_WAIT) or time.sleep(0.002)


def wait(done, what, seconds=900):
    end = time.time() + seconds
    while not done():
        assert time.time() < end, f"timed out: {what}"
        step()


def shot(window, name):
    if shots:
        from PIL import ImageGrab
        window.lift()
        end = time.time() + 1
        while time.time() < end:
            step()
        box = window.winfo_rootx(), window.winfo_rooty(), window.winfo_rootx() + window.winfo_width(), window.winfo_rooty() + window.winfo_height()
        ImageGrab.grab(box).save(shots / f"{name}.png")


app.add_clip(clip)
app.add_clip(city)
wait(lambda: app.known(clip) and app.known(city), "analysis")
app.clips.selection_set(0)
app.show_analysis()
assert "64 repeated frames" in app.found["text"], app.found["text"]
app.codec.current(0)
app.rate.set("50")
app.sync()
app.open_analysis()
w = app.window
if not shots:
    w.withdraw()
wait(lambda: w.frame and not w.feed, "first picture")
assert len(w.graph.find_all()) > 50

# Marks by hand
w.go(0)
w.problem(1)
assert w.at == min(k for k in {*w.t.duplicates, *w.t.retimed, *w.t.glitches, *w.t.seams} if k)
k = w.t.duplicates[0]
w.toggle("keep", k)
assert k not in w.t.duplicates and app.hand(clip)["keep"] == (k,) and "1 marked by hand" in app.found["text"]
w.toggle("cuts", k)
assert w.t.cuts == [k] and not app.hand(clip)["keep"]
w.clear()
app.marks(clip)["rebuild"] = [(40, 46)]
app.marked(clip)
assert {41, 42, 43, 44, 45} <= set(w.t.duplicates)
w.zoom(0.1, 0.25)
assert w.span < 0.2 and abs(w.frame_at(w.x(50)) - 50) <= 1
shot(w, "zoomed")
w.clear()
w.zoom(1e9, 0.5)

# A test render opens next to the original and plays
app.test_from(clip, 24)
wait(lambda: not app.worker and app.shown(clip), "test render")
name, r = app.shown(clip)[0]
assert name.startswith("Test 1: 50 fps") and abs(r.start - 1) < 0.05 and 144 < r.frames < 153, (name, r.start, r.frames)
wait(lambda: w.frame[2] and w.seen > 25, "playing")
began, seen, at = time.time(), w.seen, w.at
wait(lambda: w.seen >= seen + 50, "playing at the right speed", 10)
took = time.time() - began
assert 0.9 < took < 1.2 and 20 <= w.at - at <= 28, (took, at, w.at)
print(f"50 pictures at 50 fps in {took:.2f} s, size {w.frame[1]}")
w.play()
wait(lambda: not w.feed, "paused picture")
shot(w, "analysis")

# The whole clip, and the last settings
app.start([clip])
wait(lambda: not app.worker and len(app.shown(clip)) == 2, "render")
r = app.results[clip]
assert r.output.exists() and r.uneven_before == 161 and r.uneven_after == 0, (r.uneven_before, r.uneven_after)
app.toggle_advanced()
shot(app, "window")
app.clips.selection_clear(0, "end")
app.clips.selection_set(1)
app.show_analysis()
wait(lambda: w.clip == city and w.frame and not w.feed, "other clip")
app.remove()
assert app.current() == clip and city not in app.analyses
app.close()
shutil.rmtree(T, ignore_errors=True)
print("window test ok")
