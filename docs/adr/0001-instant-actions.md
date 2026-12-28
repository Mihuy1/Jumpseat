# Recognize Instant Actions independently of the planning model

Jumpseat will check the whole Request on this computer before asking the selected planning model.
This keeps common Actions available when that model is offline or still downloading, without adding instructions that can
hurt unrelated local model tasks, as happened with [scrolling](../decisions.md#48-scrolling-to-a-place-and-saying-where-it-is).
Keep exact multilingual rules first even if we later add a classifier. Common phrases then need no additional
model download or inference. Every recognition method must use the same context checks and Action protections.
If recognition is uncertain, pass the original Request to the selected planning model before doing anything.

## Consequences

An Instant Action sends no Request or screen data to the planning service. A cloud Speech model still receives audio.
Typed Requests work without a Speech model. Approval mode, Blocked rules, Pause, Stop and verification still apply.

See the [design notes](../research/instant-actions.md) for the scope under discussion.
