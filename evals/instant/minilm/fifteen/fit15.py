"""Fine-tune on the fifteen classes, export seed 1 to INT8 and choose its cutoff.

The settings are those of limits/fit.py, fixed in advance, and seed 1 is the exported one whatever
its result. Offline only: never executes an Action.
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "limits"))

import numpy as np
import onnxruntime as ort
import torch
from cleanup import selective
from export import Classifier
from fifteen.common import RUN, new_rows, old_rows
from fifteen.entry import passes
from fit import finetune
from onnxruntime.quantization import QuantType, quantize_dynamic
from score import tolerant
from tokenizers import Tokenizer


def cutoff_for(rows, classes, prob):
    """The lowest shared cutoff with at most 2% wrong among validation accepts, after safeguards."""
    pred, score = classes[prob.argmax(1)], prob.max(1)
    right = pred == np.array([r["label"] for r in rows])
    use = np.array(
        [
            r["part"] == "validation" and not r["excluded"] and passes(r["text"], str(p))
            for r, p in zip(rows, pred)
        ]
    )
    return tolerant(right, score, use)


def export(rows, texts, kept):
    """Write the INT8 model of one trained seed and return its probabilities."""
    kept["tokenizer"].backend_tokenizer.save(str(RUN / "tokenizer.json"))
    (RUN / "classes.json").write_text(json.dumps([str(c) for c in kept["classes"]]) + "\n")
    net = Classifier(kept["model"].cpu(), kept["head"].cpu()).eval()
    ids = torch.tensor([[0, 10, 11, 12, 2]])
    torch.onnx.export(
        net,
        (ids, torch.ones_like(ids)),
        str(RUN / "tuned.onnx"),
        input_names=["input_ids", "attention_mask"],
        output_names=["prob"],
        dynamic_axes={"input_ids": {1: "n"}, "attention_mask": {1: "n"}},
        opset_version=17,
        dynamo=False,
    )
    quantize_dynamic(
        RUN / "tuned.onnx", RUN / "tuned-int8.onnx", weight_type=QuantType.QInt8, per_channel=True
    )
    (RUN / "tuned.onnx").unlink()
    tokenizer = Tokenizer.from_file(str(RUN / "tokenizer.json"))
    tokenizer.no_padding()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    path = RUN / "tuned-int8.onnx"
    session = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
    prob, times = np.zeros((len(rows), len(kept["classes"]))), []
    for i, r in enumerate(rows):
        if r["part"] not in ("validation", "test", "fresh"):
            continue
        start = time.perf_counter()
        x = np.array([tokenizer.encode(texts[i]).ids], dtype=np.int64)
        prob[i] = session.run(None, {"input_ids": x, "attention_mask": np.ones_like(x)})[0][0]
        times.append(1000 * (time.perf_counter() - start))
    speed = {
        "size_mb": round(path.stat().st_size / 1e6),
        "p50_p95_ms": np.percentile(times, [50, 95]).round(2).tolist(),
    }
    (RUN / "speed.json").write_text(json.dumps(speed) + "\n")
    print("int8", speed, flush=True)
    return prob


def main():
    RUN.mkdir(parents=True, exist_ok=True)
    rows = old_rows() + new_rows()
    (RUN / "rows.json").write_text(json.dumps(rows, ensure_ascii=False))
    texts = [selective(r["text"]) for r in rows]
    y = np.array([r["label"] for r in rows])
    train = np.flatnonzero([r["part"] in ("train", "added") and not r["excluded"] for r in rows])
    print("training rows", len(train), flush=True)
    for seed in (1, 2, 3):
        start = time.time()
        kept = {} if seed == 1 else None
        classes, prob = finetune("minilm", texts, y, train, seed, keep=kept)
        np.savez(RUN / f"tuned-{seed}.npz", classes=classes, prob=prob)
        print("seed", seed, f"{time.time() - start:.0f}s", flush=True)
        if seed == 1:
            int8 = export(rows, texts, kept)
            np.savez(RUN / "int8.npz", classes=classes, prob=int8)
            cutoff = cutoff_for(rows, classes, int8)
            (RUN / "cutoff.json").write_text(json.dumps({"cutoff": cutoff}) + "\n")
            print("cutoff", cutoff, flush=True)


if __name__ == "__main__":
    main()
