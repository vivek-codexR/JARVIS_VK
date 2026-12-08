# VYRa V1.8.3 Background Voice

This build keeps the working VYRa V1.8 VoiceEngine as the recognition/command base and moves it into an Android foreground microphone service.

## Flow
VYRa -> "Yes Boss. How can I help you?" -> command -> response -> "Any other help chahiye Sir aapko?" -> next command.

The service is intended to keep running when the Kivy UI is closed/minimized. It stops on voice commands such as `Shutdown`, `Shut down`, `Exit`, or `OK thanks`.

`open Google`, `open YouTube`, `open Settings`, and Google voice search remain in the V1.8 command path.

## Important
Android 14+ requires microphone foreground-service declarations. The spec declares `FOREGROUND_SERVICE_MICROPHONE` and the service as `foregroundServiceType=microphone`.

The service is started only while the app is visible after microphone/notification permissions are requested.

## Scheduled reminders (new)

Say: `Remind me to study Python at 7 PM`, `Remind me to exercise tomorrow at 6 AM`, or `Remind me to take a break in 20 minutes`. Say `show reminders` to list upcoming reminders. The foreground service checks saved reminders and speaks them when due, including while the app UI is closed. These are one-time spoken reminders; this version does not execute arbitrary phone actions or send messages automatically.

## Android SDK build fix

The GitHub Actions workflow now installs stable Android Build Tools 35.0.0 and Android Platform 36 before Buildozer runs. It reuses that prepared SDK and disables Buildozer's automatic SDK update so it cannot select the unavailable 38.0.0rc1 release candidate.
