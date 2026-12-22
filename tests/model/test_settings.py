import tomllib

import pytest

from openskydive import settings
from openskydive.never import Never
from openskydive.settings import Cloud, Settings, SettingsError, load, parse


def test_the_first_start_makes_a_file_that_says_the_defaults(config):
    assert load() == Settings("cloud", Cloud(
        "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-3.5-flash-lite",
        "minimal", "priority"))
    data = tomllib.loads(config.read_text())
    assert data == {"use": "cloud", "cloud": {
        "address": Cloud().address, "model": Cloud().model, "thinking": Cloud().thinking,
        "tier": "priority"}, "never": {}}


def test_the_examples_of_blocking_in_the_file_work_without_the_hash(config):
    load()
    text = config.read_text().replace("# apps =", "apps =").replace("# sites =", "sites =")
    text = text.replace("# tab_words =", "tab_words =")
    never = parse(text).never
    assert never == Never(("Discord", "com.apple.MobileSMS"), ("mybank.example",),
                          tab_words=("Netbank",))
    assert never.file == str(config)


def test_blocked_sites_may_be_pasted_addresses():
    never = parse('[never]\nsites = [" https://www.MyBank.example:443/login?a=1 "]').never
    assert never.site("https://mybank.example/") and never.site("https://login.mybank.example")


def test_the_users_file_is_read_and_left_alone(config):
    config.parent.mkdir()
    config.write_text('use = "local"\r\n[cloud]\r\nmodel = "other"\r\n')
    before = config.read_bytes()
    assert load() == Settings("local", Cloud(model="other"))
    assert config.read_bytes() == before


def test_an_empty_file_means_the_defaults():
    assert parse("") == Settings()


@pytest.mark.parametrize("text, line, words", [
    ("use = local", 1, "can’t be read"),
    ('# hello\nuse = "cloud', 2, "can’t be read"),
    ('use = "cloud"\nuse = "local"', 2, "can’t be read"),
    ('use = "cloud"\n\n[cloud\nmodel = "x"', 3, "can’t be read"),
    ('use = "cloud"\n[cloud]\nmodel = [\n"a",', 3, "can’t be read"),
    ('use = "clod"', 1, '"cloud" or "local"'),
    ("\nuse = true", 2, '"cloud" or "local"'),
    ('model = "x"', 1, "no setting 'model'"),
    ('use = "cloud"\n[never]\napps = "Discord"', 3, "apps must be a list"),
    ('[never]\napps = ["Discord", 5]', 2, "apps must be a list"),
    ('[never]\napps = ["Discord", " "]', 2, "empty name"),
    ('[never]\n\napps = [".app"]', 3, "empty name"),
    ('[never]\napps = ["/Applications/Discord.app"]', 2, "only the name"),
    ("[never]\nsites = true", 2, "sites must be a list"),
    ('[never]\nsites = [\n"a.example",\n""]', 2, "'' in it, which is not a website"),
    ('[never]\nsites = ["mybank"]', 2, "'mybank' in it, which is not a website"),
    ('[never]\nsites = ["*.mybank.example"]', 2, "not a website"),
    ('[never]\nsites = ["my bank.example"]', 2, "not a website"),
    ('[never]\nsites = ["file:///tmp/a.b"]', 2, "not a website"),
    ('[never]\nsites = ["mybank..example"]', 2, "not a website"),
    ('[never]\ntab_word = ["Netbank"]', 2, "no setting 'tab_word' in [never]"),
    ('[never]\ntab_words = "Netbank"', 2, "tab_words must be a list of words"),
    ('[never]\nsites = ["a.example"]\n\ntab_words = ["Netbank", 5]', 4, "tab_words must be a list"),
    ('[never]\ntab_words = [\n"Netbank",\n" - "]', 2, "' - ' in it, which has no letters"),
    ("never = []", 1, "must be a section"),
    ("cloud = 5", 1, "must be a section"),
    ("[[cloud]]", 1, "must be a section"),
    ('[cloud]\nmodel = "x"\nuse = "local"', 3, "no setting 'use' in [cloud]"),
    ('[cloud]\n# modle = 1\n"modle" = "x"', 3, "no setting 'modle' in [cloud]"),
    ("cloud.model = 5", 1, "model must be"),
    ('[cloud]\nmodel = ""', 2, "model must be"),
    ('[cloud]\nmodel = """\na\nb"""', 2, "model must be"),
    ('[cloud]\nthinking = "minmal"', 2, "thinking must be one of"),
    ("[cloud]\ntier = 1", 2, "tier must be a word"),
    ("[cloud]\nthinking = []", 2, "thinking must be one of"),
    ("[cloud]\n\naddress = 5", 3, "must be a web address"),
])
def test_a_mistake_is_reported_with_its_line(config, text, line, words):
    with pytest.raises(SettingsError) as caught:
        parse(text)
    message = str(caught.value)
    assert message.startswith(f"Line {line} of {config}: ") and words in message
    assert "\n" not in message  # the panel shows the first line only


@pytest.mark.parametrize("address", [
    "example.com/v1", "ftp://example.com", "https://", "https://a b.example", "https://x:99999",
    "https://user:pw@example.com", "https://good.example\\\\@bad.example", "https://x/?key=1",
    "https://x/#a", 'https://x\\"', "https://x\\n.example", "https://x:0",
])
def test_an_address_that_is_none(address):
    with pytest.raises(SettingsError, match="Line 2 .*must be a web address"):
        parse(f'[cloud]\naddress = "{address}"')


@pytest.mark.parametrize("address", ["http://example.com", "HTTP://127.0.0.1.example.com/v1",
                                     "http://localhost.example"])
def test_an_open_connection_is_only_for_this_mac(address):
    with pytest.raises(SettingsError, match="https://"):
        parse(f'[cloud]\naddress = "{address}"')


@pytest.mark.parametrize("address, host", [
    ("https://API.example.com/v1/", "api.example.com"),
    ("https://api.example.com:8443", "api.example.com:8443"),
    ("http://localhost:1234/v1", "localhost:1234"),
    ("http://127.0.0.1:1234/v1", "127.0.0.1:1234"),
    ("http://[::1]:1234/v1", "[::1]:1234"),
])
def test_the_host_a_key_belongs_to(address, host):
    assert parse(f'[cloud]\naddress = "{address}"').cloud.host == host


def test_a_file_that_is_not_text_or_not_a_file(config):
    config.parent.mkdir()
    config.write_bytes(b'use = "cloud"\n# \xff\n')
    with pytest.raises(SettingsError, match="Line 2 "):
        load()
    config.unlink()
    config.mkdir()
    with pytest.raises(SettingsError, match="Could not use the settings"):
        load()


def test_the_path_is_shown_short(monkeypatch):
    home_file = settings.Path.home() / ".config/openskydive/config.toml"
    monkeypatch.setenv("OPENSKYDIVE_CONFIG", str(home_file))
    with pytest.raises(SettingsError, match="Line 1 of ~/.config/openskydive/config.toml: "):
        parse("x = 1")
