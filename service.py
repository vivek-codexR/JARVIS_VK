import os
import time
from jnius import autoclass

from jarvis_core import JarvisCore
from main import VoiceEngine


class ServiceApp:
    def __init__(self):
        self.activity = autoclass("org.kivy.android.PythonService").mService
        self.files_dir = str(self.activity.getFilesDir().getAbsolutePath())
        self.data_file = os.path.join(self.files_dir, "jarvis_data.json")
        self.core = JarvisCore(self.data_file)
        self.event_file = os.path.join(self.files_dir, "jarvis_voice_events.txt")

    def show_voice(self, text):
        try:
            with open(self.event_file, "a", encoding="utf-8") as f:
                f.write("EVENT|" + str(text).replace("\n", " ") + "\n")
        except Exception:
            pass


def main():
    app = ServiceApp()
    engine = VoiceEngine(app)
    engine.start()
    try:
        while not engine.destroyed:
            time.sleep(3)
            try:
                due_items = app.core.get_due_reminders()
                for reminder_text in due_items:
                    app.show_voice("REMINDER DUE: " + reminder_text)
                    # Pause recognition while the reminder is spoken so VYRa
                    # does not mistake its own TTS output for a user command.
                    engine.cancel_recognition()
                    engine.speak("Boss, reminder. " + reminder_text)
                    speak_ms = max(2500, min(10000, int(len(reminder_text) * 75 + 1800)))
                    engine.post_main(engine.start_recognition, speak_ms)
            except Exception as reminder_error:
                app.show_voice("Reminder scheduler error: " + str(reminder_error))
    except KeyboardInterrupt:
        pass
    finally:
        try:
            engine.shutdown()
        except Exception:
            pass


if __name__ == "__main__":
    main()
