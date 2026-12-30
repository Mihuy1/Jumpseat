# Jumpseat

An assistant that does what its user says or types on their own computer. These are the words used when talking about it.

## Language

### What is asked

**Request**:
What the user said or typed in one go, in their own words, including misheard names. One Request can ask for several Actions.
_Avoid_: Command, prompt, query, goal

**Speech model**:
What turns the user's spoken words into text for a Request, either on this computer or through a cloud service.
_Avoid_: STT, ASR, transcriber, dictation model

**Open**:
To bring up what the user means, wherever it is: a thing in the current window, an open tab or app, an installed app, or
a website, in that order.
_Avoid_: Launch (only for starting an app)

### What is on screen

**Current window**:
The window the user is working in when the request is made. A request is about this window unless it says otherwise.
_Avoid_: Front app, active app

**Item**:
Something a person sees as one thing, such as a video with its title, channel and views, or an email in a list.
_Avoid_: Element, card, row

**Screen list**:
The written description of the current window that the planning model reads. The Plain list is the default. The Grouped list is also available.
_Avoid_: Accessibility tree, element list

**Grouped list**:
A Screen list that sorts the window into areas and joins what belongs together into Items.
_Avoid_: Current list, normal list

**Plain list**:
A Screen list that keeps every control separate and shows by indentation what each one is inside.
_Avoid_: Minimal list, raw list

### Doing it

**Action**:
One thing done to the computer, such as a click, typed text or an opened address.
_Avoid_: Step, command

**Decision**:
One time the planning model is asked what to do next. A Request can take several Decisions.
_Avoid_: Request (only for what the user asked), model call, turn

**Note**:
What the planning model writes down with a Decision for its later ones: what it found and what it still needs.
_Avoid_: Thought, reasoning

**Instant Action**:
An Action Jumpseat recognizes on this computer and can perform without asking the planning model.
_Avoid_: Local Action (the planning model can also run locally)

**Memory**:
What Jumpseat still knows of the last few Requests and Instant Actions when a new one is made. It is gone after a while and when Jumpseat quits.
_Avoid_: History (the record of runs), context

**Summary**:
What the planning model writes at the end of a Request, for the Requests after it. The user doesn't see it.
_Avoid_: Note (belongs to one Decision), answer

**Assistant pointer**:
The visible pointer Jumpseat moves across the screen to show where each Action lands.
_Avoid_: Virtual mouse, ring, cursor

**Pause**:
A break in a request because the user touched the mouse or keyboard. The request goes on when they stop.
_Avoid_: Takeover, interrupt

**Stop**:
The end of a request because the user wanted it to end.
_Avoid_: Pause, cancel

### Asking first

**Approval mode**:
The user's choice of how much is asked before it is done.
_Avoid_: Safety level, permissions

**Approve some**:
The approval mode in which only serious actions are asked about.

**Approve nothing**:
The approval mode in which nothing is asked. Blocked things stay blocked.
_Avoid_: Full auto, unsafe mode

**Blocked**:
Never touched in any approval mode: passwords, permission pop-ups, security settings, Terminal, and the apps
and websites the user listed.
_Avoid_: Refused, forbidden

**Serious action**:
An action that reaches other people, costs money, loses something for good, or shuts down the computer.
_Avoid_: Risky, dangerous, destructive
