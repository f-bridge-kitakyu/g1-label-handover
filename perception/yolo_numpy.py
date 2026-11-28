"""YOLO11（ultralytics で学習した .pt）を、torch も ultralytics も使わずに NumPy だけで動かす

なぜ: このリポジトリの環境（NumPy・OpenCV）のまま、チームで学習した重みを使うため。
ライブラリを足さないので、ライブラリの確かめ（/install）も要らない。1 枚 0.2 秒ほど（640）。

読み込みの安全: .pt は pickle だが、ふつうに読み込む（torch.load）と中のコードが動いてしまう。
ここでは読み込んでよい名前（torch と ultralytics の部品の名前）だけを、中身を持つだけの入れ物にして読む。
それ以外の名前が入っていたら、読み込まずに止める。

対応している部品: Conv / DWConv / Conv2d / Bottleneck / C3k2 / C3k / SPPF / C2PSA / PSABlock /
Attention / Upsample / Concat / Detect（YOLO11 の検出モデル）
出力は ONNX に書き出したときと同じ (1, 4 + 種類の数, N)。cx, cy, w, h は入力画像の画素。
NumpyYoloModel は ultralytics の YOLO と同じく predict() で使えるので、perception/yolo_detector.py の
YoloPartDetector（backend: numpy）から、そのまま使える。
"""

import collections
import io
import pickle
import zipfile
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

DTYPES = {
    "FloatStorage": np.float32,
    "HalfStorage": np.float16,
    "DoubleStorage": np.float64,
    "LongStorage": np.int64,
    "IntStorage": np.int32,
    "BoolStorage": np.bool_,
}
ALLOWED = ("torch.nn.modules.", "ultralytics.nn.")


class Part:
    """torch / ultralytics の部品の代わり。中身（属性）を持つだけで、コードは動かさない"""

    kind = "Part"

    def __setstate__(self, state):
        if isinstance(state, dict):
            self.__dict__.update(state)

    def sub(self, name):
        return self.__dict__["_modules"][name]

    def subs(self):
        return list(self.__dict__.get("_modules", {}).values())


_kinds: dict[str, type] = {}


def _part_class(module: str, name: str) -> type:
    key = f"{module}.{name}"
    if key not in _kinds:
        _kinds[key] = type(name, (Part,), {"kind": name})
    return _kinds[key]


def _rebuild_tensor(storage, offset, size, stride, *args):
    size = tuple(size)
    if not size:
        return storage[offset : offset + 1].reshape(())
    item = storage.itemsize
    view = np.lib.stride_tricks.as_strided(
        storage[offset:], shape=size, strides=tuple(s * item for s in stride)
    )
    return view.copy()


def _rebuild_parameter(data, *args):
    return data


class _SafeUnpickler(pickle.Unpickler):
    def __init__(self, data: bytes, zf: zipfile.ZipFile, prefix: str):
        super().__init__(io.BytesIO(data))
        self.zf, self.prefix = zf, prefix

    def find_class(self, module, name):
        if module == "torch._utils" and name == "_rebuild_tensor_v2":
            return _rebuild_tensor
        if module == "torch._utils" and name == "_rebuild_parameter":
            return _rebuild_parameter
        if module == "collections" and name == "OrderedDict":
            return collections.OrderedDict
        if module in ("__builtin__", "builtins") and name == "set":
            return set
        if module == "torch" and name in DTYPES:
            return name
        if module == "torch" and name == "Size":
            return tuple
        if module.startswith(ALLOWED):
            return _part_class(module, name)
        raise pickle.UnpicklingError(
            f"読み込みを許可していないものが入っています: {module}.{name}"
        )

    def persistent_load(self, pid):
        _, storage_type, key, _, numel = pid
        raw = self.zf.read(f"{self.prefix}/data/{key}")
        return np.frombuffer(raw, dtype=DTYPES[storage_type])[: int(numel)]


def load_checkpoint(path: str | Path) -> dict:
    """.pt を安全に読む（コードは動かさない）"""
    with zipfile.ZipFile(path) as zf:
        pkl = next(n for n in zf.namelist() if n.endswith("data.pkl"))
        return _SafeUnpickler(zf.read(pkl), zf, pkl.rsplit("/", 1)[0]).load()


# ---- 計算 ----


def _silu(x):
    return x * (
        0.5 * (1.0 + np.tanh(0.5 * x))
    )  # x * sigmoid(x)（大きな値でもあふれない形）


def _sigmoid(x):
    return 0.5 * (1.0 + np.tanh(0.5 * x))


def _softmax(x, axis):
    e = np.exp(x - x.max(axis, keepdims=True))
    return e / e.sum(axis, keepdims=True)


def _maxpool(x, k, p):
    xp = np.pad(x, ((0, 0), (p, p), (p, p)), constant_values=-np.inf)
    return sliding_window_view(xp, (k, k), axis=(1, 2)).max(axis=(3, 4))


class Yolo:
    """YOLO11 の検出モデル。Yolo(path)(画像 (3, H, W)、0〜1、RGB) → (1, 4 + 種類の数, N)"""

    def __init__(self, path: str | Path):
        ckpt = load_checkpoint(path)
        self.model = ckpt.get("ema") or ckpt["model"]
        self.names = [self.model.names[i] for i in sorted(self.model.names)]
        self.layers = self.model.sub("model").subs()
        self._cache: dict[int, tuple] = {}

    # ---- 畳み込み ----
    def _conv_weights(self, part):
        """Conv（畳み込み + BatchNorm）は 1 つにまとめる。Conv2d はそのまま"""
        key = id(part)
        if key not in self._cache:
            if part.kind == "Conv2d":
                w = part._parameters["weight"].astype(np.float32)
                b = part._parameters.get("bias")
                self._cache[key] = (
                    w,
                    None if b is None else b.astype(np.float32),
                    part,
                )
            else:
                conv, bn = part.sub("conv"), part.sub("bn")
                w = conv._parameters["weight"].astype(np.float32)
                g = bn._parameters["weight"].astype(np.float32)
                beta = bn._parameters["bias"].astype(np.float32)
                mean = bn._buffers["running_mean"].astype(np.float32)
                var = bn._buffers["running_var"].astype(np.float32)
                s = g / np.sqrt(var + bn.eps)
                self._cache[key] = (w * s[:, None, None, None], beta - mean * s, conv)
        return self._cache[key]

    @staticmethod
    def _conv2d(x, w, b, c):
        (kh, kw), (sh, sw), (ph, pw), groups = (
            c.kernel_size,
            c.stride,
            c.padding,
            c.groups,
        )
        if ph or pw:
            x = np.pad(x, ((0, 0), (ph, ph), (pw, pw)))
        ch, out_ch = x.shape[0], w.shape[0]
        if kh == kw == 1 and groups == 1:
            xs = x[:, ::sh, ::sw]
            y = (w.reshape(out_ch, ch) @ xs.reshape(ch, -1)).reshape(
                out_ch, *xs.shape[1:]
            )
        else:
            win = sliding_window_view(x, (kh, kw), axis=(1, 2))[:, ::sh, ::sw]
            ho, wo = win.shape[1], win.shape[2]
            if groups == 1:
                cols = np.ascontiguousarray(win.transpose(0, 3, 4, 1, 2)).reshape(
                    -1, ho * wo
                )
                y = (w.reshape(out_ch, -1) @ cols).reshape(out_ch, ho, wo)
            elif groups == ch == out_ch:  # 1 チャンネルずつ（DWConv）
                y = np.einsum("chwkl,ckl->chw", win, w[:, 0], optimize=True)
            else:
                raise NotImplementedError(
                    f"groups={groups} の畳み込みには対応していません"
                )
        if b is not None:
            y = y + b[:, None, None]
        return y.astype(np.float32, copy=False)

    # ---- 部品ごとの計算 ----
    def _run(self, part, x):
        k = part.kind
        if k in ("Conv", "DWConv", "Conv2d"):
            w, b, c = self._conv_weights(part)
            y = self._conv2d(x, w, b, c)
            if k != "Conv2d" and part.sub("act").kind == "SiLU":
                y = _silu(y)
            return y
        if k == "Sequential":
            for sub in part.subs():
                x = self._run(sub, x)
            return x
        if k == "Bottleneck":
            y = self._run(part.sub("cv2"), self._run(part.sub("cv1"), x))
            return x + y if part.add else y
        if k == "C3k2":
            y = self._run(part.sub("cv1"), x)
            ys = [y[: part.c], y[part.c :]]
            for sub in part.sub("m").subs():
                ys.append(self._run(sub, ys[-1]))
            return self._run(part.sub("cv2"), np.concatenate(ys, 0))
        if k == "C3k":
            a = self._run(part.sub("m"), self._run(part.sub("cv1"), x))
            b = self._run(part.sub("cv2"), x)
            return self._run(part.sub("cv3"), np.concatenate([a, b], 0))
        if k == "SPPF":
            ys = [self._run(part.sub("cv1"), x)]
            pool = part.sub("m")
            for _ in range(getattr(part, "n", 3)):
                ys.append(_maxpool(ys[-1], pool.kernel_size, pool.padding))
            y = self._run(part.sub("cv2"), np.concatenate(ys, 0))
            return x + y if getattr(part, "add", False) else y
        if k == "C2PSA":
            y = self._run(part.sub("cv1"), x)
            a, b = y[: part.c], self._run(part.sub("m"), y[part.c :])
            return self._run(part.sub("cv2"), np.concatenate([a, b], 0))
        if k == "PSABlock":
            a = self._run(part.sub("attn"), x)
            x = x + a if part.add else a
            f = self._run(part.sub("ffn"), x)
            return x + f if part.add else f
        if k == "Attention":
            ch, h, w = x.shape
            nh, kd, hd = part.num_heads, part.key_dim, part.head_dim
            qkv = self._run(part.sub("qkv"), x).reshape(nh, 2 * kd + hd, h * w)
            q, key, v = qkv[:, :kd], qkv[:, kd : 2 * kd], qkv[:, 2 * kd :]
            att = _softmax((q.transpose(0, 2, 1) @ key) * part.scale, axis=-1)
            y = (v @ att.transpose(0, 2, 1)).reshape(ch, h, w)
            y = y + self._run(part.sub("pe"), v.reshape(ch, h, w))
            return self._run(part.sub("proj"), y)
        if k == "Upsample":
            s = int(part.scale_factor)
            return x.repeat(s, 1).repeat(s, 2)
        raise NotImplementedError(f"{k} には対応していません")

    def _detect(self, head, feats):
        outs, anchors, strides = [], [], []
        for i, f in enumerate(feats):
            box = self._run(head.sub("cv2").subs()[i], f)
            cls = self._run(head.sub("cv3").subs()[i], f)
            _, h, w = f.shape
            outs.append(np.concatenate([box, cls], 0).reshape(head.no, h * w))
            gy, gx = np.meshgrid(np.arange(h) + 0.5, np.arange(w) + 0.5, indexing="ij")
            anchors.append(np.stack([gx.ravel(), gy.ravel()], 0))
            strides.append(np.full(h * w, float(head.stride[i])))
        out = np.concatenate(outs, 1)
        anchor, stride = np.concatenate(anchors, 1), np.concatenate(strides)
        rm = head.reg_max
        dist = _softmax(out[: 4 * rm].reshape(4, rm, -1), axis=1)  # DFL
        bins = (
            head.sub("dfl")
            .sub("conv")
            ._parameters["weight"]
            .astype(np.float32)
            .reshape(rm)
        )
        d = np.einsum("abn,b->an", dist, bins)
        x1y1, x2y2 = anchor - d[:2], anchor + d[2:]
        xywh = np.concatenate([(x1y1 + x2y2) / 2, x2y2 - x1y1], 0) * stride
        return np.concatenate([xywh, _sigmoid(out[4 * rm :])], 0)[None]

    def __call__(self, x: np.ndarray) -> np.ndarray:
        y, saved = x.astype(np.float32), {}
        for layer in self.layers:
            inp = y if layer.f == -1 else [y if j == -1 else saved[j] for j in layer.f]
            if layer.kind == "Concat":
                y = np.concatenate(inp, 0)
            elif layer.kind == "Detect":
                y = self._detect(layer, inp)
            else:
                y = self._run(layer, inp)
            saved[layer.i] = y
        return y


# ---- ultralytics の YOLO と同じ使い方にする（perception/yolo_detector.py から使う） ----


def letterbox(image: np.ndarray, size: int = 640, stride: int = 32):
    """縦横比を保って size に縮め、縦横を stride の倍数にして灰色で埋める（ultralytics と同じ）
    戻り値: (画像, 倍率, (左の余白, 上の余白))"""
    import cv2

    h, w = image.shape[:2]
    r = min(size / h, size / w)
    nw, nh = round(w * r), round(h * r)
    cw, ch = -(-nw // stride) * stride, -(-nh // stride) * stride
    px, py = (cw - nw) // 2, (ch - nh) // 2
    canvas = np.full((ch, cw, 3), 114, np.uint8)
    canvas[py : py + nh, px : px + nw] = cv2.resize(
        image, (nw, nh), interpolation=cv2.INTER_LINEAR
    )
    return canvas, r, (px, py)


def decode(output: np.ndarray, conf: float, scale: float, pad, classes=None, iou=0.45):
    """出力 (1, 4+種類の数, N) を、(種類の番号, 確かさ, [x1, y1, x2, y2]) の並びにする
    重なった枠は、種類によらず確かなほうだけ残す（同じ物を 2 つと数えないため）"""
    import cv2

    pred = np.squeeze(output, 0).T  # (N, 4 + nc)
    scores = pred[:, 4:]
    if classes is not None:  # 探す種類だけにする
        mask = np.full(scores.shape[1], -1.0, np.float32)
        mask[[c for c in classes if 0 <= c < scores.shape[1]]] = 0.0
        scores = np.where(mask >= 0, scores, 0.0)
    cls = scores.argmax(1)
    best = scores[np.arange(len(cls)), cls]
    keep = best >= conf
    if not keep.any():
        return []
    pred, cls, best = pred[keep], cls[keep], best[keep]
    cx, cy, w, h = pred[:, 0], pred[:, 1], pred[:, 2], pred[:, 3]
    px, py = pad
    x0, y0 = (cx - w / 2 - px) / scale, (cy - h / 2 - py) / scale
    rects = [[float(v) for v in r] for r in zip(x0, y0, w / scale, h / scale, strict=True)]
    idx = cv2.dnn.NMSBoxes(rects, best.astype(float).tolist(), conf, iou)
    out = []
    for i in np.array(idx).reshape(-1):
        x, y, bw, bh = rects[i]
        out.append((int(cls[i]), float(best[i]), [x, y, x + bw, y + bh]))
    return out


class _Boxes:
    def __init__(self, found):
        self.cls = np.array([f[0] for f in found], np.float32)
        self.conf = np.array([f[1] for f in found], np.float32)
        self.xyxy = np.array([f[2] for f in found], np.float32).reshape(-1, 4)


class _Result:
    def __init__(self, found, names):
        self.boxes = _Boxes(found)
        self.names = names


class NumpyYoloModel:
    """ultralytics の YOLO(weights) と同じく predict() で使える（中身は NumPy）"""

    def __init__(self, weights: str | Path, imgsz: int = 640):
        self.net = Yolo(weights)
        self.names = dict(enumerate(self.net.names))
        self.imgsz = imgsz

    def predict(self, image, conf=0.25, classes=None, verbose=False, imgsz=None, **_):
        boxed, scale, pad = letterbox(image, imgsz or self.imgsz)
        x = boxed[:, :, ::-1].transpose(2, 0, 1).astype(np.float32) / 255.0  # RGB、0〜1
        found = decode(self.net(x), conf, scale, pad, classes)
        return [_Result(found, self.names)]
