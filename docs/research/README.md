# Research notes, 2026-12-22

Condensed from three research passes before the build. "Vendor" numbers are self-reported by a
model's authors. Nothing here was measured by us; our own numbers are in [../decisions.md](../decisions.md).

## What Skydive does
Sources: [docs](https://learn.chatgpt.com/docs/features/skydive),
[help article](https://help.openai.com/en/articles/20001745-using-skydive-on-your-mac),
[MacStories](https://www.macstories.net/stories/openais-skydive-redefines-computer-use-again/).

- Starts with ⌃Space, small panel at the top centre, voice or typing.
- Moving the mouse or typing pauses it; Esc twice stops it; you can redirect it mid-task.
- Streams screen and audio to a large cloud model. That part can't be copied on a laptop, so this
  project aims for the feel, with code doing what a small model can't.
- Reported weak spots: starting too eagerly, acting without a review step, macOS permission prompts.

## Similar projects
- [localdive](https://github.com/EschatiaLabs/localdive) (Apache-2.0) is the closest. Also reads
  accessibility first with sight as fallback. Its published numbers are from Windows. From its code and
  issues: no recovery after a failed step, weak on several-step tasks, no macOS menu bar.
- [trycua/cua](https://github.com/trycua/cua) (mostly MIT): background input on macOS. Worth a look
  later for working without moving the user's pointer.
- Several projects are already called "OpenSkydive"
  ([1](https://github.com/nafisfaysal/OpenSkydive), [2](https://github.com/caoxing9/openskydive),
  [3](https://github.com/ThinkFlowLab/openSkydive)). So this one, also called that
  at first, was renamed to Jumpseat (entry 49 in [decisions](../decisions.md)).

## Models considered

| Model | ScreenSpot-Pro, vendor | Independent run | Licence | Size at Q4 with vision |
|---|---|---|---|---|
| **Holo-3.1-4B** | 66.5 | 50.3 | Apache-2.0 | 3.7 GB |
| Holo-3.1-9B | 69.1 | 54.6 | Apache-2.0 | 6.6 GB |
| UI-Venus-2-9B | 73.0 | none found | unclear | 6.8 GB |
| GUI-Owl-1.5-4B | 66.8 | 45.9 (Q8) | MIT | 3.3 GB |
| Qwen3.5-4B | 60.5 | none found | Apache-2.0 | 3.4 GB |
| POINTS-GUI-G-8B | 59.9 | none found | academic use only | no small build |

The [independent run](https://openskydive.ai/benchmarks/) is by the maintainer of a competing model.
Model pages: [Holo](https://huggingface.co/mradermacher/Holo-3.1-4B-GGUF),
[POINTS licence](https://github.com/Tencent/POINTS-GUI/blob/main/LICENSE.txt),
[UI-Venus](https://huggingface.co/inclusionAI/UI-Venus-2-9B).

Zooming into a crop for a second look raised vendor scores by 7–13 points on GUI-Owl.

## Evidence behind the loop
- [CaMeL for computer use](https://arxiv.org/html/2601.09923v3): giving a 7B model a plan from a
  stronger planner raised success from 18% to 58%. Structure helps small models a lot.
- [Fara](https://arxiv.org/pdf/2511.19663): repeating the same action is the most common failure.
- [WindowsWorld](https://aclanthology.org/2026.findings-acl.750.pdf): screenshot plus accessibility tree
  was the most reliable input, tested on large models only.
