# Google's Live audio models, 2026-12-22

The user asked what they cost and whether they would make OpenSkydive faster. From Google's own documentation
(aistudio.google.com/docs); only the last part was measured by us. **Verdict: not now.**

| Per 1M tokens | `gemini-4-live` | Flash-Lite, normal | Flash-Lite, priority |
|---|---|---|---|
| Text in / out | $0.75 / $4.50 | $0.30 / $2.50 | $0.54 / $4.50 |
| Audio in / out | $3.00 / $12.00 | – | – |
| One command of two steps, estimated | $0.0040–0.0058 | $0.0015 | $0.0027 |

A Live session bills everything said and shown so far again at each turn.

- **Free plan**: free, but `gemini-live-1` allows 5 requests a minute and 20 a day.
- **No forced answer format.** Our model can only answer with a number from the list or another allowed action. Live has function
  calls, without that guarantee, and speaks its replies.
- **The voice would leave the Mac.** Speech is recognised on the Mac today.
- A session closes after 120 s without use.
- **Speed**: Google says the first sound comes over 3 times faster than from the model before. No figure was found for the time until
  a function call, which is what counts here.

Worth trying if it becomes interesting: 20 recorded commands with the call of today, sound sent straight to Flash-Lite, and
`gemini-4-live`. Go on only if Live is about 0.5 s faster and as often right.
