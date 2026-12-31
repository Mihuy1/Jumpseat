# Agent Guidelines

- **Vocabulary:** Use the canonical terms from `GLOSSARY.md` (`Speech model`, `Request`, `Action`, `Current window`, `Approval mode`) in user-facing copy, docs, and new public names.
- **Documentation:** Update affected files in `docs/` (and `README.md` / screenshots if tabs or layout change) in the same change.
- **Tests:** While working, run only the affected test files. Run everything once at the end with `uv run pytest -n 6`. Never use `-n` with `-m live`.
- **Slow pages and click times:** Use or extend `evals/real/loading.py` instead of writing a new script.
