"""What the pet does, independent of how its windows are drawn.

The view supplies: post(fn), add_bubble(text, kind), set_bubble(handle, text, kind),
clear_bubbles(), refresh(), hop(), show_chat(), chat_visible(), set_draft(text),
show_pet(), show_theme(), load_pixels(path), show_update(), announce(text) and shutdown_pet().
"""
import math
import re
import threading
import time
from pathlib import Path

from . import imaging, theme, updates
from .config import CONFIG_DIR, Config, Keys
from .providers import PROVIDERS, ProviderError
from .voice import make_voice

SLEEP_AFTER = 180
MAX_RECORDING = 90
CHECK_EVERY = 6 * 60 * 60


class Controller:
    def __init__(self, view, config=None, keys=None, voice=None):
        self.view = view
        self.picture_colors = None, None  # which picture, and its palette
        self.config = Config() if config is None else config
        self.keys = Keys() if keys is None else keys
        self.voice = make_voice(self.config) if voice is None else voice
        self.transcribing = False
        self.busy = False
        self.reply = None  # [bubble handle, has text arrived]
        self.record_timer = None
        self.last_active = time.monotonic()
        self.update = None  # a newer release, once one is found
        self.updating = False
        self.update_note = f"Version {updates.__version__}"
        self.after_close = None
        self.connect()

    # --- conversation --------------------------------------------------
    def connect(self):
        """Start a fresh conversation with the chosen AI."""
        kind = PROVIDERS.get(self.config["provider"], PROVIDERS["claude"])
        self.provider = kind(self.config, self.keys)

    def greet(self):
        self.view.add_bubble(f"Hi, I'm {self.config.name}! Type to me, or press Talk.", "pet")

    def new_chat(self):
        self.stop()
        self.connect()
        self.view.clear_bubbles()
        self.greet()
        self.view.refresh()

    def stop(self):
        if not self.busy:
            return
        old, self.busy = self.provider, False
        # Carry the conversation on from the last finished reply.
        self.connect()
        for field in ("session", "history", "told", "address"):
            if hasattr(old, field):
                setattr(self.provider, field, getattr(old, field))
        old.cancel()
        if self.reply and not self.reply[1]:
            self.view.set_bubble(self.reply[0], "(stopped)", "pet")
        self.reply = None
        self.view.refresh()

    def send(self, text):
        text = text.strip()
        if not text or self.busy:
            return
        self.touch()
        self.view.add_bubble(text, "user")
        self.busy = True
        provider = self.provider
        reply = self.reply = [self.view.add_bubble("…", "pet"), False]

        def on_text(partial):
            def show():
                if self.reply is reply and partial.strip():
                    reply[1] = True
                    self.view.set_bubble(reply[0], partial.strip(), "pet")
            self.view.post(show)

        def on_done(final, error):
            if self.reply is not reply:
                return  # stopped
            if error and reply[1]:
                self.view.add_bubble(error, "error")
            elif error:
                self.view.set_bubble(reply[0], error, "error")
            else:
                self.view.set_bubble(reply[0], final or "(no reply)", "pet")
            self.busy, self.reply = False, None
            self.touch()
            self.view.hop()
            self.view.refresh()

        def work():
            final = error = None
            try:
                final = provider.ask(text, on_text)
            except ProviderError as err:
                error = str(err)
            except Exception as err:  # keep the pet alive whatever happens
                error = f"Something went wrong: {err}"
            self.view.post(lambda: on_done(final, error))

        threading.Thread(target=work, daemon=True).start()
        self.view.refresh()

    # --- voice ---------------------------------------------------------
    def toggle_talk(self):
        if self.voice.recording:
            self.finish_talk()
            return
        if self.transcribing or self.busy:
            return
        self.view.show_chat()
        try:
            self.voice.start()
        except Exception as err:  # missing mic, driver or voice install
            self.view.add_bubble(f"I can't record: {err}", "error")
            return
        self.record_timer = threading.Timer(
            MAX_RECORDING, lambda: self.view.post(self.finish_talk))
        self.record_timer.daemon = True
        self.record_timer.start()
        self.view.refresh()

    def finish_talk(self):
        if not self.voice.recording:
            return
        self.record_timer.cancel()
        self.transcribing = True
        finish = self.voice.stop()

        def done(text, error):
            self.transcribing = False
            if error:
                self.view.add_bubble(error, "error")
            elif not text:
                self.view.add_bubble("I didn't catch that. Try again?", "pet")
            elif self.busy:
                self.view.set_draft(text)
            else:
                self.send(text)
            self.view.refresh()

        def work():
            text, error = "", None
            try:
                text = finish()
            except Exception as err:
                error = f"Transcription failed: {err}"
            self.view.post(lambda: done(text, error))

        threading.Thread(target=work, daemon=True).start()
        self.view.refresh()

    def discard_recording(self):
        if self.voice.recording:
            self.record_timer.cancel()
            self.voice.discard()

    # --- state ---------------------------------------------------------
    def touch(self):
        self.last_active = time.monotonic()

    def state(self):
        """(mood, status line)"""
        if self.voice.recording:
            return "listening", "Listening… press Done when finished"
        if self.transcribing:
            return "thinking", ("Working out what you said…" if self.voice.ready else
                                "Loading speech model (first time downloads it)…")
        if self.busy:
            talking = self.reply is not None and self.reply[1]
            return ("talking", "Talking…") if talking else ("thinking", "Thinking…")
        if not self.view.chat_visible() and time.monotonic() - self.last_active > SLEEP_AFTER:
            return "sleeping", ""
        return "idle", f"{self.provider.short} · {self.provider.model.split('/')[-1] or 'default'}"

    def close(self):
        self.provider.cancel()
        self.voice.close()

    # --- settings ------------------------------------------------------
    def choose_provider(self, provider):
        if provider != self.config["provider"]:
            self.config["provider"] = provider
            self.config.save()
            self.new_chat()

    def model_choices(self, models):
        """(model, label) for the picker. None means typing in another name."""
        current = self.provider.model
        choices = {"key": [], "service": [("", "Pick a model…")]}.get(
            self.provider.kind, [("", "Default")])[:]
        if current and current not in models:
            choices.append((current, current))
        choices += [(model, model) for model in models]
        return [*choices, (None, "Type a name…")]

    def choose_model(self, model):
        self.config["models"][self.config["provider"]] = model.strip()
        self.config.save()

    def rename(self, name):
        if name.strip():
            self.config.change_pet(name=name.strip())
            self.config.save()

    def set_personality(self, text):
        """Blank goes back to the pet's own personality."""
        if text.strip():
            self.config.change_pet(personality=text.strip())
        else:
            self.config.reset_personality()
        self.config.save()

    def choose_command(self, path):
        self.config["commands"][self.provider.command] = path
        self.config.save()

    def background(self, work, on_done):
        """Run work() on a thread, then on_done(result, error) on the UI thread."""
        def run():
            result = error = None
            try:
                result = work()
            except Exception as err:
                error = str(err)
            self.view.post(lambda: on_done(result, error))
        threading.Thread(target=run, daemon=True).start()

    def check_account(self, on_done):
        """on_done((ready, message, models), error)"""
        provider = self.provider
        if provider.kind in ("local", "service"):
            self.connect_server(self.config[provider.setting], "", on_done)
            return

        def work():
            if provider.kind == "command":
                return (*provider.account(), provider.list_models())
            if not self.keys.get(provider.id):
                return False, "No key saved yet.", []
            return True, "Key saved.", provider.list_models()
        self.background(work, on_done)

    def connect_server(self, address, key, on_done):
        """Use a server. For local ones, a blank address means looking for one."""
        provider = self.provider
        setting = provider.setting

        def done(result, error):
            if error:
                on_done(None, error)
                return
            if provider.address != self.config[setting]:
                if self.config[setting]:
                    self.config["models"][provider.id] = ""  # the new server has its own
                self.config[setting] = provider.address
                self.config.save()
            message, models = result
            self.view.refresh()
            on_done((bool(models), message, models), None)
        self.background(lambda: provider.connect(address, key), done)

    def service_choices(self):
        """(address, name) for the picker. None means typing in an address."""
        known = [(address, name) for name, (address, _) in self.provider.services.items()]
        return [("", "Pick a service…"), *known, (None, "Another address…")]

    def service_chosen(self):
        """Which of service_choices() is in use."""
        address = self.config["service_address"]
        addresses = [known for known, _ in self.service_choices()]
        return addresses.index(address) if address in addresses else len(addresses) - 1

    def save_key(self, key, on_done):
        """Check the key with the AI before keeping it."""
        provider = self.provider

        def work():
            models = provider.list_models(key)
            self.keys.set(provider.id, key)
            return True, "Key works, saved.", models
        self.background(work, on_done)

    def sign_in(self, on_done):
        provider = self.provider

        def work():
            provider.sign_in()
            return (*provider.account(), provider.list_models())
        self.background(work, on_done)

    # --- colors --------------------------------------------------------
    def palette(self):
        chosen = self.config["theme"]
        if chosen == "pet":
            image = self.config.pet()["image"]
            if image:
                return self.picture_palette(image)
            chosen = self.config["pet"]
        colors = dict(theme.PALETTES.get(chosen, theme.PALETTES["ember"])[1])
        if chosen == "custom":
            colors.update((part, color) for part, color in self.config["colors"].items()
                          if part in colors and theme.valid(color))
        return colors

    def picture_palette(self, image):
        path = Path(image).expanduser()
        try:
            key = (path, path.stat().st_mtime_ns)
            if self.picture_colors[0] != key:
                self.picture_colors = key, theme.from_picture(self.view.load_pixels(str(path))[2])
            return dict(self.picture_colors[1])
        except (OSError, ValueError):  # the picture is missing or broken
            return dict(theme.PALETTES["ember"][1])

    @staticmethod
    def theme_choices():
        return [*((key, name) for key, (name, _) in theme.PALETTES.items()),
                ("pet", "Match my pet"), ("custom", "My own colors")]

    def choose_theme(self, chosen):
        if chosen == "custom" and not self.config["colors"]:
            self.config["colors"] = self.palette()  # start from what's showing
        self.config["theme"] = chosen
        self.config.save()
        self.view.show_theme()

    def set_color(self, part, color):
        """Changing any color makes the current palette the user's own."""
        if self.palette()[part] == color:
            return
        self.config["colors"] = {**self.palette(), part: color}
        self.config["theme"] = "custom"
        self.config.save()
        self.view.show_theme()

    # --- updates -------------------------------------------------------
    def watch_for_updates(self):
        """Look for a new version now and then, for as long as the pet runs."""
        def run():
            time.sleep(15)
            next_check = 0
            while True:
                if self.config["check_updates"] and time.monotonic() >= next_check:
                    next_check = time.monotonic() + CHECK_EVERY
                    self.view.post(lambda: self.check_updates(quiet=True))
                time.sleep(60)
                self.view.post(self.update_if_away)
        threading.Thread(target=run, daemon=True).start()

    def check_updates(self, quiet=False):
        if self.updating:
            return
        known = self.update and self.update["version"]
        if not quiet:
            self.update_note = "Checking…"
            self.view.show_update()

        def done(release, error):
            if self.updating:
                return
            if error and quiet:
                return  # probably offline; it will try again
            self.update = release or (self.update if error else None)
            if release:
                self.update_note = f"Version {release['version']} is ready."
                if quiet and release["version"] != known and not self.config["auto_update"]:
                    self.view.announce(f"Version {release['version']} is ready! "
                                       "Open Settings and press Update.")
            else:
                self.update_note = error or f"Version {updates.__version__} is the latest."
            self.view.show_update()
        self.background(updates.check, done)

    def install_update(self):
        if not self.update or self.updating:
            return
        self.updating = True
        release, shown = self.update, [-1]
        self.update_note = "Downloading…"
        self.view.show_update()

        def progress(percent):
            if percent != shown[0]:
                shown[0] = percent
                self.view.post(lambda: report(percent))

        def report(percent):
            if self.updating:
                self.update_note = f"Downloading… {percent}%"
                self.view.show_update()

        def done(after_close, error):
            if error:
                self.updating, self.update = False, None  # until the next check
                self.update_note = error
                self.view.show_update()
                return
            self.after_close = after_close
            self.view.shutdown_pet()
        self.background(lambda: updates.install(release, progress), done)

    def update_if_away(self):
        away = (time.monotonic() - self.last_active > SLEEP_AFTER
                and not self.view.chat_visible())
        working = self.busy or self.transcribing or self.voice.recording
        if self.config["auto_update"] and self.update and away and not working:
            self.install_update()

    def set_auto_update(self, enabled):
        self.config["auto_update"] = enabled
        self.config.save()

    # --- pets ----------------------------------------------------------
    def choose_pet(self, pet_id):
        if pet_id != self.config["pet"]:
            self.config["pet"] = pet_id
            self.switched()

    def switched(self):
        """A different pet is a different character, so it starts a new chat."""
        self.config.save()
        self.view.show_pet()
        self.new_chat()
        self.view.hop()

    def add_picture(self, path, remove_background):
        """Save any picture as a new pet. Raises OSError or ValueError."""
        width, height, pixels = self.view.load_pixels(path)
        width, height, pixels = imaging.prepare(width, height, pixels, remove_background)
        words = " ".join(re.split(r"[\s_-]+", Path(path).stem)).strip()[:24]
        pet_id = self.config.add_pet(words[:1].upper() + words[1:] or "My pet", "")
        target = CONFIG_DIR / "pets" / f"{pet_id}.png"
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(imaging.png(width, height, pixels))
        except OSError:
            del self.config["pets"][pet_id]
            raise
        self.config["pets"][pet_id]["image"] = str(target)
        self.config["pet"] = pet_id
        self.switched()

    def remove_pet(self):
        self.config.remove_pet(self.config["pet"])
        self.switched()


class Follower:
    """Eases a window towards the cursor while it is dragged."""

    def __init__(self, lag):
        self.lag = lag
        self.target = None
        self.dragging = self.moved = False

    def begin(self, cursor, window):
        self.cursor, self.window = cursor, window
        self.at = [float(window[0]), float(window[1])]
        self.target = window
        self.dragging, self.moved = True, False
        self.time = time.monotonic()

    def step(self, cursor, clamp):
        """New (x, y) for this frame, and whether to keep going."""
        now = time.monotonic()
        elapsed, self.time = now - self.time, now
        if self.dragging and cursor:
            dx, dy = cursor[0] - self.cursor[0], cursor[1] - self.cursor[1]
            if self.moved or math.hypot(dx, dy) > 6:
                self.moved = True
                self.target = clamp(self.window[0] + dx, self.window[1] + dy)
        ease = 1 - math.exp(-elapsed / self.lag) if self.lag > 0 else 1
        for i in (0, 1):
            self.at[i] += (self.target[i] - self.at[i]) * ease
        spot = round(self.at[0]), round(self.at[1])
        return spot, self.dragging or spot != tuple(self.target)
