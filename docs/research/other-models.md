# Other cloud models to try, 2026-12-22

For the user, who wants to compare models. From the makers' pages and Artificial Analysis; "measured" is ours, 7 small calls each with the paid key.
The makers measured the scores themselves, on OSWorld-Verified, probably with more thinking than we use. No independent score was found for any
of these with little or no thinking. Check prices again before relying on them.

| Model | Address | Thinking | Score | $ per 1M in / out | One step |
|---|---|---|---|---|---|
| `gemini-3.5-flash-lite` (in use) | Google | minimal | 74% | 0.30 / 2.50 | 0.8 s measured |
| `gemini-3.6-flash` | Google | minimal | 83% | 0.75 / 3.75, doubles on 1 January 2027 | 1.7 s measured |
| `gemini-helium` | Google | low | none found | 1.50 / 7.50, and counts about 1.8 times the tokens | 1.8 s measured |
| `qwen-3.8-27b` | `https://api.cerebras.ai/v1` | none | 84% | 0.99 / 1.49 | not measured |
| `holo4-27b` | `https://api.hcompany.ai/v1` | none | not comparable | 0.40 / 3.00 | not measured |

- `gemini-3.8-flash` can't go below low thinking: 2.5 s measured.
- Whether Cerebras and H Company take our schema (`anyOf`, `const`) was not tried.
- **Need code first**: Claude Haiku 5.5 (wants `strict`, refuses `temperature: 0`, ignores `reasoning_effort`) and GPT-6 Luna (refuses `max_tokens`).
  Both cost 0.10 / 0.50.
