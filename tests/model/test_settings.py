
import pytest

from jumpseat import settings
from jumpseat.model import key
from jumpseat.never import Never
from jumpseat.settings import (
    CLOUD_SERVICES,
    Cloud,
    Local,
    Settings,
    SettingsError,
    format_toml,
    load,
    parse,
    save,
    service_by_id,
    service_for_address,
    validate_cloud,
    validate_local,
)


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
    "example.com/v1", "https://a..example", "https://[:::]", "https://x:99999", "https://user:pw@example.com",
    "https://good.example\\\\@bad.example",
])
def test_an_address_that_is_none(address):
    with pytest.raises(SettingsError, match="Line 2 .*must be a web address"):
        parse(f'[cloud]\naddress = "{address}"')


@pytest.mark.parametrize("address", ["http://example.com", "HTTP://127.0.0.1.example.com/v1", "http://127.0.0.2"])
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


def test_cloud_services_catalog_and_lookups():
    ids = [s.id for s in CLOUD_SERVICES]
    assert ids == ["gemini", "openai", "openrouter", "cerebras"]
    for svc in CLOUD_SERVICES:
        assert svc.default_model in [m.id for m in svc.tested_models]
        assert service_by_id(svc.id) is svc
        assert service_for_address(svc.address) is svc
        assert service_for_address(svc.address + "/") is svc
        assert validate_cloud(Cloud(svc.address, svc.default_model, svc.default_thinking)) == {}
    assert service_by_id("unknown") is None
    assert service_for_address("https://custom.example/v1") is None
    assert service_by_id("gemini").has_tier is True
    assert service_by_id("openai").has_tier is True
    assert service_by_id("openrouter").has_tier is False
    assert service_by_id("cerebras").has_tier is False


def test_validate_cloud_reports_field_errors():
    assert validate_cloud(Cloud()) == {}
    errors = validate_cloud(Cloud("http://example.com/v1", "bad model", "extreme", "123", "oauth"))
    assert set(errors) == {"address", "model", "thinking", "tier", "auth"}
    assert "https://" in errors["address"]
    chatgpt_err = validate_cloud(Cloud("https://generativelanguage.googleapis.com/v1beta/openai",
                                       "gemini-3.5-flash-lite", "minimal", "", "chatgpt"))
    assert "api.openai.com" in chatgpt_err["address"]


@pytest.mark.parametrize("target", [
    Settings(),
    Settings(
        use="cloud",
        cloud=Cloud(
            address="https://api.openai.com/v1",
            model="gpt-5.4-mini",
            thinking="low",
            tier="",
            auth="chatgpt",
        ),
        never=Never(("Discord", 'Weird "App"'), ("mybank.example",), tab_words=("Netbank",)),
    ),
    Settings(
        use="cloud",
        cloud=Cloud(
            address="https://generativelanguage.googleapis.com/v1beta/openai",
            model="gemini-3.6-flash",
            thinking="medium",
            tier="priority",
            auth="key",
        ),
    ),
    Settings(
        use="local",
        cloud=Cloud(
            address="https://api.cerebras.ai/v1",
            model="qwen-3.8-27b",
            thinking="",
        ),
        never=Never(("Terminal",)),
    ),
])
def test_format_toml_and_save_round_trip(config, target):
    text = format_toml(target)
    assert "# Settings of Jumpseat." in text
    assert "# Keys and sign-in tokens are not kept here." in text
    parsed = parse(text)
    assert parsed.use == target.use
    assert parsed.cloud == target.cloud
    assert parsed.never.apps == target.never.apps
    assert parsed.never.sites == target.never.sites
    assert parsed.never.tab_words == target.never.tab_words

    written = save(target)
    assert written == config
    assert load() == parsed
    assert not list(config.parent.glob("*.tmp"))


def test_save_refuses_invalid_settings_without_touching_file(config):
    config.parent.mkdir(parents=True)
    original = 'use = "cloud"\n'
    config.write_text(original, encoding="utf-8")
    bad = Settings(cloud=Cloud(address="http://insecure.example/v1"))
    with pytest.raises(SettingsError):
        save(bad)
    assert config.read_text(encoding="utf-8") == original


def test_key_has_checks_existence_without_exposing_secret(keychain):
    host = "generativelanguage.googleapis.com"
    assert key.has(host) is False
    key.store(host, "super-secret-value")
    assert key.has(host) is True
    assert key.has("api.openai.com") is False
    assert key.delete(host) is True
    assert key.has(host) is False


def test_local_section_defaults_parsing_and_validation(config):
    assert parse('use = "local"\n').local == Local(model="4b")
    assert parse('use = "local"\n[local]\nmodel = "4b"\n').local == Local(model="4b")
    assert parse('use = "local"\n[local]\nmodel = "9b"\n').local == Local(model="9b")
    assert validate_local(Local("4b")) == {}
    assert validate_local(Local("9b")) == {}
    assert "model" in validate_local(Local("7b"))

    with pytest.raises(SettingsError, match=r'Line 2 .*model must be "4b" or "9b"'):
        parse('[local]\nmodel = "7b"\n')
    with pytest.raises(SettingsError, match=r'Line 2 .*model must be "4b" or "9b"'):
        parse('[local]\nmodel = "4B"\n')
    with pytest.raises(SettingsError, match="Line 2 .*no setting 'size' in \\[local\\]"):
        parse('[local]\nsize = "9b"\n')
    with pytest.raises(SettingsError, match="Line 1 .*must be a section"):
        parse('local = "9b"\n')


def test_local_section_round_trips_in_canonical_toml(config):
    target = Settings(use="local", local=Local(model="9b"))
    text = format_toml(target)
    assert "[local]" in text
    assert 'model = "9b"' in text
    assert parse(text) == target
    save(target)
    assert load().use == "local"
    assert load().local == Local(model="9b")


def test_save_keeps_a_symlinked_file_a_symlink(tmp_path, monkeypatch):
    real, link = tmp_path / "dotfiles.toml", tmp_path / "config.toml"
    real.write_text(settings.TEMPLATE, encoding="utf-8")
    link.symlink_to(real)
    monkeypatch.setenv("JUMPSEAT_CONFIG", str(link))
    settings.save(settings.Settings(use="local"))
    assert link.is_symlink() and 'use = "local"' in real.read_text(encoding="utf-8")


def test_approve_setting_defaults_validates_and_round_trips(config):
    assert parse("").approve == "some"
    assert parse('approve = "some"\n').approve == "some"
    assert parse('approve = "nothing"\n').approve == "nothing"
    with pytest.raises(SettingsError, match=r'Line 1 .*approve must be "some" or "nothing"'):
        parse('approve = "all"\n')

    target = Settings(approve="nothing")
    text = format_toml(target)
    assert 'approve = "nothing"' in text
    assert parse(text) == target
    save(target)
    assert load().approve == "nothing"


def test_cloud_models_subtable_parses_validates_and_round_trips(config):
    target = Settings(
        cloud=Cloud(
            address="https://api.openai.com/v1",
            model="gpt-6-luna",
            thinking="low",
            auth="chatgpt",
        ),
        cloud_models=(
            ("gemini", "gemini-3.6-flash"),
            ("openai", "gpt-5.4"),
            ("openai_chatgpt", "gpt-6-luna"),
            ("cerebras", "qwen-3.8-27b"),
        ),
    )
    text = format_toml(target)
    assert "[cloud.models]" in text
    assert 'openai_chatgpt = "gpt-6-luna"' in text
    assert parse(text) == target
    save(target)
    assert load().cloud_models == target.cloud_models

    # with_saved_cloud_model preserves existing entries and records named services in canonical order.
    updated = settings.with_saved_cloud_model(
        (),
        Cloud(address="https://api.cerebras.ai/v1", model="qwen-3.8-27b"),
        Cloud(address="https://api.openai.com/v1", model="gpt-6-luna", auth="chatgpt"),
        Cloud(address="https://custom.example/v1", model="my-custom"),
    )
    assert updated == (("openai_chatgpt", "gpt-6-luna"), ("cerebras", "qwen-3.8-27b"))

    with pytest.raises(SettingsError, match=r"Line 2 .*models must be a section: \[cloud\.models\]"):
        parse('[cloud]\nmodels = "gpt-6-luna"\n')
    with pytest.raises(SettingsError, match=r"Line 2 .*no setting 'bogus' in \[cloud\.models\]"):
        parse('[cloud.models]\nbogus = "gpt-6-luna"\n')
    with pytest.raises(SettingsError, match=r"Line 2 .*openai_chatgpt must be the name of a model"):
        parse('[cloud.models]\nopenai_chatgpt = "has spaces"\n')


def test_cloud_thinking_levels_subtable_parses_validates_and_round_trips(config):
    target = Settings(
        cloud=Cloud(
            address="https://api.openai.com/v1",
            model="gpt-6-luna",
            thinking="medium",
            auth="chatgpt",
        ),
        cloud_thinking=(
            ("google/gemini-3.5-flash-lite", ""),
            ("gpt-6-luna", "medium"),
            ("gpt-6.1-terra", "low"),
        ),
    )
    text = format_toml(target)
    assert "[cloud.thinking_levels]" in text
    assert '"gpt-6-luna" = "medium"' in text
    assert '"gpt-6.1-terra" = "low"' in text
    assert '"google/gemini-3.5-flash-lite" = ""' in text
    assert parse(text) == target
    save(target)
    assert load().cloud_thinking == target.cloud_thinking

    # with_saved_cloud_thinking preserves existing entries, includes custom models, and later clouds win.
    updated = settings.with_saved_cloud_thinking(
        (("gpt-6-luna", "low"),),
        Cloud(address="https://api.openai.com/v1", model="gpt-6.1-terra", thinking="low", auth="chatgpt"),
        Cloud(address="https://api.openai.com/v1", model="gpt-6-luna", thinking="medium", auth="chatgpt"),
        Cloud(address="https://custom.example/v1", model="my-custom", thinking="high"),
    )
    assert updated == (
        ("gpt-6-luna", "medium"),
        ("gpt-6.1-terra", "low"),
        ("my-custom", "high"),
    )

    with pytest.raises(
        SettingsError, match=r"Line 2 .*thinking_levels must be a section: \[cloud\.thinking_levels\]"
    ):
        parse('[cloud]\nthinking_levels = "low"\n')
    with pytest.raises(SettingsError, match=r"Line 2 .*must be the name of a model"):
        parse('[cloud.thinking_levels]\n"has spaces" = "low"\n')
    with pytest.raises(SettingsError, match=r"Line 2 .*gpt-6-luna must be one of"):
        parse('[cloud.thinking_levels]\n"gpt-6-luna" = "ultra"\n')


def test_cloud_tiers_subtable_parses_validates_and_round_trips(config):
    target = Settings(
        cloud=Cloud(
            address="https://api.openai.com/v1",
            model="gpt-6-luna",
            thinking="medium",
            tier="priority",
            auth="chatgpt",
        ),
        cloud_tiers=(
            ("gemini-3.6-flash", "priority"),
            ("gpt-6-luna", "priority"),
            ("gpt-6.1-terra", ""),
        ),
    )
    text = format_toml(target)
    assert "[cloud.tiers]" in text
    assert '"gpt-6-luna" = "priority"' in text
    assert '"gpt-6.1-terra" = ""' in text
    assert parse(text) == target
    save(target)
    assert load().cloud_tiers == target.cloud_tiers

    # with_saved_cloud_tier records tier-capable services only, in canonical order (later clouds win).
    updated = settings.with_saved_cloud_tier(
        (("gpt-6-luna", ""),),
        Cloud(address="https://api.openai.com/v1", model="gpt-6.1-terra", tier="", auth="chatgpt"),
        Cloud(address="https://api.openai.com/v1", model="gpt-6-luna", tier="priority", auth="chatgpt"),
        Cloud(address="https://api.cerebras.ai/v1", model="qwen-3.8-27b", tier=""),
        Cloud(address="https://custom.example/v1", model="my-custom", tier="priority"),
    )
    assert updated == (
        ("gpt-6-luna", "priority"),
        ("gpt-6.1-terra", ""),
    )

    with pytest.raises(
        SettingsError, match=r"Line 2 .*tiers must be a section: \[cloud\.tiers\]"
    ):
        parse('[cloud]\ntiers = "priority"\n')
    with pytest.raises(SettingsError, match=r"Line 2 .*must be the name of a model"):
        parse('[cloud.tiers]\n"has spaces" = "priority"\n')
    with pytest.raises(SettingsError, match=r"Line 2 .*gpt-6-luna must be a word"):
        parse('[cloud.tiers]\n"gpt-6-luna" = "BAD TIER"\n')


def test_how_long_a_request_is_remembered(config):
    assert settings.parse('').remember_seconds == 120
    changed = settings.parse('remember_seconds = 30')
    assert settings.parse(format_toml(changed)).remember_seconds == 30
    with pytest.raises(settings.SettingsError, match="0 to 3600"):
        settings.parse('remember_seconds = "long"')


def test_cloud_memory_settings_default_validate_and_round_trip(config):
    # Existing files without the two new settings get the defaults, whatever remember_seconds says.
    for text in ("", "remember_seconds = 0\n", "remember_seconds = 30\n"):
        parsed = parse(text)
        assert parsed.remember_requests == 5
        assert parsed.remember_minutes == 10

    for requests, minutes in ((0, 1), (3, 25), (10, 60)):
        target = Settings(remember_requests=requests, remember_minutes=minutes)
        save(target)
        loaded = load()
        assert loaded.remember_requests == requests
        assert loaded.remember_minutes == minutes

    for bad in (
        "remember_requests = -1\n",
        "remember_requests = 11\n",
        "remember_requests = true\n",
        'remember_requests = "5"\n',
    ):
        with pytest.raises(SettingsError, match=r"Line 1 .*remember_requests .*0 to 10"):
            parse(bad)

    for bad in (
        "remember_minutes = 0\n",
        "remember_minutes = 61\n",
        "remember_minutes = false\n",
        'remember_minutes = "10"\n',
    ):
        with pytest.raises(SettingsError, match=r"Line 1 .*remember_minutes .*1 to 60"):
            parse(bad)


@pytest.mark.parametrize("value", ["plain", "grouped"])
def test_the_old_screen_list_setting_is_ignored_and_not_written_again(config, value):
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(f'screen_list = "{value}"\nuse = "local"\n')
    assert load() == parse('use = "local"\n')
    save(load())
    assert "screen_list" not in config.read_text() + settings.TEMPLATE
