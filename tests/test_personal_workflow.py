from unittest.mock import Mock

import pytest
import requests

from src.api.steam_web_api import SteamWebAPI
from src.config import _write_json
from src.errors import NetworkError
from src.steamworks import dylib_manager
from src.steamworks.ctypes_wrapper import SteamworksCtypes
from src.ui import achievement_menu as menu, credentials, game_selector


@pytest.fixture
def workflow(monkeypatch, tmp_path):
    api = Mock(steam_id="76561197989341403")
    sw = Mock()
    sw.init.return_value = True, ""
    sw.active_steam_id.return_value = api.steam_id
    sw.set_achievement.return_value = True
    sw.store_stats.return_value = True
    monkeypatch.setattr(menu, "SteamworksCtypes", lambda: sw)
    monkeypatch.setattr(menu, "is_steam_running", lambda: True)
    monkeypatch.setattr(menu, "pick_dylib", lambda app_id: tmp_path / "fake")
    monkeypatch.setattr(menu.Confirm, "ask", lambda *a, **kw: True)
    return api, sw, [{"id": "test", "name": "Test", "unlocked": False, "unlock_time": 0}]


@pytest.mark.parametrize("sid", [None, "76561197989341404"])
def test_account_must_match(workflow, sid):
    api, sw, rows = workflow
    sw.active_steam_id.return_value = sid
    menu.apply_achievements(api, {"appid": 42}, rows, "1")
    sw.set_achievement.assert_not_called()
    sw.store_stats.assert_not_called()
    sw.shutdown.assert_called_once()


@pytest.mark.parametrize("number", ["0", "-1", "2", "abc"])
def test_invalid_selection(workflow, monkeypatch, number):
    api, sw, rows = workflow
    monkeypatch.setattr(menu.Prompt, "ask", lambda *args: number)
    menu.apply_achievements(api, {"appid": 42}, rows, "3")
    sw.init.assert_not_called()


@pytest.mark.parametrize("stored,state", [(False, 1), (True, None), (True, 0), (True, 1)])
def test_menu_uses_only_confirmed_state(workflow, stored, state):
    api, sw, rows = workflow
    sw.store_stats.return_value = stored
    api.get_player_achievements.return_value = [] if state is None else [
        {"apiname": "test", "achieved": state, "unlocktime": 123 if state else 0}
    ]
    menu.apply_achievements(api, {"appid": 42}, rows, "1")
    assert rows[0]["unlocked"] is bool(stored and state)
    assert rows[0]["unlock_time"] == (123 if stored and state else 0)
    sw.shutdown.assert_called_once()


def test_no_progress_cannot_be_treated_as_locked(workflow):
    api, _, _ = workflow
    api.get_schema.return_value = [{"name": "A"}]
    api.get_player_achievements.return_value = []
    assert game_selector.load_game_achievements(api, {"appid": 42}) == []


def test_key_not_in_errors_or_log(caplog):
    key = "a" * 32
    api = SteamWebAPI(key, "id")
    api._session = Mock()
    api._session.get.side_effect = requests.ConnectionError("?key=" + key)
    with pytest.raises(NetworkError) as err:
        api._get("https://example.com")
    assert key not in str(err.value)
    assert all(key not in str(vars(r)) for r in caplog.records)


def test_private_config(tmp_path):
    path = tmp_path / "config.json"
    _write_json(path, {"api_key": "test"})
    assert path.stat().st_mode & 0o777 == 0o600


def test_noninteractive_saved_credentials(monkeypatch):
    cfg = {"api_key": "b" * 32, "steam_id": "76561197989341403"}
    monkeypatch.setattr(credentials, "load_config", lambda: cfg)
    assert credentials.setup_credentials(non_interactive=True) == tuple(cfg.values())


def test_changed_library_requires_consent(tmp_path, monkeypatch):
    path = tmp_path / "libsteam_api.dylib"
    monkeypatch.setattr(dylib_manager, "LOCAL_DYLIB", path)
    ask = Mock(side_effect=[True, False])
    monkeypatch.setattr(dylib_manager.Confirm, "ask", ask)
    path.write_bytes(b"first")
    assert dylib_manager._approved(path)
    assert dylib_manager._approved(path)
    path.write_bytes(b"changed")
    assert not dylib_manager._approved(path)
    assert ask.call_count == 2


def test_preserve_existing_appid(tmp_path):
    sw = SteamworksCtypes()
    sw._appid_file = tmp_path / "steam_appid.txt"
    sw._appid_file.write_text("123")
    assert not sw.init(42, tmp_path / "missing")[0]
    sw.shutdown()
    assert sw._appid_file.read_text() == "123"


def test_identity_reads_full_64_bit_value():
    sw = SteamworksCtypes()
    sw.initialized = True
    sw._lib = Mock(spec=["SteamAPI_SteamUser_v023", "SteamAPI_ISteamUser_GetSteamID"])
    sw._lib.SteamAPI_SteamUser_v023.return_value = 123
    sw._lib.SteamAPI_ISteamUser_GetSteamID.return_value = 76561197989341403
    assert sw.active_steam_id() == "76561197989341403"
    sw._lib.SteamAPI_ISteamUser_GetSteamID.assert_called_once_with(123)


def test_confirmed_clear(workflow):
    api, sw, rows = workflow
    rows[0].update(unlocked=True, unlock_time=123)
    api.get_player_achievements.return_value = [{"apiname": "test", "achieved": 0}]
    menu.apply_achievements(api, {"appid": 42}, rows, "2")
    sw.clear_achievement.assert_called_once_with("test")
    assert rows[0]["unlocked"] is False
    assert rows[0]["unlock_time"] == 0


def test_accept_matching_macho(tmp_path, monkeypatch):
    path = tmp_path / "libsteam_api.dylib"
    path.write_bytes(bytes(120 * 1024))
    info = Mock(returncode=0, stdout="Mach-O 64-bit dynamically linked shared library arm64")
    monkeypatch.setattr(dylib_manager.subprocess, "run", Mock(return_value=info))
    assert dylib_manager.validate_dylib(path, host_machine="arm64")[0]
    assert not dylib_manager.validate_dylib(path, host_machine="x86_64")[0]
