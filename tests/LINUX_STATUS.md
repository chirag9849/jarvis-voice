# Linux status of the test files

Measured in a Linux cloud chat (Python 3.13, `requirements-cloud.txt` installed, no PortAudio, no tkinter, no
openwakeword), one file at a time: `timeout 90 python3 -m unittest tests/test_x.py` from the repo root.

- Before the shim: 11 of 129 test files pass (the rest fail at import: `ctypes.windll`, PortAudio, tkinter, uiautomation).
- After the shim: 107 of 129 test files passed; no file hangs or crashes. Since 2026-12-02 two more pass
  (`test_island_fit`, `test_media`: see below). The table lists every test file ("new" = added 2026-12-02)
  except the `test_suite_*` files, which belong to `suite/` and pass on Linux.
- Whole suite (2026-12-02): `python3 -m unittest discover -s tests` runs 3637 tests in ~2 minutes: 27 failures + 16
  errors, all in the files the table marks FAIL, 1 skipped. Those 43 test ids are listed in
  `tests/linux_known_failures.txt`; `python3 tools/ci_linux.py` fails only on a failure outside that list.
- The helper tests (`python3 -m unittest discover -s tools`) need gitleaks 8.21 or newer on the PATH; without it
  the publish-tool tests fail.
- The shim is `tests/_linux_shim.py` (does nothing on Windows). It is loaded by `tests/__init__.py`
  (`python -m unittest tests/test_x.py`) and by `jarvis/__init__.py` (`python -m unittest discover -s tests`;
  only when `unittest` is already imported and the platform is not Windows).
- "Before" is FAIL when the file failed in any way (nearly always one import error that kills the whole file).
- The `test_filing` and `test_idle_cpu` rows (25 Dec 2026) were found on Windows with Linux behaviour faked, not in a
  real Linux run.
- Every remaining failure is Windows paths / Win32 behaviour, a missing package, personal data or the environment (root user).

| Test file | Before | After | Why it still fails |
|---|---|---|---|
| test_action_fixes | FAIL | FAIL (failures=2) | needs Windows: expects Windows paths (`F:\TV\...`, `C:\`) in text |
| test_aec | PASS | PASS |  |
| test_aec_loud | PASS | PASS |  |
| test_agent | FAIL | FAIL (failures=1) | needs Windows: `RealWindowsCallsTest` checks the Win32 INPUT struct size (40), ctypes on Linux gives 56 |
| test_answers | FAIL | PASS |  |
| test_appletv | FAIL | PASS |  |
| test_apps_file | new | PASS |  |
| test_audit_fixes | FAIL | PASS |  |
| test_autostart | FAIL | FAIL (failures=3) | needs Windows: looks for `.venv\Scripts\pythonw.exe` (3 tests) |
| test_backup_brain | FAIL | PASS |  |
| test_brief | FAIL | PASS |  |
| test_catalog | FAIL | PASS |  |
| test_cleanup | FAIL | FAIL (errors=6) | needs Windows: `os.stat().st_file_attributes`, junctions, `cmd` (6 errors) |
| test_cloud_brain | FAIL | PASS |  |
| test_command_sweep_tools | FAIL | PASS |  |
| test_commands | FAIL | PASS |  |
| test_config_first_run | new | PASS |  |
| test_confirm | PASS | PASS |  |
| test_control_and_learning | FAIL | PASS |  |
| test_copied_message | FAIL | PASS |  |
| test_credit | FAIL | PASS |  |
| test_duck | FAIL | PASS |  |
| test_email_and_defaults | FAIL | PASS |  |
| test_entry_point | new | PASS |  |
| test_equity_link | FAIL | PASS |  |
| test_extras_wiring | FAIL | PASS |  |
| test_eyes | FAIL | PASS |  |
| test_false_wakes | FAIL | PASS |  |
| test_fast_lane | FAIL | PASS |  |
| test_fastlane | FAIL | PASS |  |
| test_filing | new | FAIL (failures=5, errors=1) | needs Windows: 6 tests (`OtherDrive`, `Refused`) use Win32 `CopyFileW`, file share locks (Linux renames an open file) and a rename that refuses a taken name (Linux writes over it) |
| test_files | FAIL | FAIL (failures=1) | needs Windows: drive-letter paths (`F:\Saved Downloads\...`) split on `\` |
| test_flow_fixes | FAIL | PASS |  |
| test_full_screen_players | FAIL | PASS |  |
| test_games | FAIL | FAIL (errors=1) | needs Windows: 1 test classifies a `C:\...` game path |
| test_guardian_link | FAIL | PASS |  |
| test_habits | FAIL | PASS |  |
| test_handy_hearing | FAIL | PASS |  |
| test_heard_as | FAIL | PASS |  |
| test_hinglish | FAIL | PASS |  |
| test_hinglish_video | FAIL | PASS |  |
| test_history | FAIL | PASS |  |
| test_idlereplay | FAIL | PASS |  |
| test_idle_cpu | new | FAIL (errors=4) | missing package: `openwakeword` (no Linux wheel on Python 3.12+); 4 wake feature tests |
| test_input_and_allowed | FAIL | PASS |  |
| test_island | FAIL | FAIL (failures=2, errors=1) | needs Windows: `RealWindowsCallsTest` draws real layered windows via tkinter / user32 (3 tests; the other 17 pass) |
| test_island_fit | FAIL | PASS |  |
| test_labels | FAIL | FAIL (failures=1) | needs Windows: `RealWindowsCallsTest` registers a real window class (1 test) |
| test_lead_wiring | FAIL | PASS |  |
| test_learn_wiring | FAIL | PASS |  |
| test_learnlocal | FAIL | PASS |  |
| test_live_fixes | FAIL | PASS |  |
| test_livestate | FAIL | PASS |  |
| test_media | FAIL | PASS |  |
| test_mediaextra | FAIL | FAIL (failures=1) | needs Windows: expects `E:\Movies\Movie.mkv` -> 'Movie.mkv' (backslash path split) |
| test_meeting | FAIL | PASS |  |
| test_memory | PASS | PASS |  |
| test_micwatch | FAIL | PASS |  |
| test_missing_parts | FAIL | PASS |  |
| test_move_and_dots | FAIL | PASS |  |
| test_music_wake | FAIL | PASS |  |
| test_netflix_flow | FAIL | PASS |  |
| test_new_actions | FAIL | PASS |  |
| test_nightly_review | FAIL | PASS |  |
| test_no_key | new | PASS |  |
| test_no_text_cuts | FAIL | PASS |  |
| test_pace | PASS | PASS |  |
| test_patterns | FAIL | PASS |  |
| test_pccontrol | FAIL | FAIL (failures=2) | needs Windows: path splitting with `E:\Docs\...` and a Windows Pictures path (2 tests) |
| test_phoneir | FAIL | PASS |  |
| test_phrase_train | FAIL | PASS |  |
| test_pick_song | FAIL | PASS |  |
| test_players | FAIL | PASS |  |
| test_playlist_song | FAIL | PASS |  |
| test_primary_monitor | FAIL | FAIL (failures=1) | needs Windows: struct sizes assume Windows `c_long` = 4 bytes (8 on Linux) |
| test_profiles | FAIL | PASS |  |
| test_quicklane | FAIL | PASS |  |
| test_relayctl | FAIL | PASS |  |
| test_restricted_and_wake_check | FAIL | PASS |  |
| test_rewake | FAIL | PASS |  |
| test_robustness | FAIL | PASS |  |
| test_routines | FAIL | PASS |  |
| test_run_decided | FAIL | PASS |  |
| test_screen_tiers | FAIL | PASS |  |
| test_scribe | FAIL | PASS |  |
| test_scribe_live | FAIL | PASS |  |
| test_scroll | FAIL | PASS |  |
| test_second_brain | FAIL | FAIL (failures=9, errors=4) | needs Windows: builds `.venv\Scripts\pythonw.exe` paths, so launch / heard.jsonl tests fail (13 tests) |
| test_second_try | FAIL | PASS |  |
| test_selflearn | FAIL | PASS |  |
| test_share_visible | FAIL | PASS |  |
| test_shared_user32 | FAIL | FAIL (failures=1) | needs Windows: real monitor list from user32 (the fake DLL returns none) |
| test_site_identity | FAIL | PASS |  |
| test_soundalike | PASS | PASS |  |
| test_spend | FAIL | PASS |  |
| test_split | FAIL | PASS |  |
| test_spotify_cold | FAIL | FAIL (failures=1, errors=1) | probably needs Windows: 2 `OpenTest` tests ('Starting Spotify' / 'still loading': exe / window lookup); the other tests pass |
| test_spotify_lists | FAIL | PASS |  |
| test_spotify_unblank | PASS | PASS |  |
| test_start_failures | new | PASS |  |
| test_starts_media | FAIL | PASS |  |
| test_steps | FAIL | PASS |  |
| test_stopword | FAIL | PASS |  |
| test_streaming_flow | FAIL | PASS |  |
| test_stress_concurrency | FAIL | PASS |  |
| test_stress_failures | FAIL | FAIL (failures=1) | environment: makes a file unwritable with permissions, but cloud chats run as root so the write succeeds |
| test_stress_helpers | FAIL | FAIL | not a test: helper module named test_*, runs 0 tests (exit code 5, 'NO TESTS RAN') |
| test_stress_inputs | FAIL | PASS |  |
| test_stress_longrun | FAIL | FAIL (errors=1) | needs Windows: `psutil.Process.num_handles` is Windows only |
| test_stress_pc_use | FAIL | PASS |  |
| test_summarize | FAIL | FAIL (failures=1) | needs Windows: the drive index is searched for `\name` (backslash paths), so a Linux path is never found (1 test) |
| test_tab_reuse | FAIL | PASS |  |
| test_taught_rules | FAIL | PASS |  |
| test_telegram_full | FAIL | PASS |  |
| test_telegram_link | FAIL | PASS |  |
| test_tg_buttons | FAIL | PASS |  |
| test_tg_speed | PASS | PASS |  |
| test_tg_voice | PASS | PASS |  |
| test_tg_wiring | FAIL | PASS |  |
| test_timers | FAIL | PASS |  |
| test_typer | FAIL | PASS |  |
| test_vocab | FAIL | PASS |  |
| test_voicelog | FAIL | PASS |  |
| test_volume_and_rules | FAIL | PASS |  |
| test_wake_hold | FAIL | PASS |  |
| test_wake_set | FAIL | PASS |  |
| test_wakecheck | FAIL | PASS |  |
| test_wakeword | FAIL | FAIL (errors=1) | missing package: `openwakeword` (no Linux wheel on Python 3.12+); 1 test, the rest pass |
| test_whisper | FAIL | PASS |  |
| test_whisper_improve | FAIL | FAIL (errors=1) | needs Windows: `write_result` with an `E:\...\` run folder name, basename differs on Linux (1 test) |
| test_whisper_one | PASS | PASS |  |
| test_whisper_split | PASS | PASS |  |
| test_wifi_brave_fixes | FAIL | FAIL (failures=1) | needs Windows: `test_exe_from_the_path` expects `vlc.exe` lookup with Windows PATH rules (1 test) |
| test_wincontrol | FAIL | PASS |  |
| test_wispr | FAIL | PASS |  |
| test_youtube_full_wiring | FAIL | PASS |  |

## Possible real bugs

None open. Two were found and fixed on 2026-12-02:
- `test_media.EyesFallbackTest.test_spotify_not_found` failed on every platform, not because of personal data:
  `playlists.spell` writes "Seedhe Maut", and the test expected "Sidhe Maut". The test now expects the spelling.
- `test_island_fit` `test_width_grows_before_height` / `test_a_step_smaller_font_before_paging`: without Segoe UI the
  stand-in font was always 10 px (`ImageFont.load_default()` ignored the size), so the fit was measured wrong. It
  now keeps the size asked for, and both pass on Linux.

## What the shim fakes (all harmless: return 0 / None / empty, nothing touches a real machine)

`ctypes.windll`, `oledll`, `WinDLL`, `OleDLL`, `WINFUNCTYPE`, `WinError`, `GetLastError`, `HRESULT`; a kernel32 whose
named mutexes only exist inside the test process; `ctypes.memmove` ignoring a null destination (the fake DLLs return 0
where Windows returns a buffer; without this the process segfaults); `winreg` (reads raise FileNotFoundError, writes
refused); `msvcrt`, `comtypes`, `pycaw`, `uiautomation`, `monitorcontrol`, `pythoncom`, `pywintypes`, `tkinter` (only
when the real import fails); `sounddevice` (only when PortAudio is missing; no devices); `subprocess.CREATE_NO_WINDOW`
and friends = 0, `subprocess.STARTUPINFO`; `os.startfile` = no-op. It also appends `tests/` to `sys.path` so
`import test_stress_helpers` works when a file is run by path.
