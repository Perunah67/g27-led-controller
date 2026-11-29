"""
G27 LED Controller  (10-LED version)
-------------------------------------------
Setup (Windows):
    py -3.12 -m pip install hidapi "numpy<2" soundcard
    py -3.12 <this file>
(numpy + soundcard are only needed for the music/audio modes)

Notes:
 - LEDs are on/off only with fixed colours - no RGB/brightness on a G27.
 - Wheel must be in native G27 mode (USB id 046d:c29b).
 - Settings are saved next to this script (.json) when you close the window.
"""
import json
import random
import subprocess
import sys
import threading
import time
import warnings
import tkinter as tk
from pathlib import Path
from tkinter import ttk

try:
    import hid
except ImportError:
    raise SystemExit("Missing dependency. Run:  py -3.12 -m pip install hidapi")

try:
    import numpy as np  # only needed for the audio modes
except ImportError:
    np = None
warnings.simplefilter("ignore")

LED_COUNT = 10
VID, PID_NATIVE, PID_COMPAT = 0x046D, 0xC29B, 0xC294
HW_BITS = 5  # the only LED command known for the G27 is a 5-bit mask
COLORS = ["#2ecc40", "#2ecc40", "#ffdc00", "#ffdc00", "#ff4136"]  # preview only
ALL = (1 << LED_COUNT) - 1
# When packaged as an exe, keep settings next to the exe (not in PyInstaller's temp folder)
BASE = Path(sys.executable) if getattr(sys, "frozen", False) else Path(__file__)
SETTINGS = BASE.with_suffix(".json")
RECS = BASE.with_suffix(".recordings.json")
STAR = "★ "  # prefix for recorded animations in the dropdown

if LED_COUNT == 10:
    LAYOUTS = ["Mirrored pairs: outer -> center", "Mirrored pairs: center -> outer"]
else:
    LAYOUTS = ["Linear (1 LED = 1 bit)"]


def bit(i):
    return 1 << i


def hw_bit_of(i, layout):
    """Which hardware bit controls logical LED i."""
    if LED_COUNT != 10:
        return i
    d = min(i, 9 - i)  # distance from nearest edge, 0..4
    return d if layout == 0 else 4 - d


def to_hw(mask, layout):
    """Collapse the logical LED mask onto the 5 hardware bits."""
    hw = 0
    for i in range(LED_COUNT):
        if mask & bit(i):
            hw |= bit(hw_bit_of(i, layout))
    return hw


# ---------------------------------------------------------------- hardware
class Wheel:
    def __init__(self):
        self.dev = None
        self.last = None

    def connect(self):
        if self.dev:
            return True
        try:
            d = hid.device()
            d.open(VID, PID_NATIVE)
            d.set_nonblocking(1)
            self.dev = d
            return True
        except Exception:
            self.dev = None
            return False

    def in_compat_mode(self):
        return bool(hid.enumerate(VID, PID_COMPAT))

    def set_leds(self, mask):
        if mask == self.last:
            return True
        if not self.connect():
            return False
        # byte 0 = HID report id (none on the G27), then: F8 12 <mask> 00 00 00 00
        data = bytes([0x00, 0xF8, 0x12, mask & 0x1F, 0, 0, 0, 0])
        try:
            if self.dev.write(data) >= 0:
                self.last = mask
                return True
        except Exception:
            pass
        self.dev = None
        return False

    def close(self):
        self.set_leds(0)
        if self.dev:
            self.dev.close()
            self.dev = None


# ------------------------------------------------------------------- audio
AUDIO_PREFIX = "\u266a "
AUDIO_MODES = [
    AUDIO_PREFIX + "Audio: Volume meter (green > yellow > red)",
    AUDIO_PREFIX + "Audio: Frequency (bass=green, mid=yellow, treble=red)",
    AUDIO_PREFIX + "Audio: Spectrum (5 bands, bass > treble)",
]
DEFAULT_OUT = "Default output device"
SR, BLOCK = 44100, 1024  # audio sample rate and analysis block size
DECAY = 0.998  # how slowly the auto-gain forgets loud moments
BANDS = [(30, 150), (150, 500), (500, 2000), (2000, 6000), (6000, 16000)]


def flip5(mask):
    return int(format(mask & 0x1F, "05b")[::-1], 2)


class AudioTap(threading.Thread):
    """Records what the speakers are playing (WASAPI loopback) and analyses it."""

    def __init__(self, speaker_id=None):
        super().__init__(daemon=True)
        self.speaker_id = speaker_id
        self.stop = False
        self.error = ""
        self.vol = 0.0
        self.bands = [0.0] * 5
        self.stamp = 0.0
        self.win = np.hanning(BLOCK)
        freqs = np.fft.rfftfreq(BLOCK, 1.0 / SR)
        self.idx = [np.where((freqs >= lo) & (freqs < hi))[0] for lo, hi in BANDS]
        self.peak = [1.0] * 5
        self.vpeak = 0.01

    def process(self, data):
        mono = data.mean(axis=1) if data.ndim > 1 else data
        if len(mono) != BLOCK:
            return
        rms = float(np.sqrt(np.mean(mono ** 2)))
        spec = np.abs(np.fft.rfft(mono * self.win))
        levels = []
        for k, ix in enumerate(self.idx):
            v = float(spec[ix].mean()) if len(ix) else 0.0
            self.peak[k] = max(self.peak[k] * DECAY, v, 1.0)
            levels.append((v / self.peak[k]) ** 1.5)
        self.vpeak = max(self.vpeak * DECAY, rms, 0.01)
        self.vol = (rms / self.vpeak) ** 1.5
        self.bands = levels
        self.stamp = time.time()

    def run(self):
        try:
            import ctypes
            ctypes.windll.ole32.CoInitializeEx(None, 0)
        except Exception:
            pass
        while not self.stop:
            try:
                import soundcard as sc
                spk = None
                if self.speaker_id:
                    spk = next((s for s in sc.all_speakers() if s.id == self.speaker_id), None)
                spk = spk or sc.default_speaker()
                mic = sc.get_microphone(spk.id, include_loopback=True)
                self.error = ""
                with mic.recorder(samplerate=SR) as rec:
                    while not self.stop:
                        self.process(rec.record(numframes=BLOCK))
            except Exception as e:
                self.error = f"{type(e).__name__}: {e}"
                time.sleep(1.5)


def list_speakers():
    try:
        import soundcard as sc
        return {sp.name: sp.id for sp in sc.all_speakers()}
    except Exception:
        return {}


# -------------------------------------------------------------- animations
# Each returns a list of frames; a frame is a bitmask (bit i = LED i, left->right)
def span(start, w):
    return sum(bit(p) for p in range(start, start + w) if 0 <= p < LED_COUNT)


def a_bounce(n, w):
    pos = list(range(0, n - w + 1))
    seq = pos + pos[-2:0:-1] if len(pos) > 1 else pos
    return [span(p, w) for p in seq]


def a_sweep(n, w):
    return [span(p, w) for p in range(-w + 1, n)]


def a_sweep_back(n, w):
    return a_sweep(n, w)[::-1]


def _center_out(n):
    lo, hi = (n - 1) // 2, n // 2
    return [(bit(max(lo - k, 0)) | bit(min(hi + k, n - 1))) for k in range(lo + 1)]


def a_center_out(n, w):
    return _center_out(n)


def a_center_in(n, w):
    return _center_out(n)[::-1]


def a_center_both(n, w):
    f = _center_out(n)
    return f + f[-2:0:-1]


def a_fill(n, w):
    up = [(1 << (i + 1)) - 1 for i in range(n)]
    return up + up[::-1][1:] + [0]


def a_fill_center(n, w):
    acc, frames = 0, []
    for f in _center_out(n):
        acc |= f
        frames.append(acc)
    return frames + frames[::-1][1:] + [0]


def a_alternate(n, w):
    even = sum(bit(i) for i in range(0, n, 2))
    return [even, ALL & ~even]


def a_blink(n, w):
    return [ALL, 0]


def a_gap(n, w):
    return [ALL & ~f for f in a_bounce(n, w)]


def a_cross(n, w):
    b = a_bounce(n, w)
    L = len(b)
    return [b[i] | b[(L - i) % L] for i in range(L)]


def a_chase2(n, w):
    return [sum(bit((p + k) % n) for k in (0, n // 2)) for p in range(n)]


def a_theater(n, w):
    return [sum(bit(i) for i in range(n) if (i + k) % 3 == 0) for k in range(3)]


def a_sparkle(n, w):
    return [sum(bit(i) for i in range(n) if random.random() < 0.3) for _ in range(60)]


def a_rev(n, w):
    up = [(1 << (i + 1)) - 1 for i in range(n)]
    return up + [ALL, 0] * 3 + [0]


def a_police(n, w):
    left = (1 << (n // 2)) - 1
    right = ALL & ~left
    return [left, 0, left, 0, right, 0, right, 0]


def a_counter(n, w):
    return list(range(1 << n))


def a_random_walk(n, w):
    p, frames = n // 2, []
    for _ in range(80):
        p = max(0, min(n - w, p + random.choice((-1, 0, 1))))
        frames.append(span(p, w))
    return frames


ANIMATIONS = {
    "Bounce (line left-right)": a_bounce,
    "Sweep left -> right": a_sweep,
    "Sweep right -> left": a_sweep_back,
    "Center out": a_center_out,
    "Center in": a_center_in,
    "Center out + in": a_center_both,
    "Fill up / down": a_fill,
    "Fill from center": a_fill_center,
    "Two lines crossing": a_cross,
    "Chase (2 lines, wraps)": a_chase2,
    "Moving gap": a_gap,
    "Theater chase": a_theater,
    "Alternate blink": a_alternate,
    "Blink all": a_blink,
    "Police (left/right flash)": a_police,
    "Rev meter + shift flash": a_rev,
    "Random walk": a_random_walk,
    "Sparkle": a_sparkle,
    "Binary counter": a_counter,
}


# --------------------------------------------------------------------- GUI
class App:
    def __init__(self, root):
        self.root = root
        self.wheel = Wheel()
        self.idx = 0
        self.testing = False
        self.game_running = False
        self.frames = [0]
        self.rec = False
        self.rec_frames = []
        self.rec_state = 0
        self.library = self.load_library()
        self.step_mode = tk.BooleanVar(value=False)
        self.rec_name = tk.StringVar(value="My animation")
        self.tap = None
        self.devices = {}
        self.vol_s = 0.0
        self.band_s = [0.0] * 5
        self.peak_n, self.peak_t = 0, 0.0
        self.sens = tk.DoubleVar(value=1.0)
        self.fall = tk.DoubleVar(value=0.12)
        self.peak = tk.BooleanVar(value=True)
        self.device = tk.StringVar(value=DEFAULT_OUT)
        root.title(f"G27 LED Controller ({LED_COUNT} LEDs)")
        root.resizable(False, False)
        pad = {"padx": 10, "pady": 3}

        W = 40 + LED_COUNT * 36
        self.canvas = tk.Canvas(root, width=W, height=50, bg="#222", highlightthickness=0)
        self.canvas.grid(row=0, column=0, columnspan=2, **pad)
        self.dots = [
            self.canvas.create_oval(20 + i * 36, 10, 48 + i * 36, 38, fill="#333", outline="#555")
            for i in range(LED_COUNT)
        ]
        self.canvas.bind("<Button-1>", self.on_click)

        self.anim = tk.StringVar(value=list(ANIMATIONS)[0])
        self.speed = tk.IntVar(value=120)
        self.width = tk.IntVar(value=1)
        self.gap = tk.IntVar(value=0)
        self.layout = tk.StringVar(value=LAYOUTS[0])
        self.enabled = [tk.BooleanVar(value=True) for _ in range(LED_COUNT)]
        self.reverse = tk.BooleanVar(value=False)
        self.invert = tk.BooleanVar(value=False)
        self.pause_on = tk.BooleanVar(value=False)
        self.proc = tk.StringVar(value="acs.exe")
        self.running = tk.BooleanVar(value=True)
        self.load()

        r = 1
        ttk.Label(root, text="Animation").grid(row=r, column=0, sticky="w", **pad)
        self.combo = ttk.Combobox(root, textvariable=self.anim, values=self.anim_names(),
                                  state="readonly", width=28)
        self.combo.grid(row=r, column=1, **pad)
        r += 1
        ttk.Label(root, text="Step time (ms)").grid(row=r, column=0, sticky="w", **pad)
        sf = ttk.Frame(root)
        sf.grid(row=r, column=1, sticky="w", **pad)
        ttk.Scale(sf, from_=20, to=1000, variable=self.speed, length=170,
                  command=lambda v: self.speed_lbl.config(text=f"{int(float(v))} ms")
                  ).pack(side="left")
        self.speed_lbl = ttk.Label(sf, text=f"{self.speed.get()} ms", width=7)
        self.speed_lbl.pack(side="left")
        r += 1
        ttk.Label(root, text="Line width").grid(row=r, column=0, sticky="w", **pad)
        ttk.Spinbox(root, from_=1, to=LED_COUNT, textvariable=self.width, width=5
                    ).grid(row=r, column=1, sticky="w", **pad)
        r += 1
        ttk.Label(root, text="Pause between loops (steps)").grid(row=r, column=0, sticky="w", **pad)
        ttk.Spinbox(root, from_=0, to=50, textvariable=self.gap, width=5
                    ).grid(row=r, column=1, sticky="w", **pad)
        r += 1
        ttk.Label(root, text="LEDs used").grid(row=r, column=0, sticky="w", **pad)
        f = ttk.Frame(root)
        f.grid(row=r, column=1, sticky="w", **pad)
        for v in self.enabled:
            ttk.Checkbutton(f, variable=v).pack(side="left")
        r += 1
        if len(LAYOUTS) > 1:
            ttk.Label(root, text="LED layout").grid(row=r, column=0, sticky="w", **pad)
            ttk.Combobox(root, textvariable=self.layout, values=LAYOUTS,
                         state="readonly", width=28).grid(row=r, column=1, **pad)
            r += 1
        ttk.Checkbutton(root, text="Mirror left/right", variable=self.reverse
                        ).grid(row=r, column=0, sticky="w", **pad)
        ttk.Checkbutton(root, text="Invert (lit <-> dark)", variable=self.invert
                        ).grid(row=r, column=1, sticky="w", **pad)
        r += 1
        ttk.Checkbutton(root, text="Pause while this game runs:", variable=self.pause_on
                        ).grid(row=r, column=0, sticky="w", **pad)
        ttk.Entry(root, textvariable=self.proc, width=30).grid(row=r, column=1, **pad)
        r += 1
        ttk.Checkbutton(root, text="Animation running", variable=self.running
                        ).grid(row=r, column=0, sticky="w", **pad)
        ttk.Button(root, text="Test hardware bits", command=self.run_test
                   ).grid(row=r, column=1, sticky="w", **pad)
        r += 1
        rf = ttk.LabelFrame(root, text="Recorder  (click the LEDs in the preview above)")
        rf.grid(row=r, column=0, columnspan=2, sticky="ew", padx=10, pady=6)
        b1 = ttk.Frame(rf)
        b1.pack(fill="x", padx=6, pady=3)
        ttk.Button(b1, text="\u25cf Record", width=10, command=self.rec_start).pack(side="left")
        ttk.Button(b1, text="\u25a0 Stop", width=8, command=self.rec_stop).pack(side="left", padx=4)
        ttk.Button(b1, text="Add frame", width=10, command=self.rec_add).pack(side="left")
        ttk.Button(b1, text="Undo frame", width=10, command=self.rec_undo).pack(side="left", padx=4)
        ttk.Checkbutton(rf, text="Step-by-step (only add a frame when I press 'Add frame')",
                        variable=self.step_mode).pack(anchor="w", padx=6)
        b2 = ttk.Frame(rf)
        b2.pack(fill="x", padx=6, pady=3)
        ttk.Entry(b2, textvariable=self.rec_name, width=22).pack(side="left")
        ttk.Button(b2, text="Save as", command=self.rec_save).pack(side="left", padx=4)
        ttk.Button(b2, text="Delete selected", command=self.rec_delete).pack(side="left")
        r += 1
        af = ttk.LabelFrame(root, text="Music / audio modes (pick a \u266a animation above)")
        af.grid(row=r, column=0, columnspan=2, sticky="ew", padx=10, pady=6)
        row = ttk.Frame(af)
        row.pack(fill="x", padx=6, pady=2)
        ttk.Label(row, text="Sensitivity", width=12).pack(side="left")
        ttk.Scale(row, from_=0.3, to=3.0, variable=self.sens, length=170,
                  command=lambda v: self.sens_lbl.config(text=f"x{float(v):.1f}")).pack(side="left")
        self.sens_lbl = ttk.Label(row, text=f"x{self.sens.get():.1f}", width=6)
        self.sens_lbl.pack(side="left")
        row = ttk.Frame(af)
        row.pack(fill="x", padx=6, pady=2)
        ttk.Label(row, text="Fall speed", width=12).pack(side="left")
        ttk.Label(row, text="slow").pack(side="left")
        ttk.Scale(row, from_=0.02, to=0.5, variable=self.fall, length=140).pack(side="left", padx=4)
        ttk.Label(row, text="fast").pack(side="left")
        row = ttk.Frame(af)
        row.pack(fill="x", padx=6, pady=2)
        ttk.Label(row, text="Audio output", width=12).pack(side="left")
        self.dev_combo = ttk.Combobox(row, textvariable=self.device, values=[DEFAULT_OUT],
                                      state="readonly", width=26)
        self.dev_combo.pack(side="left")
        self.dev_combo.bind("<<ComboboxSelected>>", lambda e: self.start_tap())
        ttk.Button(row, text="Refresh", width=8, command=self.refresh_devices).pack(side="left", padx=4)
        row = ttk.Frame(af)
        row.pack(fill="x", padx=6, pady=2)
        ttk.Label(row, text="Input level", width=12).pack(side="left")
        self.bar = ttk.Progressbar(row, maximum=100, length=210)
        self.bar.pack(side="left")
        ttk.Checkbutton(af, text="Peak hold LED (volume meter)", variable=self.peak
                        ).pack(anchor="w", padx=6)
        self.astatus = ttk.Label(af, text="", foreground="gray")
        self.astatus.pack(anchor="w", padx=6, pady=2)
        r += 1
        self.status = ttk.Label(root, text="Connecting...", foreground="gray")
        self.status.grid(row=r, column=0, columnspan=2, **pad)

        for v in (self.anim, self.width, self.gap):
            v.trace_add("write", self.reset_anim)
        self.reset_anim()
        self.check_game()
        self.tick()
        root.protocol("WM_DELETE_WINDOW", self.quit)

    # ---- settings
    def vars(self):
        return {"anim": self.anim, "speed": self.speed, "width": self.width,
                "gap": self.gap, "layout": self.layout, "reverse": self.reverse,
                "invert": self.invert, "pause_on": self.pause_on, "proc": self.proc,
                "running": self.running, "sens": self.sens, "fall": self.fall,
                "peak": self.peak, "device": self.device}

    def load(self):
        try:
            data = json.loads(SETTINGS.read_text())
            for k, v in self.vars().items():
                if k in data:
                    v.set(data[k])
            for v, val in zip(self.enabled, data.get("enabled", [])):
                v.set(val)
            if self.anim.get() not in self.anim_names():
                self.anim.set(list(ANIMATIONS)[0])
            if self.layout.get() not in LAYOUTS:
                self.layout.set(LAYOUTS[0])
        except Exception:
            pass

    def save(self):
        try:
            data = {k: v.get() for k, v in self.vars().items()}
            data["enabled"] = [v.get() for v in self.enabled]
            SETTINGS.write_text(json.dumps(data, indent=2))
        except Exception:
            pass

    # ---- animation
    def reset_anim(self, *_):
        try:
            w = max(1, min(self.width.get(), LED_COUNT))
            gap = max(0, self.gap.get())
        except tk.TclError:
            return
        name = self.anim.get()
        self.audio_sync(name)
        if name in self.library:
            base = list(self.library[name])
        elif name in ANIMATIONS:
            base = ANIMATIONS[name](LED_COUNT, w)
        else:
            base = [0]
        self.frames = (base or [0]) + [0] * gap
        self.idx = 0

    # ---- audio
    def is_audio(self):
        return self.anim.get() in AUDIO_MODES

    def audio_sync(self, name):
        if name in AUDIO_MODES:
            if self.tap is None:
                self.refresh_devices()
        elif self.tap is not None:
            self.tap.stop = True
            self.tap = None
            self.bar["value"] = 0
            self.astatus.config(text="")

    def refresh_devices(self):
        self.devices = list_speakers()
        names = [DEFAULT_OUT] + list(self.devices)
        self.dev_combo["values"] = names
        if self.device.get() not in names:
            self.device.set(DEFAULT_OUT)
        self.start_tap()

    def start_tap(self):
        if self.tap:
            self.tap.stop = True  # old thread exits as soon as it wakes up
        self.tap = None
        if np is not None and self.is_audio():
            self.tap = AudioTap(self.devices.get(self.device.get()))
            self.tap.start()

    def audio_status(self):
        if np is None:
            self.astatus.config(text='numpy missing: run  py -3.12 -m pip install "numpy<2"',
                                foreground="red")
        elif self.tap and self.tap.error:
            self.astatus.config(text=f"Audio problem: {self.tap.error}", foreground="red")
        elif self.tap and time.time() - self.tap.stamp > 2:
            self.astatus.config(text="Waiting for sound... (play something)", foreground="gray")
        else:
            self.astatus.config(text="Listening to audio", foreground="green")

    def audio_mask(self):
        now = time.time()
        fresh = self.tap is not None and now - self.tap.stamp < 0.5
        raw_vol = self.tap.vol if fresh else 0.0
        raw_bands = list(self.tap.bands) if fresh else [0.0] * 5
        sens, fall = float(self.sens.get()), float(self.fall.get())
        self.vol_s = max(min(1.0, raw_vol * sens), self.vol_s - fall)
        self.band_s = [max(min(1.0, b * sens), s - fall) for b, s in zip(raw_bands, self.band_s)]
        mode = AUDIO_MODES.index(self.anim.get())

        if mode == 0:  # volume meter: green -> yellow -> red
            n = int(round(self.vol_s * 5))
            mask = (1 << n) - 1
            if self.peak.get():
                if n >= self.peak_n:
                    self.peak_n, self.peak_t = n, now
                elif now - self.peak_t > 0.35:
                    self.peak_n = max(n, self.peak_n - 1)
                    self.peak_t = now
                if self.peak_n > 0:
                    mask |= bit(self.peak_n - 1)
            shown = self.vol_s
        elif mode == 1:  # bass / mid / treble -> green / yellow / red
            bass = self.band_s[0]
            mid = max(self.band_s[1], self.band_s[2])
            treble = max(self.band_s[3], self.band_s[4])
            mask = 0
            if bass > 0.25:
                mask |= bit(0)
            if bass > 0.65:
                mask |= bit(1)
            if mid > 0.25:
                mask |= bit(2)
            if mid > 0.65:
                mask |= bit(3)
            if treble > 0.4:
                mask |= bit(4)
            shown = max(bass, mid, treble)
        else:  # 5-band spectrum
            mask = sum(bit(i) for i, v in enumerate(self.band_s) if v > 0.45)
            shown = max(self.band_s)

        self.bar["value"] = shown * 100
        if self.invert.get():
            mask = ~mask & 0x1F
        if self.reverse.get():  # "Mirror left/right" also flips the colour order here
            mask = flip5(mask)
        return mask

    # ---- recorder
    def load_library(self):
        try:
            data = json.loads(RECS.read_text(encoding="utf-8"))
            return {k: [int(m) & ALL for m in v] for k, v in data.items() if v}
        except Exception:
            return {}

    def save_library(self):
        try:
            RECS.write_text(json.dumps(self.library, indent=1), encoding="utf-8")
        except Exception:
            pass

    def anim_names(self):
        return list(ANIMATIONS) + AUDIO_MODES + sorted(self.library)

    def refresh_names(self):
        self.combo["values"] = self.anim_names()

    def group_mask(self, i):
        layout = LAYOUTS.index(self.layout.get())
        b = hw_bit_of(i, layout)
        return sum(bit(j) for j in range(LED_COUNT) if hw_bit_of(j, layout) == b)

    def on_click(self, ev):
        if not self.rec:
            return
        i, off = divmod(ev.x - 20, 36)
        if 0 <= i < LED_COUNT and off <= 28:
            self.rec_state ^= self.group_mask(i)
            self.send_hw(to_hw(self.rec_state, LAYOUTS.index(self.layout.get())))

    def rec_status(self):
        mode = "press Add frame" if self.step_mode.get() else "recording live"
        self.status.config(text=f"\u25cf REC - {len(self.rec_frames)} frames ({mode})",
                           foreground="red")

    def rec_start(self):
        self.rec = True
        self.rec_frames = []
        self.rec_state = 0
        self.canvas.config(bg="#4a1010")
        self.rec_status()

    def rec_add(self):
        if self.rec:
            self.rec_frames.append(self.rec_state)
            self.rec_status()

    def rec_undo(self):
        if self.rec and self.rec_frames:
            self.rec_frames.pop()
            self.rec_status()

    def rec_stop(self):
        if not self.rec:
            return
        self.rec = False
        self.canvas.config(bg="#222")
        f = self.rec_frames
        while f and f[0] == 0:
            f.pop(0)
        while f and f[-1] == 0:
            f.pop()
        if not f:
            self.status.config(text="Nothing recorded", foreground="gray")
            return
        key = STAR + "Last recording"
        self.library[key] = list(f)
        self.save_library()
        self.refresh_names()
        self.anim.set(key)
        self.reset_anim()
        self.status.config(text=f"Recorded {len(f)} frames - now playing it", foreground="green")

    def rec_save(self):
        name = self.rec_name.get().strip()
        src = self.library.get(self.anim.get()) or self.library.get(STAR + "Last recording")
        if not name or not src:
            self.status.config(text="Record something first, then name it", foreground="red")
            return
        key = STAR + name.lstrip("\u2605 ")
        self.library[key] = list(src)
        self.save_library()
        self.refresh_names()
        self.anim.set(key)
        self.status.config(text=f"Saved as {key}", foreground="green")

    def rec_delete(self):
        key = self.anim.get()
        if key in self.library:
            del self.library[key]
            self.save_library()
            self.refresh_names()
            self.anim.set(list(ANIMATIONS)[0])
            self.status.config(text="Recording deleted", foreground="gray")

    def send_hw(self, hw):
        layout = LAYOUTS.index(self.layout.get())
        for i, d in enumerate(self.dots):
            lit = hw & bit(hw_bit_of(i, layout))
            col = COLORS[min(i, LED_COUNT - 1 - i)] if LED_COUNT == 10 else COLORS[i]
            self.canvas.itemconfig(d, fill=col if lit else "#333")
        ok = self.wheel.set_leds(hw)
        if ok:
            self.status.config(text="Wheel connected", foreground="green")
        elif self.wheel.in_compat_mode():
            self.status.config(text="Wheel is in compatibility mode - switch to G27 native mode",
                               foreground="red")
        else:
            self.status.config(text="G27 not found (retrying...)", foreground="red")

    def show(self, mask):
        if self.reverse.get():
            mask = int(format(mask, f"0{LED_COUNT}b")[::-1], 2)
        if self.invert.get():
            mask = ~mask & ALL
        mask &= sum(bit(i) for i, v in enumerate(self.enabled) if v.get())
        self.send_hw(to_hw(mask, LAYOUTS.index(self.layout.get())))

    def run_test(self, k=0):
        if k == 0:
            self.testing = True
        if k >= HW_BITS:
            self.testing = False
            self.wheel.last = None
            self.status.config(text="Test done", foreground="gray")
            return
        self.wheel.set_leds(bit(k))
        self.status.config(text=f"Testing hardware bit {k + 1} of {HW_BITS} - which LEDs light?",
                           foreground="blue")
        self.root.after(1200, lambda: self.run_test(k + 1))

    def check_game(self):
        name = self.proc.get().strip()
        self.game_running = False
        if self.pause_on.get() and name:
            try:
                out = subprocess.run(
                    ["tasklist", "/FI", f"IMAGENAME eq {name}", "/NH"],
                    capture_output=True, text=True, timeout=3,
                    creationflags=0x08000000).stdout.lower()
                self.game_running = name.lower() in out
            except Exception:
                pass
        self.root.after(3000, self.check_game)

    def tick(self):
        try:
            delay = max(10, int(self.speed.get()))
        except tk.TclError:
            delay = 120
        if self.is_audio() and not self.rec:
            delay = 30
            self.audio_status()
        if self.rec:
            if not self.step_mode.get():
                self.rec_frames.append(self.rec_state)
                self.rec_status()
            self.send_hw(to_hw(self.rec_state, LAYOUTS.index(self.layout.get())))
        elif self.testing:
            pass
        elif self.game_running:
            self.wheel.last = None  # let the game own the LEDs
            self.status.config(text="Game running - paused", foreground="gray")
        elif self.running.get():
            if self.is_audio():
                self.send_hw(self.audio_mask())
            else:
                self.show(self.frames[self.idx % len(self.frames)])
                self.idx += 1
        self.root.after(delay, self.tick)

    def quit(self):
        self.save()
        if self.tap:
            self.tap.stop = True
        self.wheel.close()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
