
import pytest

from openskydive.never import Never
from openskydive.settings import Cloud, Settings, SettingsError, load, parse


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


@pytest.mark.parametrize("text, line, words", [
    ('# hello\nuse = "cloud', 2, "can’t be read"),
    ('use = "clod"', 1, '"cloud" or "local"'),
    ('model = "x"', 1, "no setting 'model'"),
    ('[never]\napps = ["Discord", 5]', 2, "apps must be a list"),
    ('[never]\nsites = [\n"a.example",\n""]', 2, "'' in it, which is not a website"),
    ('[never]\nsites = ["mybank"]', 2, "'mybank' in it, which is not a website"),
    ('[never]\ntab_word = ["Netbank"]', 2, "no setting 'tab_word' in [never]"),
    ("never = []", 1, "must be a section"),
    ("[cloud]\n\naddress = 5", 3, "must be a web address"),
])
def test_a_mistake_is_reported_with_its_line(config, text, line, words):
    with pytest.raises(SettingsError) as caught:
        parse(text)
    message = str(caught.value)
    assert message.startswith(f"Line {line} of {config}: ") and words in message
    assert "\n" not in message  # the panel shows the first line only


@pytest.mark.parametrize("address", [
    "example.com/v1", "https://x:99999", "https://user:pw@example.com",
    "https://good.example\\\\@bad.example",
])
def test_an_address_that_is_none(address):
    with pytest.raises(SettingsError, match="Line 2 .*must be a web address"):
        parse(f'[cloud]\naddress = "{address}"')


@pytest.mark.parametrize("address", ["http://example.com", "HTTP://127.0.0.1.example.com/v1"])
def test_an_open_connection_is_only_for_this_mac(address):
    with pytest.raises(SettingsError, match="https://"):
        parse(f'[cloud]\naddress = "{address}"')


def test_chatgpt_auth_requires_openai_address():
    good = parse('[cloud]\naddress = "https://api.openai.com/v1"\nauth = "chatgpt"\nmodel = "gpt-6-luna"\n')
    assert good.cloud.auth == "chatgpt" and good.cloud.host == "api.openai.com"
    assert parse('[cloud]\nauth = "key"\n').cloud.auth == "key"

    with pytest.raises(SettingsError, match='Line 2 .*must be "key", "chatgpt", or ""'):
        parse('[cloud]\nauth = "oauth"\n')

    # Default address (Google) rejected when auth = "chatgpt".
    with pytest.raises(SettingsError, match='Line 2 .*https://api.openai.com/v1'):
        parse('[cloud]\nauth = "chatgpt"\n')

    # Non-OpenAI address rejected on the address line so tokens are never sent elsewhere.
    with pytest.raises(SettingsError, match='Line 2 .*https://api.openai.com/v1'):
        parse('[cloud]\naddress = "https://evil.example/v1"\nauth = "chatgpt"\n')

    with pytest.raises(SettingsError, match='Line 2 .*https://api.openai.com/v1'):
        parse('[cloud]\naddress = "https://api.openai.com:8443/v1"\nauth = "chatgpt"\n')
