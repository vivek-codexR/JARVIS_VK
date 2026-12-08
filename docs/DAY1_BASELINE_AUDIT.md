# VYRa 2.0 — Day 1 Baseline Audit

Audit date: 2026-12-08  
Repository: `vivek-codexR/JARVIS_VK`  
Baseline branch: `main`  
Development branch: `vyra-2.0/day1-baseline-tests`

## Product target

VYRa 2.0 is a hybrid AI personal assistant for the target Android 14 device. The user will open the app when they want to talk to VYRa or manage tasks. Continuous wake-word listening is not a requirement for this milestone.

Required behavior:
- Natural Hindi, English, and Hinglish conversation using a cloud AI provider.
- OpenAI as the primary AI provider, with an optional free-provider fallback.
- Local task/reminder storage and scheduling so saved reminders do not depend on internet or AI availability.
- Voice task creation plus manual task review, edit, and deletion.
- Reminders should fire when the app UI is closed and the phone is locked, subject to Android power, permission, and force-stop restrictions.
- Recover scheduled reminders after device reboot.

## Verified baseline

- The `main` branch has a working GitHub Actions APK build workflow.
- Latest observed successful build before this Day 1 branch: run `48022043602`, commit `df73c14bdeb393c52cb9e39a28ffef8a2dea49d8`.
- Existing app uses Kivy/Python with Pyjnius.
- `jarvis_core.py` persists tasks and reminders in a JSON file.
- `main.py` contains a basic one-time reminder phrase parser and voice command handling.
- `service.py` polls `get_due_reminders()` every three seconds and speaks due reminders.
- The app starts a foreground microphone service after requesting microphone and notification permissions.

## Important gaps found

1. Existing reminders are not Android scheduled alarms. They are found by a three-second polling loop in the foreground microphone service.
2. Reminder delivery is therefore coupled to that service remaining alive; it is not yet a decoupled, alarm-only background feature.
3. No Android `AlarmManager` / `BroadcastReceiver` reminder delivery or boot rescheduling implementation was found in the inspected source files.
4. `buildozer.spec` currently declares microphone/notification/foreground-service permissions, but no boot-completed or exact-alarm permission declarations were found.
5. Current reminder parsing is narrow. For example, natural phrases such as “2 PM par ride ke liye yaad dilana” and multi-task daily planning need broader date/time and intent parsing.
6. The current command engine is mostly rule/alias based; there is no integrated LLM conversation layer or durable conversation-context manager.
7. The UI's RESTART VOICE button only displays a status message instead of invoking the service restart path.
8. Speech partial and final callbacks can both initiate wake-word handling; duplicate-event protection needs a deliberate state machine.
9. TTS listening restart is estimated from text length rather than a reliable utterance-completion callback.
10. The current workflow builds an APK but previously had no automated core regression tests.

## Day 1 work started

- Created a separate development branch so the production `main` branch remains untouched.
- Added baseline unit tests for command normalization, task persistence/completion/deletion, reminder persistence/listing, and due-reminder one-time delivery.
- Added a CI step to run those tests before the Android build.

## Day 1 exit criteria

- The new regression tests must pass in CI.
- Existing APK build must still succeed on the development branch.
- No production branch changes until the branch is reviewed and its tests pass.

## Next engineering sequence

1. Verify baseline tests and build on the development branch.
2. Separate reminder scheduling from the microphone foreground service.
3. Implement Android alarm delivery, notification/TTS behavior, and reboot recovery.
4. Expand date/time/task parsing and manual task management.
5. Add the hybrid AI provider layer behind a secure backend; never embed provider API keys in the APK.
6. Add device-level test cases for locked screen, app process closed, reboot, offline mode, and battery restrictions.
