# Spotlight on macOS

Jumpseat can type into Spotlight using the numbered search field in the Screen list.
Command–Space brings up Spotlight when it is closed. If the overlay is already visible,
the same Action leaves it open. Escape is available when Jumpseat can verify where
Spotlight has the keyboard. Choose and open search results yourself.

macOS can keep reporting Finder as the foreground app when Spotlight has the keyboard.
Jumpseat looks for a visible window owned by the system Spotlight app and checks the
focused Accessibility element against that window. When the system-wide Accessibility
element still points elsewhere, the Spotlight field itself must report that it has
focus. The overlay has its own Current window identity. While its focus is unclear,
the Screen list offers no search field. The field must have the Accessibility subrole
`AXSearchField`. If Command–Space fails to bring that field into focus, Jumpseat stops
the Request as unverified before typing anything into the app underneath.

Jumpseat checks the window, the field, and secure input before each portion of text.
Search text and Escape go directly to the Spotlight process. To confirm the search,
Jumpseat reads back the query in the same focused Spotlight window and checks that it matches;
absent or masked values leave the search unverified. The Screen list exposes
the search field. Return, other result-opening shortcuts, and pointer input are
unavailable because Jumpseat cannot check which result they would open. The usual
blocked app, password field, Pause, and Stop checks apply.
