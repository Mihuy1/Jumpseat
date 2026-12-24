# Trying a Google cloud model instead of Holo
Researched 2026-12-22, before measuring. Results: [decisions.md](../decisions.md), entry 20. The app itself is still local only.

**What a request uses** (from the user's own 12 requests): 2.5 model calls, about 2,000 tokens in and 84 out per call.

| Model, lowest thinking | $ per 1M in / out | Per request | $10 buys | First answer token | Tokens/s |
|---|---|---|---|---|---|
| `gemini-helium`, minimal | 1.50 / 7.50 | $0.009–0.013 | 770–1,100 | 2.68 s | 218 |
| `gemini-3.5-flash-lite`, minimal | 0.30 / 2.50 | $0.002–0.0035 | 3,000–5,000 | 4.38 s | 328 |
| `gemini-4-hydrogen`, low | 1.50 / 7.50 | like Helium | like Helium | 6.16 s | 185 |
| `gemini-3.8-flash`, low | 0.75 / 3.75, double from 2027-01-01 | half of Helium, then the same | | 2.89 s | 123 |

Per request: calculated, from no thinking to 200 thinking tokens per call. Speed: Artificial Analysis, with their prompts, not ours.
Holo here: 4.1 s per call on average, up to 7.4 s. Computer use (OSWorld-2.1, Google's figures): Hydrogen 77.6 %; none found for the others.

**Credits.** Google AI Pro $10 a month, Ultra $40 or $100, usable for the Gemini API, valid for a year. Needs a Developer Program
profile and a $5 prepayment.

**Privacy.** Every step sends the text of the open window, and sometimes a screenshot. Paid: not used for training, logged for a limited
time against abuse. Unpaid: may be used and read by people, except that the EEA gets the paid terms on unpaid use too. An app
offered to users in the EEA must use the paid service.

**To change**
- `model/client.py`: base URL `https://generativelanguage.googleapis.com/v1beta/openai/`, model name, `reasoning_effort`, more
  `max_tokens` (thinking may count), no `chat_template_kwargs`.
- `agent/prompt.py`: `const` is not documented as supported (use a one-value `enum`), `maxLength` is ignored. Whether `json_schema` works
  through the OpenAI layer has to be tried.
- `evals/real/run.py`: choose the model. For daily use also: where the key is kept, a switch, not starting the local server,
  messages for no internet, empty credit and rate limits.

## Answers that are cut off
Looked into 2026-12-23, with `gemini-3.5-flash-lite` on five saved screens where it had happened, and some others.

- **It is hidden thinking.** At `minimal` the model sometimes thinks for about 1,920 of the 2,000 tokens. What is left is just enough for a
  short answer, so many of these come through after 4 s or more and nobody notices. Longer ones are cut off.
- **How to see it:** `total_tokens - prompt_tokens - completion_tokens`. There is no field for it.
- **It depends on the screen:** 14 of 30 calls on three screens, 0 of 12 on another. The prompt for drawing isn't needed for it.

| On the three screens | Calls | Lost in thought | Cut off |
|---|---|---|---|
| `minimal`, as used | 30 | 14 | 4 |
| Without `temperature` | 18 | 3 | 1 |
| Limit of 600 tokens (two of the screens) | 9 | 6 | 5 |
| `thinking_budget` 256 | 31 | 0 | 0 |
| `low` (one screen) | 5 | 0 | 0 |

- **Not `thinking_budget`:** outdated for Gemini 3, with occasional errors 400 according to Google.
- **Normal answers took up to 2.5 s**, lost ones mostly over 3 s.
- **At `low`, Flash-Lite left out the marks** on two highlight requests, once each. At `minimal` it drew both.
- **`gemini-3.6-flash` thinks for real at `minimal`:** 1.9 s for a click, but 8.3 s and 890 tokens for a highlight, one call each. So it is not given up on
  after 3 s.

Sources: aistudio.google.com/docs (thinking, whats-new-gemini-3.5), docs.cloud.google.com/gemini-enterprise-agent-platform/models/thinking.

Sources: aistudio.google.com/docs (pricing, thinking, openai, billing, terms, structured-output),
developers.google.com/profile/help/benefits, artificialanalysis.ai/models, deepmind.google/models/gemini.
