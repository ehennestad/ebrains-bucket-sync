"""The configuration folder, as spec/README.md#configuration-folder gives it."""

from pathlib import Path

import pytest

from ebrains_bucket_sync.auth import TokenStore
from ebrains_bucket_sync.config import CONFIG_DIR_VARIABLE, config_dir

HOME = Path("/home/ada")


def test_macos_uses_application_support():
    folder = config_dir(platform="darwin", environ={}, home=HOME)

    assert folder == HOME / "Library" / "Application Support" / "ebrains-bucket-sync"


def test_windows_uses_local_appdata():
    environ = {"LOCALAPPDATA": "C:/Users/ada/AppData/Local"}

    folder = config_dir(platform="win32", environ=environ, home=HOME)

    assert folder == Path("C:/Users/ada/AppData/Local") / "ebrains-bucket-sync"


def test_windows_without_local_appdata_uses_the_home_folder():
    folder = config_dir(platform="win32", environ={}, home=HOME)

    assert folder == HOME / "AppData" / "Local" / "ebrains-bucket-sync"


def test_other_platforms_use_xdg_config_home():
    folder = config_dir(platform="linux", environ={"XDG_CONFIG_HOME": "/xdg"}, home=HOME)

    assert folder == Path("/xdg") / "ebrains-bucket-sync"


def test_other_platforms_fall_back_to_dot_config_when_xdg_is_unset_or_empty():
    unset = config_dir(platform="linux", environ={}, home=HOME)
    empty = config_dir(platform="linux", environ={"XDG_CONFIG_HOME": ""}, home=HOME)

    assert unset == empty == HOME / ".config" / "ebrains-bucket-sync"


@pytest.mark.parametrize(
    "platform, custom",
    [
        ("darwin", "/custom"),
        ("linux", "/custom"),
        ("win32", "C:/custom"),
        ("win32", "C:\\custom"),
        ("win32", "//server/share/custom"),
    ],
)
def test_the_environment_variable_names_the_folder_on_every_platform(platform, custom):
    environ = {CONFIG_DIR_VARIABLE: custom, "XDG_CONFIG_HOME": "/xdg", "LOCALAPPDATA": "C:/l"}

    assert config_dir(platform=platform, environ=environ, home=HOME) == Path(custom)


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
@pytest.mark.parametrize("value", ["relative/config", "~/config"])
def test_a_relative_environment_variable_is_refused(platform, value):
    with pytest.raises(ValueError, match="EBRAINS_BUCKET_SYNC_CONFIG_DIR must be an absolute path"):
        config_dir(platform=platform, environ={CONFIG_DIR_VARIABLE: value}, home=HOME)


@pytest.mark.parametrize("value", ["/config", "\\config", "C:config"])
def test_windows_refuses_a_path_that_depends_on_the_current_drive_or_its_folder(value):
    with pytest.raises(ValueError, match="must be an absolute path.*starts with a drive"):
        config_dir(platform="win32", environ={CONFIG_DIR_VARIABLE: value}, home=HOME)


def test_an_empty_environment_variable_is_ignored():
    folder = config_dir(platform="linux", environ={CONFIG_DIR_VARIABLE: ""}, home=HOME)

    assert folder == HOME / ".config" / "ebrains-bucket-sync"


def test_tokens_are_kept_in_the_configuration_folder(tmp_path, monkeypatch):
    monkeypatch.setenv(CONFIG_DIR_VARIABLE, str(tmp_path))

    assert TokenStore().path == tmp_path / "tokens.json"
