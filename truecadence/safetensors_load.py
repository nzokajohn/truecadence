"""Minimal safetensors reader (format: u64 header size, JSON header, raw little-endian tensors). No code execution."""
import json, struct
import numpy as np
import torch

_DT = {"F32": np.float32, "F16": np.float16, "BF16": None, "I64": np.int64}


def load(path):
    with open(path, "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        head = json.loads(f.read(n))
        blob = f.read()
    out = {}
    for k, m in head.items():
        if k == "__metadata__":
            continue
        a, b = m["data_offsets"]
        if m["dtype"] == "BF16":
            raw = np.frombuffer(blob[a:b], np.uint16).astype(np.uint32) << 16
            arr = raw.view(np.float32)
        else:
            arr = np.frombuffer(blob[a:b], _DT[m["dtype"]])
        out[k] = torch.from_numpy(arr.reshape(m["shape"]).astype(np.float32))
    return out
