import os
import re
import time
import difflib
from datetime import datetime, timedelta

from kivy.app import App
from kivy.clock import Clock
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.textinput import TextInput
from kivy.uix.scrollview import ScrollView

from android.runnable import run_on_ui_thread


from jarvis_core import JarvisCore


class RecognitionListener(__import__('jnius').PythonJavaClass):
    __javainterfaces__ = ["android/speech/RecognitionListener"]

    def __init__(self, owner):
        super().__init__()
        self.owner = owner

    @__import__('jnius').java_method("(Landroid/os/Bundle;)V")
    def onReadyForSpeech(self, params):
        self.owner.voice_status("LISTENING — say VYRa")

    @__import__('jnius').java_method("()V")
    def onBeginningOfSpeech(self):
        self.owner.voice_status("HEARING YOU...")

    @__import__('jnius').java_method("([F)V")
    def onRmsChanged(self, rms):
        pass

    @__import__('jnius').java_method("([B)V")
    def onBufferReceived(self, buffer):
        pass

    @__import__('jnius').java_method("()V")
    def onEndOfSpeech(self):
        pass

    @__import__('jnius').java_method("(I)V")
    def onError(self, error):
        self.owner.voice_error(error)

    @__import__('jnius').java_method("(Landroid/os/Bundle;)V")
    def onResults(self, results):
        self.owner.voice_results(results)

    @__import__('jnius').java_method("(Landroid/os/Bundle;)V")
    def onPartialResults(self, results):
        self.owner.voice_partial(results)

    @__import__('jnius').java_method("(ILandroid/os/Bundle;)V")
    def onEvent(self, eventType, params):
        pass


class TTSInitListener(__import__('jnius').PythonJavaClass):
    __javainterfaces__ = ["android/speech/tts/TextToSpeech$OnInitListener"]

    def __init__(self, owner):
        super().__init__()
        self.owner = owner

    @__import__('jnius').java_method("(I)V")
    def onInit(self, status):
        self.owner.tts_initialized(status)


class VoiceEngine:
    """Voice engine with one hard rule: every SpeechRecognizer operation is
    posted to Android's main application looper.

    RecognitionListener callbacks can arrive from a binder/service thread, so
    we NEVER call SpeechRecognizer.cancel/destroy/startListening directly from
    those callbacks.
    """

    def __init__(self, app):
        self.app = app
        self.J = __import__('jnius')
        autoclass = self.J.autoclass
        self.Intent = autoclass("android.content.Intent")
        self.RecognizerIntent = autoclass("android.speech.RecognizerIntent")
        self.SpeechRecognizer = autoclass("android.speech.SpeechRecognizer")
        self.TTS = autoclass("android.speech.tts.TextToSpeech")
        self.Locale = autoclass("java.util.Locale")
        self.ArrayList = autoclass("java.util.ArrayList")
        self.AudioAttributesBuilder = autoclass("android.media.AudioAttributes$Builder")
        self.Handler = autoclass("android.os.Handler")
        self.Looper = autoclass("android.os.Looper")

        # Android SpeechRecognizer requires its API methods to run on the
        # application's main thread. This handler is our single gatekeeper.
        self.main_handler = self.Handler(self.Looper.getMainLooper())

        self.recognizer = None
        self.listener = RecognitionListener(self)
        self.tts = None
        self.tts_init_listener = TTSInitListener(self)
        self.tts_ready = False
        self.language_ok = False
        self.awake = False
        self.last_wake = 0.0
        self.starting = False
        self.destroyed = False
        self.last_command_at = 0.0
        self.command_cooldown = 1.2
        self.speaking = False
        self.initial_listen_pending = False
        self.startup_tts_pending = False
        self.pending_followup = None
        self.pending_timetable_time = None
        self.pending_followup = None
        self.pending_timetable_time = None

    class MainRunnable(__import__('jnius').PythonJavaClass):
        __javainterfaces__ = ["java/lang/Runnable"]

        def __init__(self, fn):
            super().__init__()
            self.fn = fn

        @__import__('jnius').java_method("()V")
        def run(self):
            try:
                self.fn()
            except Exception as e:
                # Do not let a Java-main-thread callback kill the recognizer.
                try:
                    self.fn_error(e)
                except Exception:
                    pass

    def post_main(self, fn, delay_ms=0):
        runnable = self.MainRunnable(fn)
        # Keep a Python reference alive until Java has executed the Runnable.
        if not hasattr(self, "_runnables"):
            self._runnables = []
        self._runnables.append(runnable)

        def cleanup_run():
            try:
                fn()
            except Exception as e:
                self.ui("Main-thread error: " + str(e))
            finally:
                try:
                    self._runnables.remove(runnable)
                except Exception:
                    pass
        # Replace callback target used by run().
        runnable.fn = cleanup_run
        try:
            if delay_ms:
                self.main_handler.postDelayed(runnable, int(delay_ms))
            else:
                self.main_handler.post(runnable)
        except Exception:
            try:
                self._runnables.remove(runnable)
            except Exception:
                pass

    def ui(self, text):
        # Kivy UI updates belong on Kivy's event loop, not a recognizer binder
        # callback thread.
        try:
            Clock.schedule_once(lambda *_: self.app.show_voice(str(text)), 0)
        except Exception:
            pass

    def start(self):
        try:
            if not self.SpeechRecognizer.isRecognitionAvailable(self.app.activity):
                self.ui("Speech recognition is NOT available on this phone.")
                return
            self.ui("Voice engine starting...")
            self.post_main(self.init_tts, 100)
            # Recognition is started after the startup TTS finishes. This
            # prevents VYRa from listening to its own startup voice.
        except Exception as e:
            self.ui("Voice start error: " + str(e))

    # ---------------- TTS ----------------
    def init_tts(self):
        try:
            if self.tts is None:
                self.tts = self.TTS(self.app.activity, self.tts_init_listener)
        except Exception as e:
            self.ui("TTS creation error: " + str(e))

    def tts_initialized(self, status):
        # TTS init callback may not be the Kivy thread. Keep Android calls
        # serialized on the main looper too.
        self.post_main(lambda: self._tts_initialized_main(status), 0)

    def _tts_initialized_main(self, status):
        if status != self.TTS.SUCCESS:
            self.ui("TTS initialization failed: " + str(status))
            return
        try:
            result = self.tts.setLanguage(self.Locale("en", "IN"))
            if result in (self.TTS.LANG_MISSING_DATA, self.TTS.LANG_NOT_SUPPORTED):
                result = self.tts.setLanguage(self.Locale.US)
            self.language_ok = result not in (
                self.TTS.LANG_MISSING_DATA,
                self.TTS.LANG_NOT_SUPPORTED,
            )
            try:
                attrs = (self.AudioAttributesBuilder()
                         .setUsage(1)
                         .setContentType(1)
                         .build())
                self.tts.setAudioAttributes(attrs)
            except Exception:
                pass
            self.tts_ready = self.language_ok
            self.ui("TTS READY • language=" + str(result))
            if self.tts_ready:
                # Do not start SpeechRecognizer while VYRa is speaking its
                # startup message. Otherwise the recognizer can hear the TTS
                # output and/or immediately return ERROR_NO_MATCH (7).
                self.startup_tts_pending = True
                self.initial_listen_pending = True
                self.post_main(lambda: self.speak("VYRa voice system online."), 250)
            else:
                self.post_main(self.start_recognition, 500)
        except Exception as e:
            self.ui("TTS setup error: " + str(e))

    def speak(self, text):
        # speak() itself is always posted to Android main looper.
        self.post_main(lambda: self._speak_main(str(text)), 0)

    def _speak_main(self, text):
        if not self.tts_ready or self.tts is None:
            self.ui("TTS not ready")
            return
        try:
            # Use the stable 3-argument TextToSpeech overload here.
            # The 4-argument utterance-ID overload was producing a PyJNIus
            # argument/overload exception on the target Android build.
            self.speaking = True
            result = self.tts.speak(str(text), self.TTS.QUEUE_FLUSH, None)
            if result == self.TTS.SUCCESS:
                self.ui("TTS SPEAKING • voice output active")
                duration_ms = max(1400, min(12000, int(len(str(text)) * 65 + 700)))
                self.post_main(self._tts_finished, duration_ms)
            else:
                self.ui("TTS REJECTED • code=" + str(result))
                self._tts_finished()
        except Exception as e:
            self.ui("TTS speak error: " + str(e))
            self._tts_finished()

    def _tts_finished(self):
        self.speaking = False
        if self.destroyed:
            return
        if self.startup_tts_pending:
            self.startup_tts_pending = False
            if self.initial_listen_pending:
                self.initial_listen_pending = False
                self.post_main(self.start_recognition, 250)
            return
        if self.awake:
            self.post_main(self.start_recognition, 250)

    # ---------------- Speech recognition ----------------
    def make_intent(self):
        intent = self.Intent(self.RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
        intent.putExtra(self.RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                        self.RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
        intent.putExtra(self.RecognizerIntent.EXTRA_PARTIAL_RESULTS, True)
        intent.putExtra(self.RecognizerIntent.EXTRA_MAX_RESULTS, 5)
        intent.putExtra(self.RecognizerIntent.EXTRA_LANGUAGE, "en-IN")
        try:
            allowed = self.ArrayList()
            allowed.add("en-IN")
            allowed.add("hi-IN")
            intent.putExtra(self.RecognizerIntent.EXTRA_ENABLE_LANGUAGE_DETECTION, True)
            intent.putExtra(self.RecognizerIntent.EXTRA_LANGUAGE_DETECTION_ALLOWED_LANGUAGES, allowed)
            intent.putExtra(self.RecognizerIntent.EXTRA_ENABLE_LANGUAGE_SWITCH,
                            self.RecognizerIntent.LANGUAGE_SWITCH_BALANCED)
            intent.putExtra(self.RecognizerIntent.EXTRA_LANGUAGE_SWITCH_ALLOWED_LANGUAGES, allowed)
        except Exception:
            # Older recognition providers may not support API 34 language switch extras.
            pass
        return intent

    def start_recognition(self):
        # THIS METHOD MUST ONLY BE ENTERED VIA post_main().
        if self.destroyed or self.starting:
            return
        self.starting = True
        try:
            if self.recognizer is not None:
                try:
                    self.recognizer.cancel()
                except Exception:
                    pass
                try:
                    self.recognizer.destroy()
                except Exception:
                    pass
                self.recognizer = None

            self.recognizer = self.SpeechRecognizer.createSpeechRecognizer(self.app.activity)
            self.recognizer.setRecognitionListener(self.listener)
            self.recognizer.startListening(self.make_intent())
            self.ui("LISTENING • say VYRa")
        except Exception as e:
            self.ui("Recognizer error: " + str(e))
            self.post_main(self.start_recognition, 1500)
        finally:
            self.starting = False

    def cancel_recognition(self):
        def work():
            try:
                if self.recognizer is not None:
                    self.recognizer.cancel()
            except Exception:
                pass
        self.post_main(work, 0)

    @staticmethod
    def normalize(text):
        text = str(text).lower().strip()
        replacements = {
            "vy ra": "vyra", "v y ra": "vyra", "vai ra": "vyra", "vaira": "vyra",
            "vira": "vyra", "वायरा": "vyra", "वाय रा": "vyra",
        }
        for a, b in replacements.items():
            text = text.replace(a, b)
        return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text)).strip()

    @classmethod
    def has_wake(cls, text):
        n = cls.normalize(text)
        if "vyra" in n:
            return True
        for token in n.split():
            if len(token) >= 3 and difflib.SequenceMatcher(None, token, "vyra").ratio() >= 0.72:
                return True
        return False

    @classmethod
    def remove_wake(cls, text):
        text = re.sub(r"(?i)v\s*y\s*r\s*a", "", str(text))
        text = re.sub(r"(?i)vyra|vaira|vira", "", text)
        text = text.replace("वायरा", "")
        return re.sub(r"\s+", " ", text).strip(" ,.!?")

    def extract(self, bundle):
        arr = bundle.getStringArrayList(self.SpeechRecognizer.RESULTS_RECOGNITION)
        if not arr or arr.size() == 0:
            return []
        return [str(arr.get(i)) for i in range(min(arr.size(), 5))]

    # Listener callbacks can arrive off the main thread. We only read the
    # Bundle here and post any recognizer/UI work back to the proper loops.
    def voice_partial(self, results):
        if self.speaking:
            return
        try:
            items = self.extract(results)
            if items:
                text = items[0]
                self.ui("Hearing: " + text)
                if self.has_wake(text):
                    self.post_main(lambda t=text: self.handle_wake(t), 0)
        except Exception as e:
            self.ui("Partial result error: " + str(e))

    def voice_results(self, results):
        if self.speaking:
            return
        try:
            items = self.extract(results)
            if not items:
                self.post_main(self.start_recognition, 400)
                return

            # When VYRa is awake, treat the next recognized phrase as the
            # user's command. Do NOT require the wake word again.
            if self.awake:
                self.ui("Heard: " + items[0])
                self.post_main(lambda t=items[0]: self.handle_command(t), 0)
                return

            for text in items:
                if self.has_wake(text):
                    self.post_main(lambda t=text: self.handle_wake(t), 0)
                    return

            self.ui("Heard: " + items[0])
            self.post_main(self.start_recognition, 400)
        except Exception as e:
            self.ui("Result error: " + str(e))
            self.post_main(self.start_recognition, 1000)

    def voice_error(self, error):
        if self.speaking or self.destroyed:
            return
        # ERROR_NO_MATCH (7) and ERROR_SPEECH_TIMEOUT (6) are normal when the
        # user is silent for a moment. Do not leave the UI looking broken;
        # simply reopen the recognizer and keep waiting for the wake word or
        # the next conversation command.
        if error in (6, 7):
            self.post_main(self.start_recognition, 350)
            return
        names = {1:"network",2:"network timeout",3:"audio",4:"server",5:"client",
                 8:"busy",9:"permission",10:"language unavailable",11:"language unsupported"}
        self.ui("Recognizer: " + names.get(error, "error") + " (" + str(error) + ")")
        self.post_main(self.start_recognition, 1200)

    def handle_wake(self, original):
        now = time.time()
        if now - self.last_wake < 1.2:
            return
        self.last_wake = now
        self.awake = True
        remainder = self.remove_wake(original)
        self.cancel_recognition()
        self.ui("✅ VYRa AWAKE\n\n" + original)
        self.speak("Yes Boss. How can I help you?")
        if remainder:
            self.post_main(lambda r=remainder: self.handle_command(r), 1500)

    def _open_url(self, url):
        try:
            intent = self.Intent(self.Intent.ACTION_VIEW)
            intent.setData(self.J.autoclass("android.net.Uri").parse(url))
            self.app.activity.startActivity(intent)
            return True
        except Exception as e:
            self.ui("Open action error: " + str(e))
            return False

    def _open_settings(self):
        try:
            intent = self.Intent(self.J.autoclass("android.provider.Settings").ACTION_SETTINGS)
            self.app.activity.startActivity(intent)
            return True
        except Exception as e:
            self.ui("Settings action error: " + str(e))
            return False

    def handle_special_action(self, command):
        """Handle simple phone/browser actions without extra Android permissions."""
        c = re.sub(r"\s+", " ", str(command).strip().lower())
        if c in {"open google", "google kholo", "google open karo", "google खोलो"}:
            self._open_url("https://www.google.com")
            return "Opening Google, Boss."
        if c in {"open youtube", "youtube kholo", "youtube open karo", "youtube खोलो"}:
            self._open_url("https://www.youtube.com")
            return "Opening YouTube, Boss."
        if c in {"open settings", "settings kholo", "settings open karo", "सेटिंग्स खोलो"}:
            self._open_settings()
            return "Opening Settings, Boss."
        m = re.match(r"(?:search|google search|search for|सर्च)\s+(.+)$", c)
        if m:
            q = m.group(1).strip()
            from urllib.parse import quote_plus
            self._open_url("https://www.google.com/search?q=" + quote_plus(q))
            return "Searching Google for " + q
        return None

    def _open_url(self, url):
        try:
            intent = self.Intent(self.Intent.ACTION_VIEW)
            intent.setData(self.J.autoclass("android.net.Uri").parse(url))
            self.app.activity.startActivity(intent)
            return True
        except Exception as e:
            self.ui("Open action error: " + str(e))
            return False

    def _open_settings(self):
        try:
            intent = self.Intent(self.J.autoclass("android.provider.Settings").ACTION_SETTINGS)
            self.app.activity.startActivity(intent)
            return True
        except Exception as e:
            self.ui("Settings action error: " + str(e))
            return False

    def handle_special_action(self, command):
        """Handle simple phone/browser actions without extra Android permissions."""
        c = re.sub(r"\s+", " ", str(command).strip().lower())
        if c in {"open google", "google kholo", "google open karo", "google खोलो"}:
            self._open_url("https://www.google.com")
            return "Opening Google, Boss."
        if c in {"open youtube", "youtube kholo", "youtube open karo", "youtube खोलो"}:
            self._open_url("https://www.youtube.com")
            return "Opening YouTube, Boss."
        if c in {"open settings", "settings kholo", "settings open karo", "सेटिंग्स खोलो"}:
            self._open_settings()
            return "Opening Settings, Boss."
        m = re.match(r"(?:search|google search|search for|सर्च)\s+(.+)$", c)
        if m:
            q = m.group(1).strip()
            from urllib.parse import quote_plus
            self._open_url("https://www.google.com/search?q=" + quote_plus(q))
            return "Searching Google for " + q
        return None

    def is_shutdown_command(self, command):
        text = re.sub(r"\s+", " ", command.strip().lower())
        return text in {
            "exit", "quit", "close", "shutdown", "shut down",
            "ok thanks", "okay thanks", "okay thank you",
            "stop vyra", "exit vyra", "quit vyra", "बंद करो",
            "बंद हो जाओ", "बंद कर दो", "वायरो बंद करो", "वायरा बंद करो"
        }

    def parse_reminder_command(self, command):
        """Parse simple one-time voice reminders in English/Hinglish."""
        raw = re.sub(r"\s+", " ", str(command).strip())
        low = raw.lower()
        if not any(x in low for x in ("remind me", "reminder", "yaad dilana", "yaad dila dena", "याद दिलाना", "याद दिला देना", "schedule task", "schedule reminder")):
            return None
        task_match = re.search(r"(?:remind me to|reminder for|schedule task|schedule reminder|yaad dilana ki|yaad dila dena ki|याद दिलाना कि|याद दिला देना कि)\s+(.+?)\s+(?:at|on|in|after|tomorrow|kal|आज|कल)\b", raw, re.I)
        task = task_match.group(1).strip(" .,") if task_match else ""
        now = datetime.now()
        when = None
        rel = re.search(r"\b(?:in|after)\s+(\d+)\s*(minute|min|minutes|mins|hour|hours|hr|hrs)\b", low)
        if rel:
            amount = int(rel.group(1)); unit = rel.group(2)
            when = now + (timedelta(hours=amount) if unit.startswith(("hour", "hr")) else timedelta(minutes=amount))
            if not task:
                prefix = re.search(r"(?:remind me to|reminder for)\s+(.+?)\s+(?:in|after)\s+\d+", raw, re.I)
                task = prefix.group(1).strip(" .,") if prefix else "Your scheduled task"
        else:
            tm = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", low)
            if tm and any(x in low for x in (" at ", "tomorrow", "kal", "आज", "कल", " बजे")):
                hour = int(tm.group(1)); minute = int(tm.group(2) or 0); mer = tm.group(3)
                if mer:
                    if not 1 <= hour <= 12 or minute > 59: return ("", None)
                    hour = hour % 12 + (12 if mer == "pm" else 0)
                else:
                    if any(x in low for x in ("raat", "shaam", "evening", "night", "रात", "शाम")) and 1 <= hour <= 11:
                        hour += 12
                    elif any(x in low for x in ("subah", "morning", "सुबह")) and hour == 12:
                        hour = 0
                    if hour > 23 or minute > 59:
                        return ("", None)
                day = now.date()
                if any(x in low for x in ("tomorrow", "kal", "कल")):
                    day += timedelta(days=1)
                when = datetime.combine(day, datetime.min.time()).replace(hour=hour, minute=minute)
                if when <= now and day == now.date():
                    when += timedelta(days=1)
                if not task:
                    m = re.search(r"(?:remind me to|reminder for)\s+(.+?)\s+(?:at|on)\s+", raw, re.I)
                    task = m.group(1).strip(" .,") if m else "Your scheduled task"
        if when is None:
            return ("", None)
        return (task or "Your scheduled task", when)

    def handle_command(self, command):
        if not self.awake:
            return
        now = time.time()
        if now - self.last_command_at < self.command_cooldown:
            return
        self.last_command_at = now

        command = re.sub(r"\s+", " ", str(command).strip())
        if not command:
            self.post_main(self.start_recognition, 300)
            return

        if self.is_shutdown_command(command):
            self.pending_followup = None
            self.pending_timetable_time = None
            self.awake = False
            self.ui("Command: " + command + "\n\nVYRa shutting down...")
            self.speak("Okay Boss. Shutting down.")
            self.post_main(self.shutdown, 1500)
            return

        # Follow-up mode: commands such as "add task" can ask one short
        # question and use the next spoken phrase as the missing value.
        low = command.lower().strip()
        parsed_reminder = self.parse_reminder_command(command)
        if parsed_reminder is not None:
            task, when = parsed_reminder
            if when is None or not task:
                response = "Please say: remind me to study Python at 7 PM, or remind me to take a break in 20 minutes."
            else:
                response = self.app.core.add_reminder(task, when)
            self.ui("Command: " + command + "\n\n" + str(response))
            self.speak(str(response) + " Any other help chahiye Sir aapko?")
            self.awake = True
            return
        if low in {"reminders", "show reminders", "upcoming reminders", "mere reminders batao", "reminder dikhao", "रिमाइंडर दिखाओ"}:
            response = self.app.core.show_reminders()
            self.ui("Command: " + command + "\n\n" + response)
            self.speak(response + " Any other help chahiye Sir aapko?")
            self.awake = True
            return
        if self.pending_followup == "task":
            self.pending_followup = None
            response = self.app.core.add_task(command)
        elif self.pending_followup == "rule":
            self.pending_followup = None
            response = self.app.core.add_rule(command)
        elif self.pending_followup == "timetable":
            self.pending_followup = None
            t = self.pending_timetable_time
            self.pending_timetable_time = None
            if t:
                key = self.app.core.normalize_time(t)
                self.app.core.data["timetable"][key] = command
                self.app.core.save_data()
                response = f"Timetable updated for {key}: {command}"
            else:
                response = "I could not save that timetable entry."
        else:
            # Natural one-step prompts.
            if low in {"add task", "add a task", "new task", "create task",
                       "task add", "टास्क जोड़ो", "टास्क ऐड करो", "काम जोड़ो"}:
                self.pending_followup = "task"
                self.ui("Command: " + command + "\n\nWaiting for task name...")
                self.speak("Sure Boss. What task should I add?")
                self.awake = True
                return
            if low in {"add rule", "add a rule", "new rule", "rule add",
                       "रूल जोड़ो", "रूल ऐड करो", "नियम जोड़ो"}:
                self.pending_followup = "rule"
                self.ui("Command: " + command + "\n\nWaiting for rule...")
                self.speak("Sure Boss. What rule should I add?")
                self.awake = True
                return
            tm = re.match(r"(?:add|set|create)\s+(?:timetable|schedule)\s+(\d{1,2}:\d{2})\s*$", low)
            if tm and self.app.core.valid_time(tm.group(1)):
                self.pending_followup = "timetable"
                self.pending_timetable_time = tm.group(1)
                self.ui("Command: " + command + "\n\nWaiting for timetable activity...")
                self.speak("What should I schedule at " + self.app.core.normalize_time(tm.group(1)) + "?")
                self.awake = True
                return

            special = self.handle_special_action(command)
            if special is not None:
                response = special
            else:
                try:
                    response = self.app.core.handle(command)
                except Exception as e:
                    self.ui("Command error: " + str(e))
                    self.speak("Sorry Boss, I could not process that command. Any other help chahiye Sir aapko?")
                    self.awake = True
                    return

        self.ui("Command: " + command + "\n\n" + str(response))
        spoken = re.sub(r"\s+", " ", str(response)).strip()
        follow_up = "Any other help chahiye Sir aapko?"
        self.speak((spoken + " " + follow_up).strip())
        self.awake = True

    def restart_voice(self):
        if self.destroyed:
            return
        self.awake = False
        self.ui("RESTARTING VYRa V1.8...")
        self.cancel_recognition()
        self.post_main(self.start_recognition, 500)

    def shutdown(self):
        self.destroyed = True
        def work():
            try:
                if self.recognizer is not None:
                    self.recognizer.cancel()
                    self.recognizer.destroy()
                    self.recognizer = None
            except Exception:
                pass
            try:
                if self.tts is not None:
                    self.tts.stop()
                    self.tts.shutdown()
                    self.tts = None
            except Exception:
                pass
        self.post_main(work, 0)


class VyraApp(App):
    def build(self):
        self.title = "VYRa V1.8"
        self.activity = __import__('jnius').autoclass("org.kivy.android.PythonActivity").mActivity
        self.app_files_dir = str(self.activity.getFilesDir().getAbsolutePath())
        self.data_file = os.path.join(self.app_files_dir, "jarvis_data.json")
        self.core = JarvisCore(self.data_file)
        self.voice = None
        self.service_started = False
        self.event_file = os.path.join(self.app_files_dir, "jarvis_voice_events.txt")
        self.event_pos = 0

        root = BoxLayout(orientation="vertical", padding=dp(12), spacing=dp(8))
        root.add_widget(Label(text="VYRa V1.8\nYour Personal AI Assistant", font_size=dp(24), size_hint_y=None, height=dp(90)))
        self.status = Label(text="STARTING VYRa V1.8...", size_hint_y=None, height=dp(35))
        root.add_widget(self.status)
        self.output = Label(text="Welcome Boss.\n\nVYRa V1.8 voice engine starting...", halign="left", valign="top", size_hint_y=None)
        self.output.bind(texture_size=lambda *_: setattr(self.output, "height", self.output.texture_size[1] + dp(20)))
        scroll = ScrollView(); scroll.add_widget(self.output); root.add_widget(scroll)

        self.command = TextInput(hint_text="Type a command...", multiline=False, size_hint_y=None, height=dp(50))
        self.command.bind(on_text_validate=lambda *_: self.run_command())
        root.add_widget(self.command)
        row = BoxLayout(size_hint_y=None, height=dp(52), spacing=dp(6))
        for text, cmd in [("Rules","rules"),("Timetable","timetable"),("Tasks","tasks"),("Summary","summary")]:
            b=Button(text=text); b.bind(on_press=lambda _, c=cmd: self.handle(c)); row.add_widget(b)
        root.add_widget(row)
        send=Button(text="RUN COMMAND", size_hint_y=None, height=dp(55)); send.bind(on_press=lambda *_: self.run_command()); root.add_widget(send)
        restart=Button(text="RESTART VOICE", size_hint_y=None, height=dp(48)); restart.bind(on_press=lambda *_: self.show_voice("Background voice service is already running.")); root.add_widget(restart)

        self.request_voice_permission()
        return root

    def request_voice_permission(self):
        def after(*_):
            try:
                self.start_background_service()
                self.show_voice("BACKGROUND VOICE ON • VYRa V1.8")
                Clock.schedule_interval(self.read_service_events, 0.5)
            except Exception as e:
                self.show_voice("Background voice error: " + str(e))
        try:
            from android.permissions import request_permissions
            request_permissions([
                "android.permission.RECORD_AUDIO",
                "android.permission.POST_NOTIFICATIONS",
            ], after)
        except Exception:
            after()

    def start_background_service(self):
        from jnius import autoclass
        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        package = str(activity.getPackageName())
        service_class = autoclass(package + ".ServiceVyraservice")
        service_class.start(activity, "")
        self.service_started = True


    def show_voice(self, text):
        self.status.text = "ONLINE • VYRa BACKGROUND VOICE ACTIVE"
        self.output.text = str(text)

    def read_service_events(self, *_):
        try:
            if not os.path.exists(self.event_file):
                return
            size=os.path.getsize(self.event_file)
            if size < self.event_pos:
                self.event_pos=0
            with open(self.event_file, "r", encoding="utf-8", errors="ignore") as f:
                f.seek(self.event_pos)
                lines=f.readlines()
                self.event_pos=f.tell()
            for line in lines[-10:]:
                line=line.strip()
                if not line:
                    continue
                if "|" in line:
                    kind,msg=line.split("|",1)
                else:
                    kind,msg="EVENT",line
                if kind in {"STATUS","HEARING","HEARD","WAKE","COMMAND","ERROR","TTS"}:
                    self.status.text="ONLINE • VYRa BACKGROUND VOICE ACTIVE"
                    self.output.text=msg
        except Exception:
            pass

    def run_command(self):
        text=self.command.text.strip(); self.command.text=""
        if text: self.handle(text)

    def handle(self, command):
        self.output.text=self.core.handle(command)

    def on_stop(self):
        # Do NOT stop/shutdown VoiceEngine here. The Android foreground
        # service owns the microphone and is intentionally independent of UI.
        return super().on_stop()


if __name__ == "__main__":
    VyraApp().run()
