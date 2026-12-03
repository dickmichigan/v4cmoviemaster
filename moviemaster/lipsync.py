"""Measure how far a movie's sound is ahead of or behind the picture, from people's lips.

This runs SyncNet (Chung & Zisserman, "Out of time: automated lip sync in the wild", 2016; code
and weights MIT-licensed by Joon Son Chung, github.com/joonson/syncnet_python) on the CPU with
numpy alone: no PyTorch, no GPU. The weights are downloaded once (about 52 MB) from the authors'
site and read straight from their PyTorch file.

SyncNet turns 5 video frames of a face (0.2 s) and the matching 0.2 s of sound into two vectors
that sit close together when the lips and the sound belong together. Sliding the sound against the
picture a frame (40 ms) at a time, the shift where they match best is the offset.

A movie is checked in a handful of scenes where one face fills a good part of the frame. A result
is only offered when several scenes agree on it and each is a confident match, so a dubbed movie,
a film with few close-ups or plain bad luck gives "no clear answer" rather than a wrong shift.
"""

from __future__ import annotations

import collections
import pickle
import struct
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

FPS = 25                      # SyncNet works on 25 fps video and 16 kHz sound
RATE = 16000
VSHIFT = 15                   # frames tried either way (±0.6 s)
WEIGHTS_URL = "https://www.robots.ox.ac.uk/~vgg/software/lipsync/data/syncnet_v2.model"
WEIGHTS_SIZE = 54573114

MIN_SCENE_CONF = 3.0          # a scene's match must stand this far above its typical distance
MIN_SCENES = 3                # ...and this many scenes must agree (within a frame)
SCENE_SECONDS = 6.0
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------------------- weights
_DT = {"FloatStorage": np.float32, "DoubleStorage": np.float64, "HalfStorage": np.float16,
       "LongStorage": np.int64, "IntStorage": np.int32}


class _Storage:
    def __init__(self, dtype, n):
        self.dtype, self.n, self.data = dtype, n, None


class _Tensor:
    def __init__(self, storage, offset, size, stride):
        self.storage, self.offset, self.size, self.stride = storage, offset, tuple(size), tuple(stride)


def _rebuild(storage, offset, size, stride, *_rest):
    return _Tensor(storage, offset, size, stride)


class _Unpickler(pickle.Unpickler):
    """Reads PyTorch's legacy save format; anything but plain tensors in a dict is refused."""

    def __init__(self, f, storages):
        super().__init__(f)
        self.storages = storages

    def find_class(self, module, name):
        if module == "collections" and name == "OrderedDict":
            return collections.OrderedDict
        if module == "torch._utils" and name in ("_rebuild_tensor", "_rebuild_tensor_v2"):
            return _rebuild
        if module == "torch" and name in _DT:
            return name
        raise pickle.UnpicklingError(f"unexpected object in the weights file: {module}.{name}")

    def persistent_load(self, pid):
        _typ, stype, key, _loc, size, _view = pid
        if key not in self.storages:
            self.storages[key] = _Storage(_DT[stype], size)
        return self.storages[key]


def read_weights(path: str | Path) -> dict[str, np.ndarray]:
    with open(path, "rb") as f:
        for _ in range(3):                       # magic number, protocol version, system info
            _Unpickler(f, {}).load()
        storages: dict = {}
        state = _Unpickler(f, storages).load()
        keys = _Unpickler(f, {}).load()
        for k in keys:
            st = storages[k]
            n = struct.unpack("<q", f.read(8))[0]
            st.data = np.frombuffer(f.read(n * np.dtype(st.dtype).itemsize), st.dtype)
    out = {}
    for name, t in state.items():
        if isinstance(t, _Tensor):
            item = t.storage.data.itemsize
            a = np.lib.stride_tricks.as_strided(t.storage.data[t.offset:], t.size, [s * item for s in t.stride])
            out[name] = np.array(a, dtype=np.float32)
    return out


# ---------------------------------------------------------------------------- network
def _fold(w: dict, conv: str, bn: str):
    """Conv weights with the (inference-time) batch norm after it folded in."""
    scale = w[bn + ".weight"] / np.sqrt(w[bn + ".running_var"] + 1e-5)
    k = w[conv + ".weight"] * scale.reshape((-1,) + (1,) * (w[conv + ".weight"].ndim - 1))
    b = (w[conv + ".bias"] - w[bn + ".running_mean"]) * scale + w[bn + ".bias"]
    return k.astype(np.float32), b.astype(np.float32)


def _conv2d(x, k, b, stride=(1, 1), pad=(0, 0)):
    """x: (N, C, H, W); k: (O, C, kh, kw). im2col + one matrix product, in chunks to bound memory."""
    if pad != (0, 0):
        x = np.pad(x, ((0, 0), (0, 0), (pad[0], pad[0]), (pad[1], pad[1])))
    o, c, kh, kw = k.shape
    win = np.lib.stride_tricks.sliding_window_view(x, (kh, kw), axis=(2, 3))[:, :, ::stride[0], ::stride[1]]
    n, _, oh, ow = win.shape[:4]
    km = k.reshape(o, -1).T
    out = np.empty((n, oh, ow, o), np.float32)
    per = max(1, int(1.5e8 // (oh * ow * c * kh * kw * 4)))        # ~150 MB of patches at a time
    for i in range(0, n, per):
        cols = win[i:i + per].transpose(0, 2, 3, 1, 4, 5).reshape(-1, c * kh * kw)
        out[i:i + per] = (cols @ km).reshape(-1, oh, ow, o)
    out += b
    return out.transpose(0, 3, 1, 2)


def _relu(x):
    return np.maximum(x, 0, out=x)


def _maxpool(x, k=(3, 3), stride=(2, 2), pad=(0, 0)):
    if pad != (0, 0):
        x = np.pad(x, ((0, 0), (0, 0), (pad[0], pad[0]), (pad[1], pad[1])), constant_values=-np.inf)
    win = np.lib.stride_tricks.sliding_window_view(x, k, axis=(2, 3))[:, :, ::stride[0], ::stride[1]]
    return win.max(axis=(4, 5))


class SyncNet:
    def __init__(self, weights: dict[str, np.ndarray]):
        w = weights
        self.aud = [_fold(w, f"netcnnaud.{c}", f"netcnnaud.{c + 1}") for c in (0, 4, 8, 11, 14, 18)]
        self.lip = [_fold(w, f"netcnnlip.{c}", f"netcnnlip.{c + 1}") for c in (0, 4, 8, 11, 14, 18)]
        # the lip net's first layer spans all 5 frames: a 2D convolution over 15 channels (3 colours × 5)
        k0, b0 = self.lip[0]
        self.lip[0] = (k0.transpose(0, 2, 1, 3, 4).reshape(k0.shape[0], -1, 7, 7), b0)
        self.lip[1:] = [(k[:, :, 0], b) for k, b in self.lip[1:]]
        self.fc = {}
        for net in ("aud", "lip"):
            p = f"netfc{net}"
            s = w[p + ".1.weight"] / np.sqrt(w[p + ".1.running_var"] + 1e-5)
            w1 = (w[p + ".0.weight"] * s[:, None]).T
            b1 = (w[p + ".0.bias"] - w[p + ".1.running_mean"]) * s + w[p + ".1.bias"]
            self.fc[net] = (w1.astype(np.float32), b1.astype(np.float32),
                            w[p + ".3.weight"].T.astype(np.float32), w[p + ".3.bias"].astype(np.float32))

    def _fc(self, net, x):
        w1, b1, w2, b2 = self.fc[net]
        return np.maximum(x @ w1 + b1, 0) @ w2 + b2

    def audio(self, x: np.ndarray) -> np.ndarray:
        """x: (N, 1, 13, 20) MFCCs -> (N, 1024)."""
        a = self.aud
        x = _relu(_conv2d(x, *a[0], pad=(1, 1)))
        x = _relu(_conv2d(x, *a[1], pad=(1, 1)))
        x = _maxpool(x, (3, 3), (1, 2))
        x = _relu(_conv2d(x, *a[2], pad=(1, 1)))
        x = _relu(_conv2d(x, *a[3], pad=(1, 1)))
        x = _relu(_conv2d(x, *a[4], pad=(1, 1)))
        x = _maxpool(x, (3, 3), (2, 2))
        x = _relu(_conv2d(x, *a[5]))
        return self._fc("aud", x.reshape(len(x), -1))

    def video(self, x: np.ndarray) -> np.ndarray:
        """x: (N, 15, 224, 224): 5 frames × BGR, frame-major -> (N, 1024)."""
        a = self.lip
        x = _relu(_conv2d(x, *a[0], stride=(2, 2)))
        x = _maxpool(x, (3, 3), (2, 2))
        x = _relu(_conv2d(x, *a[1], stride=(2, 2), pad=(1, 1)))
        x = _maxpool(x, (3, 3), (2, 2), pad=(1, 1))
        x = _relu(_conv2d(x, *a[2], pad=(1, 1)))
        x = _relu(_conv2d(x, *a[3], pad=(1, 1)))
        x = _relu(_conv2d(x, *a[4], pad=(1, 1)))
        x = _maxpool(x, (3, 3), (2, 2))
        x = _relu(_conv2d(x, *a[5]))
        return self._fc("lip", x.reshape(len(x), -1))


# ---------------------------------------------------------------------------- MFCC
def _mel(hz):
    return 2595 * np.log10(1 + hz / 700.0)


def _hz(mel):
    return 700 * (10 ** (mel / 2595.0) - 1)


def mfcc(sig: np.ndarray, rate: int = RATE) -> np.ndarray:
    """13 MFCCs per 10 ms, as python_speech_features.mfcc computes them (what SyncNet was trained on)."""
    nfft, nfilt, flen, step = 512, 26, int(round(0.025 * rate)), int(round(0.01 * rate))
    sig = sig.astype(np.float64)
    sig = np.append(sig[0], sig[1:] - 0.97 * sig[:-1])
    n = 1 if len(sig) <= flen else 1 + int(np.ceil((len(sig) - flen) / step))
    sig = np.concatenate([sig, np.zeros(max(0, (n - 1) * step + flen - len(sig)))])
    idx = np.arange(flen)[None, :] + step * np.arange(n)[:, None]
    frames = sig[idx]
    pspec = np.abs(np.fft.rfft(frames, nfft)) ** 2 / nfft
    energy = pspec.sum(1)
    energy[energy == 0] = np.finfo(float).eps
    mels = np.linspace(_mel(0), _mel(rate / 2), nfilt + 2)
    bins = np.floor((nfft + 1) * _hz(mels) / rate).astype(int)
    fb = np.zeros((nfilt, nfft // 2 + 1))
    for j in range(nfilt):
        for i in range(bins[j], bins[j + 1]):
            fb[j, i] = (i - bins[j]) / (bins[j + 1] - bins[j])
        for i in range(bins[j + 1], bins[j + 2]):
            fb[j, i] = (bins[j + 2] - i) / (bins[j + 2] - bins[j + 1])
    feat = pspec @ fb.T
    feat[feat == 0] = np.finfo(float).eps
    feat = np.log(feat)
    k = np.arange(nfilt)
    dct = np.cos(np.pi / nfilt * (k[None, :] + 0.5) * np.arange(13)[:, None]) * np.sqrt(2.0 / nfilt)
    dct[0] /= np.sqrt(2)
    c = feat @ dct.T
    c *= 1 + 11 * np.sin(np.pi * np.arange(13) / 22)
    c[:, 0] = np.log(energy)
    return c.astype(np.float32)


# ---------------------------------------------------------------------------- one clip
@dataclass
class ClipResult:
    offset: int                    # frames; positive = the sound comes early (SyncNet's sign)
    confidence: float
    curve: np.ndarray = field(repr=False)   # mean distance for each shift -VSHIFT..+VSHIFT


def clip_offset(net: SyncNet, faces: np.ndarray, audio: np.ndarray, cancel=None,
                progress: Callable[[float], None] | None = None) -> ClipResult | None:
    """faces: (T, 224, 224, 3) BGR uint8 at 25 fps; audio: int16 16 kHz mono of the same span."""
    cc = mfcc(audio).T                                   # (13, frames at 100 / s)
    n = min(len(faces), cc.shape[1] // 4) - 5
    if n < VSHIFT * 2:
        return None
    vid = np.empty((n, 1024), np.float32)
    batch = 8
    for i in range(0, n, batch):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        j = min(n, i + batch)
        x = np.stack([faces[t:t + 5] for t in range(i, j)]).astype(np.float32)   # (b, 5, H, W, 3)
        x = x.transpose(0, 1, 4, 2, 3).reshape(j - i, 15, 224, 224)
        vid[i:j] = net.video(x)
        if progress:
            progress(j / n)
    aud = net.audio(np.stack([cc[None, :, t * 4:t * 4 + 20] for t in range(n)]))
    pad = np.pad(aud, ((VSHIFT, VSHIFT), (0, 0)))
    d = np.stack([np.linalg.norm(vid[i][None] - pad[i:i + 2 * VSHIFT + 1] + 1e-6, axis=1) for i in range(n)])
    curve = d.mean(0)
    k = int(np.argmin(curve))
    # SyncNet's own sign: "offset = vshift - minidx" (positive: the sound comes early)
    return ClipResult(VSHIFT - k, float(np.median(curve) - curve[k]), curve)


def _refine(curve: np.ndarray, k: int) -> float:
    """The best shift between whole frames: the bottom of a parabola through the minimum and its neighbours."""
    if 0 < k < len(curve) - 1:
        a, b, c = curve[k - 1], curve[k], curve[k + 1]
        den = a - 2 * b + c
        if den > 1e-9:
            return k + float(np.clip(0.5 * (a - c) / den, -0.5, 0.5))
    return float(k)


# ---------------------------------------------------------------------------- downloads
FACE_URL = ("https://raw.githubusercontent.com/opencv/opencv/4.x/data/haarcascades/"
            "haarcascade_frontalface_default.xml")
FILES = {   # name: (url, sha256, about how big)
    "syncnet_v2.model": (WEIGHTS_URL, "961e8696f888fce4f3f3a6c3d5b3267cf5b343100b238e79b2659bff2c605442", WEIGHTS_SIZE),
    "haarcascade_frontalface_default.xml": (FACE_URL, "0f7d4527844eb514d4a4948e822da90fbb16a34a0bbbbc6adc6498747a5aafb0",
                                            930127),
}


def model_dir() -> Path:
    from .ffmpeg_tools import local_data_dir
    return local_data_dir() / "lipsync"


def installed() -> bool:
    return all((model_dir() / n).is_file() for n in FILES)


PARTS = 8                      # parallel connections for the big file (Oxford's server is slow per connection)


def download(log: Callable[[str], None] = print, on_progress: Callable[[float], None] | None = None,
             cancel=None) -> None:
    """Fetch the SyncNet weights and the face finder once (about 53 MB), checked against known hashes."""
    import hashlib
    import threading
    import requests
    d = model_dir()
    d.mkdir(parents=True, exist_ok=True)
    todo = [(n, *v) for n, v in FILES.items() if not (d / n).is_file()]
    total = sum(v[3] for v in todo) or 1
    lock = threading.Lock()
    state = {"done": 0}

    def got(n):
        with lock:
            state["done"] += n
            if on_progress:
                on_progress(min(1.0, state["done"] / total))

    def fetch(url, tmp, start=None, end=None):
        """One piece (bytes start..end) or the whole file, written in place."""
        headers = {"Range": f"bytes={start}-{end}"} if start is not None else {}
        with requests.get(url, stream=True, timeout=(20, 120), headers=headers) as r:
            r.raise_for_status()
            if start is not None and r.status_code != 206:
                raise RuntimeError("the server ignored the byte range")
            with open(tmp, "r+b") as f:
                f.seek(start or 0)
                for chunk in r.iter_content(256 * 1024):
                    if cancel is not None and cancel.is_set():
                        raise Cancelled()
                    f.write(chunk)
                    got(len(chunk))

    for name, url, sha, size in todo:
        tmp = d / (name + ".part")
        try:
            with open(tmp, "wb") as f:
                f.truncate(size)
            parts = PARTS if size > 8 * 2**20 else 1
            if parts > 1:
                from concurrent.futures import ThreadPoolExecutor
                step = -(-size // parts)
                ranges = [(i, min(size, i + step) - 1) for i in range(0, size, step)]
                before = state["done"]
                try:
                    with ThreadPoolExecutor(parts) as ex:
                        for fut in [ex.submit(fetch, url, tmp, a, b) for a, b in ranges]:
                            fut.result()
                except Cancelled:
                    raise
                except Exception as e:                       # no ranges after all: one connection
                    log(f"Lip sync: parallel download didn't work ({e}); using one connection")
                    with lock:
                        state["done"] = before
                    with open(tmp, "wb"):
                        pass
                    fetch(url, tmp)
            else:
                with open(tmp, "wb"):
                    pass
                fetch(url, tmp)
            h = hashlib.sha256()
            with open(tmp, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() != sha:
                raise RuntimeError(f"{name} didn't download correctly (its checksum doesn't match)")
            tmp.replace(d / name)
            log(f"Lip sync: downloaded {name} ({(d / name).stat().st_size / 2**20:.1f} MiB)")
        except requests.RequestException as e:
            raise RuntimeError(f"Downloading {name} failed: {e}") from e
        finally:
            tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------------------- face finder
class FaceFinder:
    """OpenCV's classic frontal-face cascade (Viola-Jones, Lienhart's 24×24 Haar model) evaluated
    with numpy, so no OpenCV is needed. Plenty for "is there a big face, and where"."""

    def __init__(self, xml_path: str | Path):
        import xml.etree.ElementTree as ET
        root = ET.parse(str(xml_path)).getroot().find("cascade")
        self.size = int(root.findtext("width"))
        feats = [[[float(v) for v in r.text.split()] for r in f.find("rects")] for f in root.find("features")]
        self.stages = []
        for st in root.find("stages"):
            thr = float(st.findtext("stageThreshold"))
            ws = list(st.find("weakClassifiers"))
            k = len(ws)
            # every weak classifier as up to 3 weighted rectangles, padded with zero-weight ones
            r = np.zeros((k, 3, 5))
            t, left, right = np.zeros(k), np.zeros(k), np.zeros(k)
            for i, w in enumerate(ws):
                nodes = w.findtext("internalNodes").split()
                leaves = [float(v) for v in w.findtext("leafValues").split()]
                for j, rect in enumerate(feats[int(nodes[2])]):
                    r[i, j] = rect
                t[i], left[i], right[i] = float(nodes[3]), leaves[0], leaves[1]
            ri = r[..., :4].astype(np.int64)
            self.stages.append((thr, ri[..., 0], ri[..., 1], ri[..., 2], ri[..., 3], r[..., 4], t, left, right))

    def _level(self, g: np.ndarray, step: int):
        h, w = g.shape
        s = self.size
        ii = np.zeros((h + 1, w + 1), np.float64)
        ii[1:, 1:] = g.cumsum(0).cumsum(1)
        sq = np.zeros((h + 1, w + 1), np.float64)
        sq[1:, 1:] = (g * g).cumsum(0).cumsum(1)
        ys, xs = np.mgrid[0:h - s + 1:step, 0:w - s + 1:step]
        y, x = ys.ravel(), xs.ravel()
        if not len(y):
            return y, x

        def box(t, yy, xx, rh, rw):
            return t[yy + rh, xx + rw] - t[yy, xx + rw] - t[yy + rh, xx] + t[yy, xx]
        area = (s - 2) * (s - 2)
        vs, vq = box(ii, y + 1, x + 1, s - 2, s - 2), box(sq, y + 1, x + 1, s - 2, s - 2)
        nf = area * vq - vs * vs
        nf = np.where(nf > 0, np.sqrt(np.maximum(nf, 0)), 1.0)
        flat = ii.ravel()
        stride = w + 1
        for thr, rx, ry, rw, rh, wt, t, left, right in self.stages:
            base = (y * stride + x)[:, None, None]                    # (windows, weak, rect)
            a = base + ry * stride + rx
            v = (flat[a + rh * stride + rw] - flat[a + rw] - flat[a + rh * stride] + flat[a]) * wt
            v = v.sum(2)
            total = np.where(v < t * nf[:, None], left, right).sum(1)
            keep = total >= thr
            y, x, nf = y[keep], x[keep], nf[keep]
            if not len(y):
                break
        return y, x

    def find(self, gray: np.ndarray, min_size: int = 30, scale: float = 1.2, neighbours: int = 3) -> list:
        """[(x, y, w, h)] of faces in a grayscale image, biggest first."""
        from PIL import Image
        g = gray.astype(np.float64)
        h, w = g.shape
        hits = []
        f = max(1.0, min_size / self.size)
        while h / f >= self.size and w / f >= self.size:
            sw, sh = int(round(w / f)), int(round(h / f))
            lv = np.asarray(Image.fromarray(gray).resize((sw, sh), Image.BILINEAR), np.float64) if f > 1 else g
            ys, xs = self._level(lv, 1 if f > 2 else 2)
            s = self.size * f
            hits += [(xx * f, yy * f, s, s) for yy, xx in zip(ys, xs)]
            f *= scale
        return _group(hits, neighbours)


def _group(rects: list, neighbours: int, eps: float = 0.2) -> list:
    """OpenCV's groupRectangles: merge overlapping hits, keep clusters with more than ``neighbours``."""
    n = len(rects)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(n):
        for j in range(i + 1, n):
            a, b = rects[i], rects[j]
            d = eps * (min(a[2], b[2]) + min(a[3], b[3])) * 0.5
            if (abs(a[0] - b[0]) <= d and abs(a[1] - b[1]) <= d and abs(a[0] + a[2] - b[0] - b[2]) <= d
                    and abs(a[1] + a[3] - b[1] - b[3]) <= d):
                parent[find(i)] = find(j)
    groups: dict = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(rects[i])
    out = [tuple(np.mean(g, axis=0)) + (len(g),) for g in groups.values() if len(g) > neighbours]
    out.sort(key=lambda r: -r[2])
    return [r[:4] for r in out]


# ---------------------------------------------------------------------------- a whole movie
@dataclass
class SyncResult:
    delay_ms: float | None = None       # delay the sound this much to fix it (negative: play it earlier)
    scenes: list = field(default_factory=list)     # (time, frames offset, confidence) for each scene checked
    agreeing: int = 0
    reason: str = ""
    deep: bool = False
    seconds: float = 0.0                # how long the check took
    probe_seconds: float = 0.0          # ...of which finding the scenes
    tried: int = 0                      # scenes actually compared

    @property
    def found(self) -> bool:
        return self.delay_ms is not None


@dataclass
class ScanPlan:
    """How hard to look. The quick check stops once 4 scenes agree; the deep scan looks much
    further (smaller faces, more and longer scenes) and also pools the evidence of all scenes."""
    probes: int = 48                    # frames looked at to find faces
    spacing: float = 30.0               # seconds between scenes
    max_scenes: int = 8
    scene_seconds: float = SCENE_SECONDS
    probe_face: float = 0.16            # smallest face looked for, as a share of the picture's height
    track_face: float = 0.14
    min_track: float = 3.0              # seconds a face has to stay on screen
    stop_early: bool = True


QUICK = ScanPlan()
DEEP = ScanPlan(probes=160, spacing=12.0, max_scenes=24, scene_seconds=10.0, probe_face=0.11, track_face=0.09,
                min_track=2.0, stop_early=False)
POOLED_CONF = 0.6                   # deep scan: the pooled curve's dip must stand out at least this much...
POOLED_CHANCE = 0.005               # ...and that many scenes agreeing must be less likely than this by luck
EDGE = 2                            # a best match within this many frames of ±VSHIFT means "no match"


def deep_estimate(quick: SyncResult) -> float:
    """Seconds a deep scan will take at most, judging by how long the quick check took on this PC."""
    scene = (quick.seconds - quick.probe_seconds) / quick.tried if quick.tried else 9.0
    return (quick.probe_seconds * DEEP.probes / QUICK.probes
            + DEEP.max_scenes * scene * DEEP.scene_seconds / QUICK.scene_seconds)


def _frames(ffmpeg: str, path: str, start: float, length: float, height: int, gray: bool, a_index=None,
            fps: int | None = FPS) -> np.ndarray:
    pix = "gray" if gray else "bgr24"
    vf = (f"fps={fps}," if fps else "") + f"scale=-2:{height}:flags=area"
    cmd = [ffmpeg, "-nostdin", "-v", "error", "-ss", f"{start:.3f}", "-i", path, "-t", f"{length:.3f}",
           "-map", "0:v:0", "-vf", vf, "-pix_fmt", pix, "-f", "rawvideo", "-"]
    probe = subprocess.run(cmd, capture_output=True, timeout=300, creationflags=_NO_WINDOW).stdout
    return probe


def _video(ffmpeg: str, path: str, start: float, length: float, height: int, width: int, gray: bool,
           fps: int | None = FPS) -> np.ndarray:
    raw = _frames(ffmpeg, path, start, length, height, gray, fps=fps)
    ch = 1 if gray else 3
    n = len(raw) // (height * width * ch)
    a = np.frombuffer(raw[:n * height * width * ch], np.uint8)
    return a.reshape((n, height, width) if gray else (n, height, width, ch))


def _audio(ffmpeg: str, path: str, start: float, length: float, a_index=None) -> np.ndarray:
    amap = f"0:{a_index}" if a_index is not None else "0:a:0"
    cmd = [ffmpeg, "-nostdin", "-v", "error", "-ss", f"{start:.3f}", "-i", path, "-t", f"{length:.3f}",
           "-map", amap, "-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"]
    raw = subprocess.run(cmd, capture_output=True, timeout=300, creationflags=_NO_WINDOW).stdout
    return np.frombuffer(raw[:len(raw) // 2 * 2], np.int16)


def _crop(frame: np.ndarray, box, cs: float = 0.4) -> np.ndarray:
    """SyncNet's face crop: a square a bit wider than the face and reaching down past the chin."""
    from PIL import Image
    x, y, w, h = box
    bs = max(w, h) / 2 * 1.1          # the Haar box is a little tighter than the detector SyncNet used
    bsi = int(bs * (1 + 2 * cs))
    pad = np.pad(frame, ((bsi, bsi), (bsi, bsi), (0, 0)), constant_values=110)
    my, mx = y + h / 2 + bsi, x + w / 2 + bsi
    c = pad[int(my - bs):int(my + bs * (1 + 2 * cs)), int(mx - bs * (1 + cs)):int(mx + bs * (1 + cs))]
    return np.asarray(Image.fromarray(c).resize((224, 224), Image.BILINEAR))


def _track(finder: FaceFinder, gray: np.ndarray, every: int, min_size: int):
    """The longest stretch where one face stays put (no cut, no jump): (first, last, boxes per frame)."""
    samples = list(range(0, len(gray), every))
    boxes = []
    for i in samples:
        f = finder.find(gray[i], min_size=min_size)
        boxes.append(f[0] if f else None)
    best, run = (0, -1), []
    for si, b in enumerate(boxes):
        prev = boxes[run[-1]] if run else None
        ok = b is not None and (prev is None or (
            abs(b[0] + b[2] / 2 - prev[0] - prev[2] / 2) < 0.35 * prev[2]
            and abs(b[1] + b[3] / 2 - prev[1] - prev[3] / 2) < 0.35 * prev[3]
            and 0.75 < b[2] / prev[2] < 1.33))
        if ok:
            run.append(si)
        else:
            run = [si] if b is not None else []
        if run and len(run) > best[1] - best[0] + 1:
            best = (run[0], run[-1])
    if best[1] < best[0]:
        return None
    s0, s1 = best
    first, last = samples[s0], min(len(gray) - 1, samples[s1] + every - 1)
    known_t = np.array(samples[s0:s1 + 1], float)
    known = np.array([boxes[i] for i in range(s0, s1 + 1)], float)
    t = np.arange(first, last + 1)
    per = np.stack([np.interp(t, known_t, known[:, k]) for k in range(4)], 1)
    return first, last, per


def find_scenes(ffmpeg: str, path: str, duration: float, finder: FaceFinder, count: int = 48,
                cancel=None, progress=None, face: float = 0.16, spacing: float = 30.0) -> list[float]:
    """Times where one big face is on screen, biggest faces first, at least ``spacing`` s apart."""
    from concurrent.futures import ThreadPoolExecutor
    lo, hi = duration * 0.04, duration * 0.96
    times = [lo + (hi - lo) * (i + 0.5) / count for i in range(count)]
    h = 240

    def look(t):
        if cancel is not None and cancel.is_set():
            return t, None
        raw = _frames(ffmpeg, path, t, 0.04, h, True, fps=None)
        if not raw:
            return t, None
        w = len(raw) // h
        g = np.frombuffer(raw[:h * w], np.uint8).reshape(h, w)
        f = finder.find(g, min_size=int(h * face))
        return t, (f[0][2] / h if f else None)
    found = []
    with ThreadPoolExecutor(4) as ex:
        for i, (t, size) in enumerate(ex.map(look, times)):
            if progress:
                progress((i + 1) / len(times))
            if size:
                found.append((size, t))
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    found.sort(reverse=True)
    picked: list[float] = []
    for _s, t in found:
        if all(abs(t - p) >= spacing for p in picked):
            picked.append(t)
    return picked


def measure(ffmpeg: str, path: str, duration: float, a_index=None, log: Callable[[str], None] = print,
            progress: Callable[[float], None] | None = None, cancel=None, deep: bool = False) -> SyncResult:
    """How far the sound is off, from close-ups of people talking. Only answers when the scenes agree."""
    import time
    t0 = time.monotonic()
    plan = DEEP if deep else QUICK
    d = model_dir()
    net = SyncNet(read_weights(d / "syncnet_v2.model"))
    finder = FaceFinder(d / "haarcascade_frontalface_default.xml")
    prog = progress or (lambda _p: None)
    share = 0.15 if not deep else 0.2
    scenes = find_scenes(ffmpeg, path, duration, finder, plan.probes, cancel, lambda p: prog(share * p),
                         plan.probe_face, plan.spacing)
    res = SyncResult(deep=deep)
    res.probe_seconds = time.monotonic() - t0
    if not scenes:
        res.reason = "no close-ups of a face to check"
        res.seconds = time.monotonic() - t0
        return res
    log(f"Lip sync{' (deep scan)' if deep else ''}: {len(scenes)} scene(s) with a face found, "
        f"checking up to {plan.max_scenes}")
    good, curves = [], []
    tried = 0
    todo = scenes[:plan.max_scenes * 2]            # some won't have a face that stays put
    for k, t in enumerate(todo):
        if tried >= plan.max_scenes:
            break
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        prog(share + (1 - share) * max(tried / plan.max_scenes, k / len(todo)))
        start = max(0.0, t - plan.scene_seconds / 2)
        h = 360
        raw_probe = _frames(ffmpeg, path, start, 0.04, h, True, fps=None)
        if not raw_probe:
            continue
        w = len(raw_probe) // h
        frames = _video(ffmpeg, path, start, plan.scene_seconds, h, w, gray=False)
        if len(frames) < 50:
            continue
        gray = (frames[..., 0] * 0.114 + frames[..., 1] * 0.587 + frames[..., 2] * 0.299).astype(np.uint8)
        tr = _track(finder, gray, 3 if deep else 5, int(h * plan.track_face))
        if tr is None or tr[1] - tr[0] + 1 < plan.min_track * FPS:
            log(f"  {_ts(t)}: the face doesn't stay on screen long enough")
            continue
        tried += 1
        first, last, boxes = tr
        faces = np.stack([_crop(frames[i], boxes[i - first]) for i in range(first, last + 1)])
        del frames, gray
        audio = _audio(ffmpeg, path, start + first / FPS, (last - first + 1) / FPS, a_index)
        base = share + (1 - share) * (tried - 1) / plan.max_scenes
        r = clip_offset(net, faces, audio, cancel, lambda p: prog(base + (1 - share) / plan.max_scenes * p))
        if r is None:
            continue
        frac = VSHIFT - _refine(r.curve, VSHIFT - r.offset)
        res.scenes.append((start + first / FPS, frac, r.confidence))
        curves.append((r.curve, len(faces)))
        log(f"  {_ts(start + first / FPS)}: sound {_describe(frac * 1000 / FPS)} (confidence {r.confidence:.1f})")
        if r.confidence >= MIN_SCENE_CONF:
            good.append((frac, r.confidence))
        # enough scenes already agree confidently: no need to look further
        if plan.stop_early and len(good) >= MIN_SCENES + 1 and _agree(good)[0] >= MIN_SCENES + 1:
            break
    prog(1.0)
    res.tried = tried
    res.seconds = time.monotonic() - t0
    n, value = _agree(good)
    res.agreeing = n
    if n >= MIN_SCENES:
        res.delay_ms = round(value * 1000 / FPS / 5) * 5
        return res
    if deep and len(curves) >= MIN_SCENES + 2:
        pooled = _pooled(curves)
        if pooled is not None:
            frac, conf, n_near = pooled
            log(f"  all {len(curves)} scenes together: sound {_describe(frac * 1000 / FPS)} "
                f"(confidence {conf:.1f}, {n_near} scenes point the same way)")
            usable = sum(1 for c, _n in curves if EDGE <= int(np.argmin(c)) <= 2 * VSHIFT - EDGE)
            chance = _chance(n_near, usable)
            log(f"  (odds of that many scenes agreeing by luck: {chance:.4f})")
            if (abs(frac) <= VSHIFT - EDGE and conf >= POOLED_CONF and n_near >= MIN_SCENES
                    and chance < POOLED_CHANCE):
                res.delay_ms = round(frac * 1000 / FPS / 5) * 5
                res.agreeing = n_near
                return res
    res.reason = (f"only {len(good)} of {len(res.scenes)} scene(s) gave a clear match" if res.scenes else
                  "no scene with a face that stays on screen")
    if len(good) >= MIN_SCENES:
        res.reason = "the scenes don't agree with each other"
    return res


def _pooled(curves: list):
    """Every scene's distance curve averaged (weighted by its length): weak scenes that point the same
    way add up, while scenes that point at random cancel out. (offset frames, confidence, how many
    scenes have their own best match within a frame of it)."""
    tot = sum(n for _c, n in curves)
    if not tot:
        return None
    # each scene's curve relative to its own typical distance, so a noisy scene doesn't dominate
    rel = sum((c - np.median(c)) * n for c, n in curves) / tot
    k = int(np.argmin(rel))
    frac = VSHIFT - _refine(rel, k)
    spread = np.median(np.abs(rel - np.median(rel))) * 1.4826 + 1e-9
    conf = float((np.median(rel) - rel[k]) / spread) / 4          # ≈ the per-scene scale
    near = sum(1 for c, _n in curves if abs(int(np.argmin(c)) - k) <= 1
               and EDGE <= int(np.argmin(c)) <= 2 * VSHIFT - EDGE)
    return frac, conf, near


def _chance(k: int, n: int) -> float:
    """How likely k or more of n scenes land within a frame of one offset by luck (each scene's best
    match falling anywhere in the non-edge range)."""
    from math import comb
    if n <= 0 or k <= 0:
        return 1.0
    p = 3 / (2 * VSHIFT + 1 - 2 * EDGE)
    return sum(comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k, n + 1))


def _agree(good: list) -> tuple[int, float]:
    """The largest group of scene offsets within a frame of each other, and their weighted average."""
    best = (0, 0.0)
    for f, _c in good:
        grp = [(g, c) for g, c in good if abs(g - f) <= 1.0]
        if len(grp) > best[0]:
            wsum = sum(c for _g, c in grp)
            best = (len(grp), sum(g * c for g, c in grp) / wsum)
    return best


def _describe(ms: float) -> str:
    """SyncNet offset in ms (positive: the sound comes early) in words."""
    if abs(ms) < 20:
        return "in sync"
    return f"{abs(ms):.0f} ms {'early' if ms > 0 else 'late'}"


def _ts(t: float) -> str:
    t = int(t)
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}"
