# GPT-6 Luna through ChatGPT Plus, 2026-12-23

Luna opened the first email and clicked both map targets when we required one function call
per decision. Gemini 3.5 Flash-Lite was faster on all three. This was a small test on made-up
pages, with one Plus account in Finland. The adapter ran temporarily outside the app.

## Results

Seconds for the whole task, including reading the window, acting and checking the result.
We ran each case once per column and repeated only the three Luna failures.

| Case | Gemini, minimal thinking | Luna, first adapter | Luna, diagnostic run |
|---|---:|---:|---:|
| `first-video` | Pass 1.8 s | Pass 4.0 s | Skipped |
| `first-email` | Pass 2.0 s | Timeout 24.5 s | Pass 8.5 s |
| `map-cabin` | Pass 3.8 s | Invalid action 5.8 s | Pass 6.6 s |
| `map-triangle` | Pass 3.7 s | Timeout 20.1 s | Pass 5.6 s |

The email took 8.5 s because we first reproduced the parsing problem (4.60 s), then
retried with a required function call (2.79 s). Both map cases used function calls from
the start. Each took three calls to request a look, locate the target in a screenshot
and check the result after the click. Median model time across those six calls was 1.61 s.

The original 20 s limit applied to each model call. The email timed out on a retry.
We never established why either call timed out. The video still needs a run with the
revised adapter before reporting a four-case score for it.

## What broke

The first adapter joined every `response.output_text.delta` in the stream. The saved
email and cabin traces contained several JSON objects in a single answer. On the email
retest we saw two separate messages, one marked `commentary` and one `final_answer`.
Joining the deltas reproduced the combined text exactly. The parser correctly rejected
it. Taking the first JSON object could act on a preliminary decision.

## How the working adapter fit

We authorized OpenSkydive with [Sign in with ChatGPT](https://developers.openai.com/siwc/token-sharing-open-source/sign-in),
checked the granted `chatgpt.tokens.use.direct` scope and found `gpt-6-luna` in the
account's [model list](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference).
Requests used the plan allowance. The test kept credentials in memory for the run.

The temporary adapter subclassed [Measured](../../evals/real/service.py) and replaced
`_post`. It took the messages and schema from the [existing client](../../src/openskydive/model/client.py).
The following Python reconstructs the request and response handling. It assumes an
authenticated streaming client and omits the sign-in flow, timing and cancellation.

```python
import json

from jsonschema import Draft202012Validator


def luna_request(messages, name, schema):
    return {
        "model": "gpt-6-luna",
        "input": messages,
        "stream": True,
        "store": False,
        "reasoning": {"effort": "none"},
        "max_output_tokens": 2000,
        "tools": [{
            "type": "function",
            "name": name,
            "description": "Return exactly one next action or point. Stop and wait for the real result.",
            "parameters": schema,
            "strict": True,
        }],
        "tool_choice": {"type": "function", "name": name},
        "parallel_tool_calls": False,
    }


def read_result(events, name, schema):
    for event in events:
        if event["type"] in ("response.failed", "response.incomplete", "error"):
            raise RuntimeError(event["type"])
        if event["type"] != "response.completed":
            continue
        response = event["response"]
        calls = [item for item in response["output"] if item["type"] == "function_call"]
        if len(calls) != 1 or calls[0]["name"] != name:
            raise ValueError("Expected one call to the requested function")
        arguments = json.loads(calls[0]["arguments"])
        Draft202012Validator(schema).validate(arguments)
        return json.dumps(arguments), response.get("usage")
    raise RuntimeError("Stream ended before completion")
```

To wire this into the eval runner again:

1. Use `action` with the [current screen's action schema](../../src/openskydive/agent/prompt.py)
   or `point` with `POINT_SCHEMA`. Convert `const` to a typed one-value `enum`, add missing
   types to enums and set `additionalProperties: false` on each object. Preserve the allowed
   element IDs and the 0–1000 coordinate bounds.
2. Keep text messages as they are. In multimodal content, convert `text` to `input_text`
   and `image_url` to `input_image` with the PNG data URL in its `image_url` string.
3. Stream `POST https://api.openai.com/v1/responses` with the authorized bearer token.
   Pass decoded event dictionaries to `read_result`. Count input and output tokens from
   the completed response. Wrap the returned JSON string as `choices[0].message.content`
   with `finish_reason="stop"` for the existing client. The agent still validates and
   executes each action locally.
4. Select the adapter in the test process via `evals.real.service._make`. Use the
   [existing runner](../../evals/real/run.py) with `--set user --only first-email` and
   `--set sight2 --only map-cabin,map-triangle`. The stock runner uses the configured
   provider. Changing the model name alone won't select this adapter.

## Saved runs

- Gemini [list](../../evals/real/results/20261223-110552-gemini-flash-lite-luna-comparison-user.json) and [map](../../evals/real/results/20261223-110603-gemini-flash-lite-luna-comparison-sight2.json)
- Luna first attempt [list](../../evals/real/results/20261223-132257-gpt-6-luna-plus-comparison-user.json) and [map](../../evals/real/results/20261223-132326-gpt-6-luna-plus-comparison-sight2.json)
- Luna diagnostic [email](../../evals/real/results/20261223-133030-gpt-6-luna-stream-check-user.json) and [map](../../evals/real/results/20261223-133045-gpt-6-luna-stream-check-sight2.json)
