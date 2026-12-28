"""Fit the arms that test whether frozen MiniLM is the limit. Saves probabilities, scores nothing.

Every arm uses the original split. Hyperparameters come from grouped folds inside the training
part, or are fixed in advance for fine-tuning. Offline only: never executes an Action.
"""

import csv
import json
import sys
import time
from pathlib import Path

import numpy as np
import torch
from cleanup import selective
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GroupKFold
from sklearn.neural_network import MLPClassifier
from threadpoolctl import threadpool_limits
from train import OUT, SEED, encoder
from transformers import AutoModel, AutoTokenizer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "expanded"))
from run import expanded, forms, original

RUN = OUT / "limits"
FRESH = Path(__file__).with_name("fresh.tsv")
DEVICE = "mps" if torch.backends.mps.is_available() else "cpu"
ALPHAS = (10, 3, 1, 0.3, 0.1, 0.03, 0.01, 0.003, 0.001)
MINILM = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
# name: (repository, revision, input prefix, pooling)
ENCODERS = {
    "minilm": (MINILM, "e8f8c211226b894fcb81acc59f3b34ba3efd5f42", "", "mean"),
    "e5-small": (
        "intfloat/multilingual-e5-small",
        "614241f622f53c4eeff9890bdc4f31cfecc418b3",
        "query: ",
        "mean",
    ),
    "mpnet": (
        "sentence-transformers/paraphrase-multilingual-mpnet-base-v2",
        "4328cf26390c98c5e3c738b4460a05b95f4911f5",
        "",
        "mean",
    ),
    "bge-m3": ("BAAI/bge-m3", "5617a9f61b028005a4858fdac845db406aefb181", "", "cls"),
}


def fresh():
    lines = list(csv.reader(FRESH.open(), delimiter="\t"))
    return [
        {"text": s, "label": row[0], "language": lang, "family": f"fresh-{i}"}
        for i, row in enumerate(lines[1:])
        for lang, s in zip(lines[0][1:], row[1:])
    ]


def parts(name):
    repo, revision, prefix, pooling = ENCODERS[name]
    tokenizer = AutoTokenizer.from_pretrained(repo, revision=revision)
    model = AutoModel.from_pretrained(repo, revision=revision, dtype=torch.float32).to(DEVICE)
    return tokenizer, model, prefix, pooling


def pooled(model, batch, pooling):
    hidden = model(**batch).last_hidden_state
    if pooling == "cls":
        return hidden[:, 0]
    mask = batch["attention_mask"].unsqueeze(-1).to(hidden.dtype)
    return (hidden * mask).sum(1) / mask.sum(1)


def frozen(name, phrases):
    tokenizer, model, prefix, pooling = parts(name)
    model.eval()
    vectors = []
    with torch.inference_mode():
        for i in range(0, len(phrases), 64):
            batch = tokenizer(
                [prefix + s for s in phrases[i : i + 64]], padding=True, return_tensors="pt"
            ).to(DEVICE)
            v = pooled(model, batch, pooling)
            vectors.append(torch.nn.functional.normalize(v, dim=1).cpu().numpy())
    return np.vstack(vectors)


def tuned(x, y, family):
    """Linear head with its regularization chosen by grouped folds of the training rows."""
    folds = list(GroupKFold(4).split(x, groups=family))

    def loss(alpha):
        total = 0.0
        for a, b in folds:
            m = LogisticRegression(alpha=alpha, max_iter=1000).fit(x[a], y[a])
            p = m.predict_proba(x[b])[np.arange(len(b)), np.searchsorted(m.classes_, y[b])]
            total -= np.log(np.clip(p, 1e-9, 1)).sum()
        return total / len(y)

    losses = {a: loss(a) for a in ALPHAS}
    best = min(losses, key=losses.get)
    return LogisticRegression(alpha=best, max_iter=1000).fit(x, y), best, losses[best]


def finetune(name, texts, y, train, seed, epochs=8, keep=None):
    """Train every layer except the word embeddings, together with a linear head."""
    torch.manual_seed(seed)
    tokenizer, model, prefix, pooling = parts(name)
    classes, target = np.unique(y, return_inverse=True)
    head = torch.nn.Linear(model.config.hidden_size, len(classes)).to(DEVICE)
    model.get_input_embeddings().weight.requires_grad_(False)
    body = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(
        [{"params": body, "lr": 5e-5}, {"params": head.parameters(), "lr": 1e-3}],
        weight_decay=0.01,
    )
    steps = epochs * -(-len(train) // 32)
    schedule = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: min((s + 1) / (0.1 * steps), (steps - s) / (0.9 * steps))
    )
    rng = np.random.default_rng(seed)

    def logits(index):
        batch = tokenizer([prefix + texts[i] for i in index], padding=True, return_tensors="pt").to(
            DEVICE
        )
        return head(torch.nn.functional.dropout(pooled(model, batch, pooling), 0.1, model.training))

    model.train()
    for _ in range(epochs):
        order = rng.permutation(train)
        for i in range(0, len(order), 32):
            index = order[i : i + 32]
            loss = torch.nn.functional.cross_entropy(
                logits(index), torch.tensor(target[index], device=DEVICE)
            )
            opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(body, 1.0)
            opt.step()
            schedule.step()
    model.eval()
    if keep is not None:
        keep.update(tokenizer=tokenizer, model=model, head=head, classes=classes)
    with torch.inference_mode():
        prob = [
            logits(range(i, min(i + 64, len(texts)))).softmax(1).cpu().numpy()
            for i in range(0, len(texts), 64)
        ]
    return classes, np.vstack(prob)


def main(wanted):
    RUN.mkdir(exist_ok=True)
    data = original()
    kept, _ = expanded(data)
    new = fresh()
    rows = data["rows"] + kept + new
    n, m = len(data["rows"]), len(kept)
    texts = [selective(r["text"]) for r in rows]
    y = np.concatenate([data["y"], [r["label"] for r in kept + new]])
    family = np.concatenate(
        [data["family"], [f"{r['language']}/{r['family']}" for r in kept + new]]
    )
    known = set().union(*(forms(r["text"]) for r in rows[: n + m]))
    repeats = [bool(forms(r["text"]) & known) for r in new]
    base = np.flatnonzero((data["part"] == "train") & ~data["excluded"])
    sets = {"original": base, "expanded": np.concatenate([base, np.arange(n, n + m)])}
    (RUN / "rows.json").write_text(
        json.dumps(
            [
                {
                    "text": r["text"],
                    "label": str(y[i]),
                    "language": r["language"],
                    "family": str(family[i]),
                    "part": str(data["part"][i]) if i < n else ("fresh" if i >= n + m else "added"),
                    "source": str(data["source"][i]) if i < n else "",
                    "excluded": bool(data["excluded"][i]) if i < n else False,
                    "repeat": i >= n + m and repeats[i - n - m],
                }
                for i, r in enumerate(rows)
            ],
            ensure_ascii=False,
        )
    )

    def save(name, classes, prob, start, **extra):
        np.savez(RUN / f"{name}.npz", classes=classes, prob=prob)
        print(name, f"{time.time() - start:.0f}s", extra, flush=True)

    if "frozen" in wanted:
        for name in ("minilm-int8", *ENCODERS):
            start = time.time()
            if name == "minilm-int8":
                encode = encoder()
                x = np.vstack([data["x"], [encode(s) for s in texts[n:]]])
            else:
                x = frozen(name, texts)
            np.save(RUN / f"{name}-vectors.npy", x)
            for size, train in sets.items():
                # One shared scale, so the same regularization grid suits every encoder.
                z = (x - x[train].mean(0)) / x[train].std() / np.sqrt(x.shape[1])
                model, alpha, loss = tuned(z[train], y[train], family[train])
                save(
                    f"{name}-linear-{size}",
                    model.classes_,
                    model.predict_proba(z),
                    start,
                    alpha=alpha,
                    loss=round(loss, 3),
                )
            if name == "minilm-int8":
                m_ = LogisticRegression(alpha=0.1, max_iter=500).fit(x[base], y[base])
                save("current", m_.classes_, m_.predict_proba(x), start)
            if name == "minilm":
                m_ = MLPClassifier((256,), alpha=1e-3, early_stopping=False, random_state=SEED)
                m_.set_params(max_iter=300).fit(z[train], y[train])
                save("minilm-mlp-expanded", m_.classes_, m_.predict_proba(z), start)
    for name in ("minilm", "e5-small"):
        if f"tune-{name}" in wanted:
            for size, train in sets.items():
                for seed in (1, 2, 3) if size == "expanded" else (1,):
                    start = time.time()
                    classes, prob = finetune(name, texts, y, train, seed)
                    save(f"{name}-tuned-{size}-{seed}", classes, prob, start)


if __name__ == "__main__":
    with threadpool_limits(limits=4, user_api="blas"):
        main(set(sys.argv[1:]))
