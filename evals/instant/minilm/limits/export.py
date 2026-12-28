"""Export one fine-tuned MiniLM to ONNX INT8, then check its size, speed and probabilities."""

import json
import time

import numpy as np
import onnxruntime as ort
import torch
from cleanup import selective
from fit import RUN, finetune
from onnxruntime.quantization import QuantType, quantize_dynamic
from tokenizers import Tokenizer


class Classifier(torch.nn.Module):
    def __init__(self, model, head):
        super().__init__()
        self.model, self.head = model, head

    def forward(self, input_ids, attention_mask):
        hidden = self.model(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state
        # One unpadded Request at a time, so a plain mean is the training-time pooling.
        return self.head(hidden.mean(1)).softmax(-1)


def main(seed=1):
    rows = json.loads((RUN / "rows.json").read_text())
    texts = [selective(r["text"]) for r in rows]
    y = np.array([r["label"] for r in rows])
    part = np.array([r["part"] for r in rows])
    excluded = np.array([r["excluded"] for r in rows])
    train = np.flatnonzero(np.isin(part, ("train", "added")) & ~excluded)
    kept = {}
    finetune("minilm", texts, y, train, seed, keep=kept)
    kept["tokenizer"].backend_tokenizer.save(str(RUN / "tokenizer.json"))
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
    tokenizer = Tokenizer.from_file(str(RUN / "tokenizer.json"))
    tokenizer.no_padding()
    use = np.flatnonzero(np.isin(part, ("validation", "test", "fresh")))
    for name in ("tuned", "tuned-int8"):
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        path = RUN / f"{name}.onnx"
        session = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
        prob, times = np.zeros((len(rows), len(kept["classes"]))), []
        for i in use:
            start = time.perf_counter()
            x = np.array([tokenizer.encode(texts[i]).ids], dtype=np.int64)
            prob[i] = session.run(None, {"input_ids": x, "attention_mask": np.ones_like(x)})[0][0]
            times.append(1000 * (time.perf_counter() - start))
        np.savez(RUN / f"onnx-{name}.npz", classes=kept["classes"], prob=prob)
        print(name, f"{path.stat().st_size / 1e6:.0f} MB", np.percentile(times, [50, 95]).round(2))


if __name__ == "__main__":
    main()
