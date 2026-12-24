"""Settings file and API key storage."""
import json
import os
import re
import sys
from pathlib import Path

WINDOWS = sys.platform == "win32"
if WINDOWS:
    CONFIG_DIR = Path(os.environ.get("APPDATA", Path.home())) / "Wisp"
    STATE_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Wisp"
else:
    CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "claude-pet"
    STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "claude-pet"
CONFIG_FILE = CONFIG_DIR / "config.json"
POSITION_FILE = STATE_DIR / "position.json"

DEFAULT_MODELS = {
    "claude": "sonnet",
    "chatgpt": "",  # blank: whatever Codex uses by default
    "openai": "gpt-6-luna",
    "deepseek": "deepseek-flash",
    "local": "",  # blank: the first one the server offers
    "service": "",
}
DEFAULTS = {
    "provider": "claude",
    "models": DEFAULT_MODELS,
    "commands": {},  # where to find "claude" or "codex", if not found automatically
    "local_address": "",  # blank: look for Ollama, LM Studio and similar
    "service_address": "",  # for "Other service"
    "check_updates": True,
    "auto_update": False,  # install updates by itself while you're away
    "theme": "ember",  # a palette, "pet" to match the pet, or "custom"
    "colors": {},  # the custom palette
    "pet": "wisp",
    "pets": {},  # your own pets, and changes to the built-in ones
    "drag_lag": 0.03,  # seconds the pet trails the cursor; 0 sticks to it
    "tools": "WebSearch,WebFetch",  # Claude only
    "whisper_model": "base.en" if WINDOWS else "small.en",
}
BUILT_IN = {
    "wisp": {"name": "Wisp", "personality":
             "Cheerful, warm and curious, with a soft spot for small wonders."},
    "moss": {"name": "Moss", "personality":
             "A calm, patient old stone. Unhurried and kind, with dry humour and the "
             "occasional bit of garden wisdom."},
    "luma": {"name": "Luma", "personality":
             "A dreamy jellyfish. Gentle, imaginative and soothing, fond of the sea and "
             "the night sky."},
    "bramble": {"name": "Bramble", "personality":
                "A plucky hedgehog. Energetic, playful and a little cheeky, always ready "
                "to cheer you on."},
}
INSTRUCTIONS = (
    "You are {name}, a small creature living on the user's desktop, powered by {ai}.\n\n"
    "Your personality: {personality}\n\n"
    "Be genuinely useful. Your replies appear in a small speech panel, so keep them short "
    "unless asked for detail, and write plain text without markdown. Messages may be voice "
    "transcripts, so allow for misheard words."
)
# Version 1.0 kept everything in one personality text, which started like this.
OLD_PERSONALITY = "You are {name}, a small cheerful creature living on the user's desktop, "


class Config(dict):
    def __init__(self):
        super().__init__(json.loads(json.dumps(DEFAULTS)))
        self.problem = None
        try:
            saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
            if not isinstance(saved, dict):
                raise ValueError("it should start with { and end with }")
        except FileNotFoundError:
            return
        except (OSError, ValueError) as err:
            self.problem = f"I couldn't read config.json, so I'm using the defaults. {err}"
            return
        for field in ("models", "commands", "pets", "colors"):
            value = saved.pop(field, None)
            if isinstance(value, dict):
                self[field].update(value)
        # Files from before other AIs were supported.
        if "model" in saved:
            self["models"]["claude"] = saved.pop("model")
        old = {field: saved.pop(field, "") for field in ("name", "image", "personality")}
        self.update(saved)
        self.upgrade_pet(old)
        if self["pet"] not in self.pet_ids():
            self["pet"] = "wisp"

    def upgrade_pet(self, old):
        """Turn version 1.0's single pet into an entry in the pet list."""
        if old["personality"].startswith(OLD_PERSONALITY):
            old["personality"] = ""
        if old["name"] == "Wisp" and not old["image"]:
            old["name"] = ""
        if not any(old.values()):
            return
        if old["image"]:
            self["pet"] = self.add_pet(old["name"] or "My pet", old["image"])
        self.change_pet(**{k: v for k, v in old.items() if v})

    def save(self):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if self.problem and CONFIG_FILE.exists():
            # Never overwrite a file the user hand-edited but we couldn't read.
            os.replace(CONFIG_FILE, CONFIG_FILE.with_suffix(".broken.json"))
            self.problem = None
        temp = CONFIG_FILE.with_suffix(".tmp")
        temp.write_text(json.dumps(self, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temp, CONFIG_FILE)

    # --- pets ----------------------------------------------------------
    def pet_ids(self):
        return [*BUILT_IN, *(i for i in self["pets"] if i not in BUILT_IN)]

    def pet(self, pet_id=None):
        """Everything about a pet: name, personality and image ("" if built in)."""
        pet_id = pet_id or self["pet"]
        blank = {"name": "Pet", "personality": BUILT_IN["wisp"]["personality"], "image": ""}
        return {**blank, **BUILT_IN.get(pet_id, {}), **self["pets"].get(pet_id, {})}

    @property
    def name(self):
        return self.pet()["name"]

    def add_pet(self, name, image):
        base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24] or "pet"
        pet_id, number = base, 2
        while pet_id in self.pet_ids():
            pet_id, number = f"{base}-{number}", number + 1
        self["pets"][pet_id] = {"name": name, "image": image}
        return pet_id

    def change_pet(self, **changes):
        self["pets"].setdefault(self["pet"], {}).update(changes)

    def reset_personality(self):
        self["pets"].get(self["pet"], {}).pop("personality", None)

    def remove_pet(self, pet_id):
        """Forget one of the user's own pets, and the copy of its picture we made."""
        if pet_id in BUILT_IN:
            return
        image = self["pets"].pop(pet_id)["image"]
        if Path(image).parent == CONFIG_DIR / "pets":
            Path(image).unlink(missing_ok=True)
        if self["pet"] == pet_id:
            self["pet"] = "wisp"

    def instructions(self, ai):
        pet = self.pet()
        return (INSTRUCTIONS.replace("{personality}", pet["personality"])
                .replace("{name}", pet["name"]).replace("{ai}", ai))


def load_position():
    try:
        saved = json.loads(POSITION_FILE.read_text())
        return int(saved["x"]), int(saved["y"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_position(x, y):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    POSITION_FILE.write_text(json.dumps({"x": x, "y": y}))


class Keys:
    """API keys, kept in the system keyring and never in a plain file."""

    SERVICE = "wisp-desktop-pet"

    def _secret(self):
        import gi
        gi.require_version("Secret", "1")
        from gi.repository import Secret
        schema = Secret.Schema.new(self.SERVICE, Secret.SchemaFlags.NONE,
                                   {"provider": Secret.SchemaAttributeType.STRING})
        return Secret, schema

    def get(self, provider):
        if sys.platform == "linux":
            secret, schema = self._secret()
            return secret.password_lookup_sync(schema, {"provider": provider}, None)
        import keyring
        return keyring.get_password(self.SERVICE, provider)

    def set(self, provider, key):
        if sys.platform == "linux":
            secret, schema = self._secret()
            secret.password_store_sync(schema, {"provider": provider},
                                       secret.COLLECTION_DEFAULT,
                                       f"Desktop pet: {provider} API key", key, None)
        else:
            import keyring
            keyring.set_password(self.SERVICE, provider, key)

    def clear(self, provider):
        if sys.platform == "linux":
            secret, schema = self._secret()
            secret.password_clear_sync(schema, {"provider": provider}, None)
        elif self.get(provider):
            import keyring
            keyring.delete_password(self.SERVICE, provider)
