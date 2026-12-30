# The screen list

The Screen list describes the Current window to the planning model. `desktop/plain.py` builds the Plain list outline.
`desktop/grouping.py` finds areas for both lists and builds Items for the Grouped list. `listing.py` writes either list.

There are two kinds of Screen list. [The Plain list](#the-plain-list) is the default. The Grouped list is kept for now and can only be chosen
in `config.toml`. This page describes the Grouped list up to the Plain list's own section.

    ## main content
    48 item "China's Plan to Invade Taiwan" [fern, 910K views]
      of 48: 49 button "More actions"
    text "Latest from fern"
    ## sidebar
    12 link "History"

A number in front means it can be clicked or typed into; `Listing.ids` is exactly those. Text, disabled controls and
password fields have no number, and neither do the picture descriptions of the Plain list. Screen text always sits in quotes or brackets on one line, with its own quotes,
brackets and line breaks replaced, so a page can't write lines or areas of its own.

A slider shows its value and, if known, its range and how the app words the value:

    19 slider "Position", value "60", range 0 to 1432, reads "1:00 of 23:52"

A control of a web page that folds something away says `open` or `closed`, in both lists and for every model:

    27 button "Toggle History subsection", closed

What is in a closed section is often not in the accessibility tree at all, so neither scrolling nor `read_page` finds it. This goes for buttons,
links, rows, checkboxes and `<summary>`. Not for dropdowns, which on Chrome include menu buttons and search fields with suggestions: `closed` could
make a model open one before `select_option`, or click a field it should type in. A state is only written when it is certain. Chrome answers
`AXExpanded` with False for every element, so False means closed only when the element also names `AXExpanded` among its attributes; a true value needs no such check.
Asking for the names costs about 0.07 ms per control, up to 300 controls of one walk, links last. When reading used up the
walk's 0.6 s, it still gets 0.03 s. A control that was not asked, or one that reports no state, such as many "Show more" buttons, has neither word. Measured in Chrome only. In the Grouped list an
item also says it of its link or row.

Pictures side by side that each have a label, such as the tiles of a word game, are one text per line of tiles, with repeats:
`text "1st letter, C, correct; 2nd letter, R, absent; …"`. A long line becomes two texts, so that none is cut.

Before clicking a named control, both lists check nearby matches again. Jumpseat prefers the same accessibility
handle and checks the destination. A unique match can survive a new handle, but ambiguous matches stop the click, unless the
app says that they are one and the same thing. The model is then told that several things look the same, not that the screen changed.

## Tables in web pages

A browser on the Mac gives the cells of a table three times: by row, again by column, and the column headers once more in a
group of their own. When there are rows, both lists, the text out of view and the search for words read the rows and not the copies
(`without_copies` in `macos_tree.py`). A row that has scrolled away is not looked into, but its cells may stay in view, as in a table with a
fixed header. So for the lists the header group is read after everything else, and only what no row gave is taken from it. The table itself says which of its children are the columns and the header group
(`AXColumns`, `AXHeader`), so nothing is guessed from names or places. A table without rows is read as it is, and so
are native tables, whose header holds buttons that are nowhere else.

## Areas

A menu, popover, sheet or web dialog; then `main content`, `top bar`, `sidebar`, `footer`, `tabs` and `toolbar`.
In web pages the landmarks decide. What has no landmark is placed by position around the main landmark, or, without
one, a tall narrow column at an edge is a sidebar and a full-width low band at the very top is the top bar. Everything
outside the web page in a browser is its toolbar or tabs. A native app's side lists are its sidebar.

Tabs of sites the user has blocked are taken out before the list is written, from the areas, the items and the elements. The numbers of the
others stay as they are, so one may be missing. See [agent.md](agent.md).

## Close buttons of tabs

Cloud only in the Grouped list; in the [Plain list](#the-plain-list) every model gets them.
They lie inside the tabs, so the reader adds them apart (`macos_tree.close_buttons`), and each is written under its tab:

    ## tabs
    2 tab "Saimaa - Wikipedia"
      of 2: 12 button "Close"

They come on top of the 6000 characters, so they push nothing out. A button counts when the app calls it "Close". Chrome shows
it on every tab only while tabs are wide: in a window 1500 points wide, up to 10 tabs. From 11 on only the tab in front has one, and
with 40 none. A browser's tab without one gets a made-up one, which code carries out by selecting the tab first. Tabs of web pages
get none. A hidden tab's button is hidden with it, and so is that of a tab which did not fit in the list.

A background tab's website is not listed: accessibility gives its name only, with no address or help text.

## Items

An item has a title, details (its other texts), `open` (the element that opens it) and `parts` (its other controls).
Blocks are found in this order, and a block is never inside another:

- **A table row** of a web page that is one thing, such as a mail or a file. Either a link or box in it is called by
  what the whole row says (at least half of its texts, two or more), or the row says at most four things and has a
  control. A row with more than eight texts is data and is left as it is. The title is the first cell, or the first two
  when the first is short and a control names the row (sender, subject). The details are a short last cell (time, size),
  the words the row's name has and the screen doesn't (such as "unread"), then the rest, long texts cut short. A link
  called by the whole row opens it, else a link named like the title, else the row itself. Such a row is kept even when
  its name is long, and the item shows its selected or focused state.

      85 item "Sender, Subject" [16:42, unread, Start of the text…]
        of 85: 73 checkbox, off; 74 button "Not starred"

0. **A flat run** (`desktop/runs.py`), for items with no block of their own, because browsers leave plain wrappers
   out. Siblings are split at recurring empty rows or separator lines, around three or more bare linked headings, or
   by kinds of things repeating exactly (with a link and a text). Where the next item begins is where the widest gap
   is. If no gap stands out, the reading order is used only when the run can't be read the other way. Otherwise
   nothing is grouped: a wrong author is worse than none. In such a block without a heading, the link written in
   the largest letters is the title.
1. **A linked heading.** The largest block around it that holds no other linked heading. Needs at least two such
   headings, or there is nothing to say where the block ends.
2. **An article** (what a page marks as one post). A clickable article is its own `open`.
3. **Repeated blocks**: three or more siblings of much the same make-up and width, each with a link and something
   else. A block with two headline-length links is a section, not an item.

Besides these, a single link that is a whole card (it holds a heading, or a headline and more) becomes an item with
no parts. Other rows stay one element.

## Controls inside items

Names are cut to 60 characters. What only says the title again is left out: a link that starts like the title, or is the
title next to the name of another control ("Community - Title"). A box named by the whole item is shown without a name.
Elsewhere in a name the title becomes "…" ("Add … to cart"), so no button or box loses its number. A link called by a web
address is shown as its site (`link "news.example"`): the address often spells out the title and was taken for the post.

## Where links lead

Cloud only. Two links with the same words can open a post and its photo. Both are kept when their addresses differ.
After fitting the list, add up to 3000 characters of quoted HTTP(S) addresses, up to 80 each, as in
`link "r/science - …" → "news.example/a"`. Leave out the scheme, leading `www.`, login, query and fragment.
Paths stay readable and may themselves contain private information.

## Links and buttons without a name

Cloud only: up to 32 that are in view and enabled, as in `of 29: 28 link without a name → "news.ycombinator.com/vote"`. No quotes, as these
are not words of the screen. Under an item it is clear what one belongs to; elsewhere the nearest text is given, as in
`43 button without a name in "7,636 results match your search…"`. The limit grows by what they take, so they push nothing else
out, and they have no say in what counts as an item. On a page that is too long they go with the other controls inside items.
Left out: a picture that leads where a link with a name leads, and a box around a field. An up and a down vote on one item
would look the same, as what tells them apart is in the query.

## Long texts

A text is cut after 160 characters. For a cloud model, texts of a web page are written in full instead: up to 4000 characters each
(`Element.full`; `name` stays cut at 200) and 8000 characters more for the whole list, given out in reading order. This comes after the
list has been fitted, so the same things are listed with and without. Holo's list is as before. A long text partly in view is given
whole and says "partly out of view" or "partly folded away". Still cut: names of controls, texts inside items, values of fields, and pages read with the test browser beyond 200.

## Text that is not on screen

Cloud only. After the list comes text of the column with the main text, without numbers, as it can't be clicked:

    ## below, not on screen
    text "Requirements"
    (there is more)

What doesn't fit is announced with `(there is more)`. A paragraph that is too long for what room is left is cut with “…”, not left out.
The model can then ask for up to 30,000 characters, also of a single text: [`read_page`](agent.md#actions).

There is also `above, not on screen` and one for folded text, which tells the model to open it first. It shares the 8000 characters with the long texts,
which come first. The nearest text comes in full; of what is further away, headings only, up to 800 characters.

This has only text that is in the page's tree. What a closed section leaves out of it isn't there; the control that opens it says `closed`, see
[above](#the-screen-list).

`desktop/macos_page.py` reads it once per decision, for at most 0.25 s, going outward from the main text. It skips other columns,
fields, buttons and embedded pages. In blocked places nothing is read. Chrome gives the real position of such text, but a height of 0 in the
ordinary reading; that is how it is recognised.

A card whose headline is below the edge is on the list itself when its link reaches over what can be seen, such as its photo. When only the
headline is a link, it is only here: a click on the photo would do nothing.

## Readable or not

For every model: a text of a page that shows less than 8 points of its height, or lies behind the Dock or the menu bar, is not listed as in view.
Buttons, links and fields stay on the list.

A heading stays on the list when a tab or a menu entry beside it is called the same, as it says what the things under it are.

## Fitting 6000 characters

Left out in this order, only as far as needed:

1. controls inside items, from the end;
2. the ends of the sidebar, top bar, footer, toolbar and tabs, the longest first, down to five each, then further;
3. texts in the main content, then its entries, from the end; menus and dialogs last.

Each shortened area says how many were left out. Focused and selected things and text fields are never dropped.
Without areas (a backend that doesn't group) it is a plain list of elements.

## Known limits

- **Flat runs** are left loose when items are evenly spaced and could be read either way, when a grid without
  headings has no visible gap, or when items without headings differ in make-up (one lacks a price). The last item
  may miss a part, if nothing like it was seen in the others.
- **A wide table row** (over eight texts) is never an item, even if a control names all of it.
- **A table row of links** is not listed, only its links and texts. A web app whose whole row opens something else
  than its links would lose that.
- **Long descriptions** are left out of an item's details when it has shorter ones, such as a repository's summary.
- **A headline without a heading, article or two similar neighbours** stays separate elements.
- **A clickable card that isn't an article** and holds links is not listed as a whole, only its links.
- **A side box** (a promotion with one heading link) can be taken for an item.
- **Folded or scrolled away** is told apart by size: a fold taller than 40% of the page counts as scrolled, and a small box
  that scrolls by itself as folded.
- **What the app doesn't expose** can't be listed, such as a picture with no accessible control.
- **A page with no landmarks** and an unusual layout can put a sidebar in `main content`.

## The Plain list

The default. `screen_list = "grouped"` in `config.toml` chooses the Grouped list, from the next start on. The choice is read
once when a Request starts, and applies to cloud models and Holo. Each decision in the log says which one it used, as
`"list": "plain"` or `"grouped"`. Holo gets the same format with a [shorter limit](#length), without link addresses, long
texts in full or text out of view. Its prompt is the same with both lists.

Every element has its own line, indented two spaces under what it is inside, and the list says so in its first line:

    A line indented under another is inside it, two spaces for each level.
    page
      navigation
        12 link "History"
      main
        group
          22 link "Build a simple bench", heading
          23 button "More actions"
          text "20h ago"
        group
          31 link "Sharpening a chisel", heading
          32 button "More actions"
          text "22h ago"

An unnamed container gets a `group` line when it is one of at least three similar ones side by side. Similar means the same
accessibility role and at least half of the kinds of contents in common, so a post with a checkbox still counts among posts
without one. Each needs a control and at least three things inside it. Two alone also become `group` lines when they hold
exactly the same kinds of things, similar numbers of them (at most 16 each and within 2× of each other), a control that is no
link, no nested sections, and have a similar size (widths within 20%, heights within 2.5×). So a Play button is shown with its
own episode, while a header and body, two columns, or two runs of links stay as they are. A wrapper around just one control or
section is flattened. Siblings out of view count toward the threshold. Each visible control stays on its own numbered line.

`desktop/plain.py` reads controls separately, including those inside buttons, links, rows and tabs. Nameless buttons and
links get numbers, and repeated names and links to different addresses keep their own lines. An exact double is shown once
when a control directly inside another has the same kind, full name and address, including when both addresses are absent.
Two controls with neither a name nor an address are never taken for doubles. Any controls inside the duplicate still get
their own lines.

A button or link without a name says what text it shares a container with, when there is no other control in that container
and the text has at most 60 characters. So the arrow of a folder says which folder it is for:

    29 button without a name, beside "Recipes"

The text keeps its own line, and the button still counts as one without a name. The [areas](#areas) are still worked out for Instant Actions, scrolling and Blocked tabs. An article can
contain several offers, each on its own line.

For [highlighting](agent.md#drawing), a mark covers the named control or text. To mark a whole area, use a section kind
such as `navigation`, a section title, or an area Jumpseat works out, such as the sidebar. A section mark spans the
visible things inside it. Words near a numbered control are looked for in its own card or section first. An exact name wins over a longer caption
when no other mark points to a place. A second mark can pick out the nearby caption if it is more than twice as close
as the next match. Equally good matches stay unmarked.

Elements and containers get lines. Containers include `page`, `dialog`, `menu`, `toolbar`, `popover`, `heading`, landmarks
such as `navigation` and `main`, and `article`. Other named containers use names from the app or website, as in `group
"Comments"`. A heading with a single childless link or text is written on one line (`22 link "Build a simple bench", heading` or `heading "Requirements"`), keeping the number in front; a heading with more inside it wraps its children. Its title is written as text when nothing in it has a name. A web table row
used for layout gets a `row` container line without a number. The list omits empty rows, empty containers, scroll bars with
their buttons, splitters and the window's own buttons. An element needs at least four points visible in both dimensions to be
listed. A name that only repeats the window's title is left out.

Split text pieces on a web page are joined into one `text` line only when there is no control (in view or not), container
line or password field among them (up to 300 characters), so a named section that holds only text keeps its line and name.
Text that only repeats the shown name (or the visible first 100 characters of a reported value) of the control it is in is left out. Only whole words and numbers
count, so a badge "3" in "Room 13" stays. If the control's name was cut short at 120 characters, text missing from the shown
part is kept. Text inside an editable field that reports no value is listed under the field, never as its `value`, so a hint
such as "Search" is not mistaken for a value and checks after typing work as before.

A password field is listed without a number, its contents are excluded from dialog summaries, and nothing in it is read, including nested password fields and password fields
inside dialogs. A browser tab's close button is written once under its tab. If the browser hides that button, Jumpseat can
select the tab and close it. A tab of a Blocked site is left out with everything under it, as is an entry of the browser's
tab search when only the text in it names the site, and a title or text outside the page that names it is removed
from the line of its container, or of a button without a name. Quotes, brackets and line breaks in screen text are replaced as in the Grouped list.

### What a control belongs to

Confirmations, Serious action checks, group Actions and moved-button rechecks read what a
control belongs to from the outline: the nearest `row`, `article` or `group` around it (its heading, container name, or first
words). A container holding two or more cards or rows is ignored, so a control beside cards uses only its own name. Without
a `row`, `article` or `group`, confirmations use only the control's own name, while Serious action checks for agreeing buttons
still check the control's context, the nearest named container, the nearest enclosing `popover` or small `form`/`section` (at most 6 controls and 400 characters for a `form`/`section`, 12 controls and 600 characters for a `popover`), and the dialog. A dialog inside a card doesn't belong to the
card. A control's own name is never what it belongs to.

If another control of the same name is in the same `article` or `group`, the heading or first words may be about that one.
Then the text of the control's own block is used: "Delete" under a comment names the comment, not the post. A row's own name
stays. For several headings in one block, the preceding heading at the same level identifies the control. If another
button of that name intervenes and there is no local context, the confirmation leaves the owner out. An unnamed button
or link with a Serious action in a nested caption also asks for approval and quotes the caption. As in the Grouped list, this text is the context of controls that share a name, and of those without one. It is not
written in the list. A button without a name outside any card is told by the text beside it. Password fields are skipped, and tab close buttons use their tab's name. Click
correction by Item (`means_item`) does not run for the Plain list; the name checks (`means_named`, `means_other`) stay.

### Picture descriptions

A visible picture that has a description gets a line without a number, under what it is in:

    image "A bench in a workshop"

There is nothing to click on such a line; a picture that can be pressed is a button. The line is left out when the description
only says again what is in the name (or reported value) of the control it is in, such as the icon that names a button, or
what a text beside it says (at most 150 points to the side, 30 above or below). Whole words and numbers count, as for text. The
name of a control beside it doesn't count. A description is cut after 160 characters. Pictures don't count towards the three
things of a `group`. In a browser, a picture outside the web page that names a Blocked tab is left out.

### Length

The list is at most 30,000 characters (`PLAIN_LIMIT`) for a cloud model and 12,000 (`LOCAL_PLAIN_LIMIT`) for Holo, both
safety nets to adjust after testing. Over it, lines are left out, only as far as needed:

1. plain text and picture descriptions, from the end;
2. then controls, from the end.

What is in an open menu or dialog is left out only after all the rest, and what is in a dialog after what is in a menu, each
in the same two steps. So a dialog that a page puts at its end keeps its buttons. As in the Grouped list, a popover or panel
over the window counts as a dialog.

Focused and selected controls, texts and fields are never left out, nor is the control they are inside, even if the list then
stays too long. A container goes with the last line in it. The last line says what is gone, and what is left out has no
number that can be picked:

    (too long, left out: 12 texts and 3 controls)

Picture descriptions count as texts. `describe` takes the limit as `limit`.

### What comes on top

The limit counts the lines as above, with names and texts cut after 160 characters. The close buttons of tabs count as
controls, also for Holo: they can be picked by number like any other, and no control is hidden because of another. These do
**not** count, so they never push anything out:

- **link addresses**, up to 3000 characters together, written as in [Where links lead](#where-links-lead); a later link in the same `group`, `article` or `row` that leads to the same address is written `→ same`;
- **long texts** in full and then **text above, below and folded away**, without numbers, up to 8000 characters together, as in
  [Long texts](#long-texts) and [Text that is not on screen](#text-that-is-not-on-screen).

Only cloud models get them. A long text partly in view says so. A cloud model's whole list can therefore be about 41,000
characters, plus what is in use when that alone is over the limit.

### Holo's context

The server is started with room for 16,384 tokens. Counted with Holo-3.1-4B's own tokenizer on 2026-12-29:

| Part | Tokens |
|---|---|
| Instructions | 1,317 |
| Instructions, Request and 39 earlier Actions | 5,368 |
| 12,000 characters of list lines: English, Finnish, Russian | 3,500 to 5,000 |
| The same: Japanese | 5,899 |
| The same: nothing but numbers and signs | 9,619 |
| The answer, at most | 400 |

So with ordinary text a full list fits with room to spare, and only just for a long Request over a list of nothing but numbers. A list
of mostly emoji (21,663) would not fit, and neither may one where the fields alone are far over the limit. The server then
refuses it and the Request fails. A server of your own set to less than 16,384 tokens may be too small for a long page.
