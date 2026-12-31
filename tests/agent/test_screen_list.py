"""The Screen list through the agent: what the list alone can't show."""
from dataclasses import replace

from fake import FakeDesktop, click, finish, run

from jumpseat.desktop import plain
from jumpseat.desktop.macos_tree import Node, tab_places
from jumpseat.listing import NESTING
from jumpseat.types import Address, Observation, Rect

CLOUD = "cloud.example"


def node(role, x, y, *kids, w=100, h=20, **attrs):
    rect = Rect(x, y, w, h)
    return Node(role, rect, rect, kids=list(kids), **attrs)


def tree(selected=0):
    tabs = [node("AXRadioButton", 100 * i, 0, subrole="AXTabButton", title=name, value=int(i == selected))
            for i, name in enumerate(("Docs", "News"))]
    return node(
        "AXWindow", 0, 0,
        node("AXTabGroup", 0, 0, *tabs, w=300),
        node("AXToolbar", 0, 30, node("AXButton", 0, 30, title="Back"), w=300),
        node("AXGroup", 0, 60, node("AXButton", 0, 60, title="More actions"), title="Card", w=300),
        w=800, h=600)


def plainly(selected=0):
    root = tree(selected)
    read = plain.read([root], browser=False)
    return Observation("Safari", "com.apple.Safari", "Start", read.elements, window_key="1:1",
                       address=Address.WEBSITE, url="https://example.com/", outline=read.outline, areas=read.areas, tabs=tab_places([root]))


def test_a_cloud_model_clicks_a_control_of_the_list():
    r = run(FakeDesktop(plainly()), click(4), finish(), host=CLOUD)

    assert r.sent == [("click", "More actions")]
    assert f'{NESTING}\ntabs' not in r.model.prompts[0]  # an unnamed tab group has no line
    assert f'{NESTING}\n1 tab "Docs", selected\n2 tab "News"\ntoolbar\n  3 button "Back"\ngroup "Card"\n' \
        '  4 button "More actions"' in r.model.prompts[0]


def test_the_local_model_gets_it_too():
    r = run(FakeDesktop(plainly()), finish())
    assert NESTING in r.model.prompts[0] and '4 button "More actions"' in r.model.prompts[0]


def test_the_local_model_has_a_smaller_limit_and_no_addresses():
    links = [node("AXLink", 0, 20 * i, title=f"Entry {i:03} " + "x" * 80, href="https://example.test/page")
             for i in range(500)]
    read = plain.read([node("AXWindow", 0, 0, *links, w=800, h=20_000)], browser=False)
    long = Observation("App", "app", "Entries", read.elements, outline=read.outline, areas=read.areas)

    sizes = {}
    for host in ("", CLOUD):
        prompt = run(FakeDesktop(long), finish(), host=host).model.prompts[0]
        listed = prompt[prompt.index(NESTING):prompt.index("\n</observation>")]
        assert "(too long, left out: " in listed and ("example.test" in listed) is bool(host)
        sizes[host] = len(listed)
    assert 11_800 < sizes[""] <= 12_000 and sizes[CLOUD] > 30_000 - 200


def test_instant_actions_work_with_it():
    for request, sent, after in (("next tab", "News", plainly(1)),
                                 ("go back", "Back", replace(plainly(), url="https://example.com/before"))):
        desktop = FakeDesktop(plainly(), {("click", sent): after})
        r = run(desktop, request=request, host=CLOUD)
        assert r.outcome.instant and r.sent == [("click", sent)] and not r.model.prompts
