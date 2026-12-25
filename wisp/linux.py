"""The pet's windows on Wayland, using GTK 4 and layer-shell."""
import ctypes
import os
import socket
import sys

# Must be loaded before GTK pulls in libwayland.
ctypes.CDLL("libgtk4-layer-shell.so.0")
import gi  # noqa: E402

for _lib, _version in (("Gtk", "4.0"), ("Gdk", "4.0"), ("Gsk", "4.0"), ("Graphene", "1.0"),
                       ("GdkPixbuf", "2.0"), ("Gtk4LayerShell", "1.0")):
    gi.require_version(_lib, _version)
from gi.repository import (Gdk, GdkPixbuf, Gio, GLib, Graphene, Gsk, Gtk,  # noqa: E402
                           Pango)
from gi.repository import Gtk4LayerShell as Layer  # noqa: E402

from . import theme  # noqa: E402
from .config import BUILT_IN, load_position, save_position  # noqa: E402
from .controller import Controller, Follower  # noqa: E402
from .creature import PET_H, PET_W, Creature  # noqa: E402
from .imaging import MAX_SIZE  # noqa: E402
from .providers import PROVIDERS  # noqa: E402

ADDRESS_HINTS = {"local": "Address (blank to search)", "service": "api.example.com/v1"}
LINKS = {"key": "Get a key", "command": "How to install", "local": "Get Ollama",
         "service": "Get a key"}

CHAT_W, CHAT_H = 360, 440
ACTIONS = ("--toggle", "--talk", "--ask", "--summon", "--quit")

CSS = """
window.wisp { background: transparent; }
.panel { background: $background; border: 1px solid $border; border-radius: 4px; }
.panel label { color: $text; }
.panel .title { color: $title; font-weight: 700; }
.panel .status { color: $muted; font-size: 11px; }
.panel .bubble { padding: 8px 12px; border-radius: 2px; }
.panel .user { background: $accent; color: $on_accent; }
.panel .user selection { background: $on_accent; color: $title; }
.panel .pet { background: $surface; }
.panel .error { background: #4a1a1a; color: #ffecec; }
.panel entry { background: $input; color: $text; border-radius: 2px;
  border: 1px solid $border; outline: none; box-shadow: none;
  caret-color: $title; }
.panel textview, .panel textview text { background: $input; color: $text;
  caret-color: $title; }
.panel .editor { border: 1px solid $border; border-radius: 2px; }
.panel .editor:focus-within { border-color: $accent; }
.panel entry:focus-within { border-color: $accent; }
.panel button { background: $surface; background-image: none; color: $text;
  border: none; box-shadow: none; border-radius: 2px; padding: 4px 10px; }
.panel button:hover { background: $hover; }
.panel button:focus-visible { outline: 2px solid $accent; }
.panel button.send { background: $accent; }
.panel button.send label { color: $on_accent; }
.panel button.send:hover { background: $accent_hover; }
.panel button.recording { background: #b3261e; }
.panel button.recording label { color: #ffffff; }
.panel check { background: $input; border: 1px solid $outline; border-radius: 2px; }
.panel check:checked { background: $accent; color: $on_accent; }
.panel popover contents { background: $input; border: 1px solid $border;
  border-radius: 2px; }
.panel popover row:selected, .panel popover row:hover { background: $hover; }
"""


def cursor_position():
    """Global cursor position from Hyprland, or None on other compositors."""
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if not sig:
        return None
    path = f"{GLib.get_user_runtime_dir()}/hypr/{sig}/.socket.sock"
    try:
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(0.05)
            sock.connect(path)
            sock.sendall(b"cursorpos")
            x, y = sock.recv(64).decode().split(",")
            return int(x), int(y)
    except (OSError, ValueError):
        return None


def rgba(value, alpha=1.0):
    color = Gdk.RGBA()
    color.parse(value)
    color.alpha = alpha
    return color


class Canvas:
    def __init__(self, snap, texture):
        self.snap, self.texture = snap, texture
        self.save, self.restore, self.scale = snap.save, snap.restore, snap.scale

    def translate(self, x, y):
        self.snap.translate(Graphene.Point().init(x, y))

    def dot(self, x, y, r, color, alpha=1.0):
        path = Gsk.PathBuilder.new()
        path.add_circle(Graphene.Point().init(x, y), r)
        self.snap.append_fill(path.to_path(), Gsk.FillRule.WINDING, rgba(color, alpha))

    def shape(self, start, curves, color):
        path = Gsk.PathBuilder.new()
        path.move_to(*start)
        for curve in curves:
            path.cubic_to(*curve)
        path.close()
        self.snap.append_fill(path.to_path(), Gsk.FillRule.WINDING, rgba(color))

    def line(self, width, color, start, curve):
        path = Gsk.PathBuilder.new()
        path.move_to(*start)
        path.cubic_to(*curve)
        stroke = Gsk.Stroke.new(width)
        stroke.set_line_cap(Gsk.LineCap.ROUND)
        self.snap.append_stroke(path.to_path(), stroke, rgba(color))

    def image(self, x, y, width, height, smooth):
        mode = Gsk.ScalingFilter.TRILINEAR if smooth else Gsk.ScalingFilter.NEAREST
        self.snap.append_scaled_texture(
            self.texture, mode, Graphene.Rect().init(x, y, width, height))


class PetWidget(Gtk.Widget):
    def __init__(self):
        super().__init__()
        self.set_size_request(PET_W, PET_H)
        self.creature = Creature()
        self.texture = None

    def set_look(self, name, path):
        """Show a built-in pet, or a picture. Returns a problem to report, or None."""
        self.creature.look_name = name
        self.texture = self.creature.image_size = None
        if path:
            try:
                self.texture = Gdk.Texture.new_from_filename(os.path.expanduser(path))
            except GLib.Error as err:
                return f"I couldn't load the image {path}: {err.message}"
            self.creature.image_size = self.texture.get_width(), self.texture.get_height()
        return None

    def do_snapshot(self, snap):
        self.creature.draw(Canvas(snap, self.texture))


def layer_window(app, name, width, height):
    win = Gtk.Window(application=app, decorated=False, resizable=False)
    win.add_css_class("wisp")
    win.set_default_size(width, height)
    Layer.init_for_window(win)
    Layer.set_namespace(win, name)
    Layer.set_layer(win, Layer.Layer.TOP)
    Layer.set_exclusive_zone(win, -1)  # use whole-monitor coordinates
    Layer.set_anchor(win, Layer.Edge.TOP, True)
    Layer.set_anchor(win, Layer.Edge.LEFT, True)
    return win


def button(label, tip, callback):
    widget = Gtk.Button(label=label, tooltip_text=tip)
    widget.connect("clicked", lambda *_: callback())
    return widget


def column(spacing=8, **kwargs):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing, **kwargs)


class Settings(Gtk.Box):
    """The page behind the gear button."""

    def __init__(self, app):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.app, self.control = app, app.control
        self.loading = False
        self.ids = list(PROVIDERS)
        self.pet_names = None

        self.heading("Talk to")
        self.provider = Gtk.DropDown.new_from_strings([p.label for p in PROVIDERS.values()])
        self.provider.connect("notify::selected", self.on_provider)
        self.append(self.provider)

        self.service = Gtk.DropDown()
        self.service.connect("notify::selected", self.on_service)
        self.append(self.service)

        self.key_row = Gtk.Box(spacing=6)
        self.key = Gtk.PasswordEntry(hexpand=True, show_peek_icon=True,
                                     placeholder_text="Paste your API key")
        self.key.connect("activate", lambda *_: self.save_key())
        self.key_row.append(self.key)
        self.key_row.append(button("Save", "Check and save this key", self.save_key))
        self.append(self.key_row)

        self.address_row = Gtk.Box(spacing=6)
        self.address = Gtk.Entry(hexpand=True, placeholder_text="Address (blank to search)")
        self.address.connect("activate", lambda *_: self.connect_server())
        self.address_row.append(self.address)
        self.address_row.append(button("Connect", "Connect to this address",
                                       self.connect_server))
        self.append(self.address_row)

        account = Gtk.Box(spacing=6)
        self.account = Gtk.Label(xalign=0, hexpand=True, wrap=True, max_width_chars=24)
        self.account.add_css_class("status")
        account.append(self.account)
        self.sign_in = button("Sign in", "Opens your browser", self.on_sign_in)
        account.append(self.sign_in)
        self.append(account)
        self.finding = Gtk.Box(spacing=6)
        self.link = button("", "Opens your browser", self.open_link)
        self.locate = button("Find it…", "Show me where the command is", self.find_command)
        self.recheck = button("Check again", "Look for it again", self.load)
        for widget in (self.link, self.locate, self.recheck):
            self.finding.append(widget)
        self.append(self.finding)

        self.heading("Model")
        self.model = Gtk.DropDown()
        self.model.connect("notify::selected", self.on_model)
        self.append(self.model)
        self.typed = Gtk.Entry(placeholder_text="Exact model name")
        self.typed.connect("changed", self.on_typed)
        self.append(self.typed)

        self.heading("Pet")
        pets = Gtk.Box(spacing=6)
        self.pet = Gtk.DropDown(hexpand=True)
        self.pet.connect("notify::selected", self.on_pet)
        pets.append(self.pet)
        self.remove_button = button("Delete", "Delete this pet", self.remove_pet)
        pets.append(self.remove_button)
        self.append(pets)
        self.name = Gtk.Entry(placeholder_text="Name")
        self.name.connect("changed", self.on_name)
        self.append(self.name)

        self.heading("Personality")
        self.personality = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False,
                                        top_margin=6, bottom_margin=6,
                                        left_margin=6, right_margin=6)
        editor = Gtk.ScrolledWindow(child=self.personality, min_content_height=90)
        editor.add_css_class("editor")
        self.append(editor)
        save = Gtk.Box(spacing=6)
        save.append(button("Save personality", "Used from the next message on",
                           self.save_personality))
        save.append(button("Reset", "Go back to the original", self.reset_personality))
        self.append(save)

        self.heading("Make a pet")
        self.append(button("New pet from picture…", "Or drop a picture on the pet", self.choose))
        self.cutout = Gtk.CheckButton(label="Remove plain background", active=True)
        self.append(self.cutout)
        self.note = Gtk.Label(xalign=0, wrap=True, max_width_chars=36)
        self.note.add_css_class("status")
        self.append(self.note)

        self.heading("Colors")
        self.themes = [key for key, _ in self.control.theme_choices()]
        self.theme = Gtk.DropDown.new_from_strings(
            [name for _, name in self.control.theme_choices()])
        self.theme.connect("notify::selected", self.on_theme)
        self.append(self.theme)
        self.colors = {}
        for part, name in theme.PARTS.items():
            line = Gtk.Box(spacing=6)
            line.append(Gtk.Label(label=name, xalign=0, hexpand=True))
            picker = Gtk.ColorDialogButton(
                dialog=Gtk.ColorDialog(title=name, with_alpha=False))
            picker.connect("notify::rgba", self.on_color, part)
            line.append(picker)
            self.append(line)
            self.colors[part] = picker
        self.show_theme()

        self.heading("Updates")
        self.version = Gtk.Label(xalign=0, wrap=True, max_width_chars=36)
        self.version.add_css_class("status")
        self.append(self.version)
        self.update_button = button("Check for updates", "", self.on_update)
        self.append(self.update_button)
        auto = Gtk.CheckButton(label="Auto-update while I'm away",
                               active=self.control.config["auto_update"])
        auto.connect("toggled", lambda b: self.control.set_auto_update(b.get_active()))
        self.append(auto)
        self.show_update()

    def heading(self, text):
        label = Gtk.Label(label=text, xalign=0)
        label.add_css_class("title")
        self.append(label)

    def load(self):
        """Show the current settings and check the login."""
        control = self.control
        provider = control.provider
        self.loading = True
        self.provider.set_selected(self.ids.index(provider.id))
        self.key.set_text("")
        self.note.set_label("")
        self.show_pet()
        server = provider.kind in ("local", "service")
        if server:
            self.address.set_text(control.config[provider.setting])
            self.address.set_placeholder_text(ADDRESS_HINTS[provider.kind])
        self.key_row.set_visible(provider.kind in ("key", "service"))
        self.address_row.set_visible(provider.kind == "local")
        self.service.set_visible(provider.kind == "service")
        if provider.kind == "service":
            choices = control.service_choices()
            self.service.set_model(Gtk.StringList.new([name for _, name in choices]))
            self.service.set_selected(control.service_chosen())
            self.show_service(control.service_chosen())
        self.sign_in.set_visible(False)
        self.link.set_label(LINKS[provider.kind])
        self.finding.set_visible(provider.kind == "key"
                                 or bool(provider.kind == "service" and provider.link))
        self.locate.set_visible(provider.kind == "command")
        self.recheck.set_visible(provider.kind == "command")
        self.show_models([])
        self.loading = False
        self.account.set_label("Checking…")
        control.check_account(self.on_account(provider))

    def on_account(self, provider):
        def show(result, error):
            if self.control.provider is not provider:
                return  # another AI was picked meanwhile
            ready, message, models = result or (False, error, [])
            self.account.set_label(message)
            if provider.kind in ("local", "service"):
                if provider.kind == "local":
                    self.finding.set_visible(not ready)
                if ready:
                    self.key.set_text("")
                    self.address.set_text(provider.address)
            elif provider.kind == "command":
                installed = provider.find() is not None
                self.sign_in.set_visible(installed and not ready)
                self.sign_in.set_sensitive(True)
                self.finding.set_visible(not ready)
                self.link.set_visible(not installed)
            elif ready:
                self.key.set_text("")
            self.show_models(models)
        return show

    def show_pet(self):
        config = self.control.config
        loading, self.loading = self.loading, True
        self.pet_ids = config.pet_ids()
        names = [config.pet(i)["name"] for i in self.pet_ids]
        if names != self.pet_names:
            self.pet_names = names
            self.pet.set_model(Gtk.StringList.new(names))
        self.pet.set_selected(self.pet_ids.index(config["pet"]))
        self.remove_button.set_visible(config["pet"] not in BUILT_IN)
        self.name.set_text(config.name)
        self.personality.get_buffer().set_text(config.pet()["personality"])
        self.loading = loading

    def on_pet(self, *_):
        index = self.pet.get_selected()
        if not self.loading and index < len(self.pet_ids):
            # Later, because this rebuilds the list that is still handling the click.
            pet_id = self.pet_ids[index]
            GLib.idle_add(lambda: self.control.choose_pet(pet_id) and False)

    def remove_pet(self):
        if self.remove_button.get_label() == "Delete":
            self.remove_button.set_label("Really?")
            GLib.timeout_add_seconds(
                3, lambda: self.remove_button.set_label("Delete") and False)
        else:
            self.remove_button.set_label("Delete")
            self.control.remove_pet()

    def save_personality(self):
        buffer = self.personality.get_buffer()
        self.control.set_personality(
            buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False))
        self.show_pet()
        self.note.set_label(f"Saved. {self.control.config.name} will use it from now on.")

    def reset_personality(self):
        self.control.set_personality("")
        self.show_pet()
        self.note.set_label("Back to the original personality.")

    def find_command(self):
        def chosen(path):
            self.control.choose_command(path)
            self.load()
        self.open_file(f"Find the {self.control.provider.command} command", None, chosen)

    def show_models(self, models):
        loading, self.loading = self.loading, True
        choices = self.control.model_choices(models)
        self.models = [model for model, _ in choices]
        self.model.set_model(Gtk.StringList.new([label for _, label in choices]))
        self.model.set_selected(self.models.index(self.control.provider.model)
                                if self.control.provider.model in self.models else 0)
        self.typed.set_visible(False)
        self.loading = loading

    def on_provider(self, *_):
        if not self.loading:
            self.control.choose_provider(self.ids[self.provider.get_selected()])
            self.load()

    def save_key(self):
        key = self.key.get_text().strip()
        if self.control.provider.kind == "service":
            self.connect_server()
        elif key:
            self.account.set_label("Checking the key…")
            self.control.save_key(key, self.on_account(self.control.provider))

    def show_service(self, index):
        """Only ask for an address if the service isn't a known one."""
        address = self.control.service_choices()[index][0]
        self.address_row.set_visible(address is None)
        self.key_row.set_visible(address != "")
        self.finding.set_visible(bool(address))
        self.link.set_visible(True)
        return address

    def on_service(self, *_):
        if self.loading:
            return
        address = self.show_service(self.service.get_selected())
        self.key.set_text("")
        self.address.set_text(address or "")
        self.show_models([])
        self.account.set_label("")
        if address:
            self.connect_server()

    def connect_server(self):
        self.account.set_label("Connecting…")
        self.control.connect_server(self.address.get_text(), self.key.get_text().strip(),
                                    self.on_account(self.control.provider))

    def show_theme(self):
        loading, self.loading = self.loading, True
        self.theme.set_selected(self.themes.index(self.control.config["theme"])
                                if self.control.config["theme"] in self.themes else 0)
        for part, color in self.control.palette().items():
            self.colors[part].set_rgba(rgba(color))
        self.loading = loading

    def on_theme(self, *_):
        if not self.loading:
            self.control.choose_theme(self.themes[self.theme.get_selected()])

    def on_color(self, picker, _property, part):
        if not self.loading:
            color = picker.get_rgba()
            self.control.set_color(part, "#" + "".join(
                f"{round(c * 255):02x}" for c in (color.red, color.green, color.blue)))

    def show_update(self):
        control = self.control
        self.version.set_label(control.update_note)
        self.update_button.set_label(f"Update to {control.update['version']}" if control.update
                                     else "Check for updates")
        self.update_button.set_sensitive(not control.updating)

    def on_update(self):
        self.control.install_update() if self.control.update else self.control.check_updates()

    def on_sign_in(self):
        self.sign_in.set_sensitive(False)
        self.account.set_label("Finish signing in in your browser…")
        self.control.sign_in(self.on_account(self.control.provider))

    def open_link(self):
        Gio.AppInfo.launch_default_for_uri(self.control.provider.link, None)

    def on_model(self, *_):
        index = self.model.get_selected()
        if self.loading or index >= len(self.models):
            return
        model = self.models[index]
        self.typed.set_visible(model is None)
        if model is None:
            self.typed.set_text("")
            self.typed.grab_focus()
        else:
            self.control.choose_model(model)

    def on_typed(self, *_):
        if self.typed.get_text().strip():
            self.control.choose_model(self.typed.get_text())

    def on_name(self, *_):
        if not self.loading:
            self.control.rename(self.name.get_text())
            self.app.title.set_label(self.control.config.name)

    def choose(self):
        images = Gtk.FileFilter(name="Pictures")
        images.add_mime_type("image/*")
        self.open_file("Choose a picture for your pet", images, self.app.add_picture)

    def open_file(self, title, kind, use):
        dialog = Gtk.FileDialog(title=title)
        if kind:
            filters = Gio.ListStore.new(Gtk.FileFilter)
            filters.append(kind)
            dialog.set_filters(filters)

        def chosen(source, result):
            try:
                file = source.open_finish(result)
            except GLib.Error:
                return  # cancelled
            use(file.get_path())
        dialog.open(None, None, chosen)


class Pet(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="io.github.claudepet.Wisp",
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.win = None

    # --- startup -------------------------------------------------------
    def do_command_line(self, command):
        args = command.get_arguments()[1:]
        action = args[0] if args else None
        if action is not None and action not in ACTIONS:
            command.printerr_literal(
                "usage: claude-pet [--toggle | --talk | --ask TEXT | --summon | --quit]\n")
            return 2
        if action == "--quit" or (action == "--summon" and self.win is not None):
            self.shutdown_pet()
            return 0
        if self.win is None:
            self.build()
        if action == "--toggle":
            self.toggle_chat()
        elif action == "--talk":
            self.control.toggle_talk()
        elif action == "--ask" and len(args) > 1:
            self.show_chat()
            self.control.send(" ".join(args[1:]))
        return 0

    def build(self):
        self.control = Controller(self)
        config = self.control.config
        self.follower = Follower(config["drag_lag"])
        self.following = False
        self.frame = 0

        self.css = Gtk.CssProvider()
        self.css.load_from_string(theme.fill(CSS, self.control.palette()))
        display = Gdk.Display.get_default()
        Gtk.StyleContext.add_provider_for_display(
            display, self.css, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        self.monitor = display.get_monitors().get_item(0)
        geo = self.monitor.get_geometry()

        self.win = layer_window(self, "claude-pet", PET_W, PET_H)
        Layer.set_monitor(self.win, self.monitor)
        self.pet = PetWidget()
        self.pet.set_cursor(Gdk.Cursor.new_from_name("pointer"))
        self.pet.set_tooltip_text("Click to chat · right-click to talk · "
                                  "middle-click to close · drag to move")
        self.win.set_child(self.pet)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self.on_drag_begin)
        drag.connect("drag-update", self.on_drag_update)
        drag.connect("drag-end", self.on_drag_end)
        right = Gtk.GestureClick(button=3)
        right.connect("pressed", lambda *_: self.control.toggle_talk())
        middle = Gtk.GestureClick(button=2)
        middle.connect("released", lambda *_: self.shutdown_pet())
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self.on_drop)
        for controller in (drag, right, middle, drop):
            self.pet.add_controller(controller)

        self.build_chat()
        self.move(*(load_position() or (geo.width - PET_W - 40, geo.height - PET_H - 60)))
        self.win.present()
        problems = [p for p in (config.problem, self.set_look()) if p]
        for problem in problems:
            self.add_bubble(problem, "error")
        if problems:
            self.show_chat()
        GLib.timeout_add(33, self.tick)
        self.control.watch_for_updates()

    def build_chat(self):
        self.chat = layer_window(self, "claude-pet-chat", CHAT_W, CHAT_H)
        Layer.set_monitor(self.chat, self.monitor)
        Layer.set_keyboard_mode(self.chat, Layer.KeyboardMode.ON_DEMAND)
        panel = column()
        panel.add_css_class("panel")
        inner = column(margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        panel.append(inner)

        header = Gtk.Box(spacing=6)
        titles = column(0, hexpand=True)
        self.title = Gtk.Label(label=self.control.config.name, xalign=0,
                               ellipsize=Pango.EllipsizeMode.END)
        self.title.add_css_class("title")
        self.status = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.status.add_css_class("status")
        titles.append(self.title)
        titles.append(self.status)
        header.append(titles)
        self.gear = button("⚙", "Settings", self.toggle_settings)
        header.append(button("New", "Start a new conversation", self.control.new_chat))
        header.append(self.gear)
        header.append(button("Quit", "Send the pet home", self.shutdown_pet))
        header.append(button("✕", "Close (Esc)", self.hide_chat))
        inner.append(header)

        self.messages = column()
        self.scroll = Gtk.ScrolledWindow(vexpand=True, child=self.messages,
                                         hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.scroll.get_vadjustment().connect(
            "changed", lambda a: a.set_value(a.get_upper()))
        talk = column()
        talk.append(self.scroll)
        row = Gtk.Box(spacing=6)
        self.entry = Gtk.Entry(hexpand=True, placeholder_text="Say something…")
        self.entry.connect("activate", lambda *_: self.send_entry())
        self.mic = button("Talk", "Record your voice", self.control.toggle_talk)
        self.send_button = button("Send", "Send, or stop a reply", self.send_or_stop)
        self.send_button.add_css_class("send")
        for widget in (self.entry, self.mic, self.send_button):
            row.append(widget)
        talk.append(row)

        self.settings = Settings(self)
        self.pages = Gtk.Stack(vexpand=True)
        self.pages.add_named(talk, "talk")
        self.pages.add_named(
            Gtk.ScrolledWindow(child=self.settings,
                               hscrollbar_policy=Gtk.PolicyType.NEVER), "settings")
        # GTK leaves hidden pages in the old colors, so color each one as it appears.
        for page in self.pages.observe_children():
            page.connect("map", lambda *_: self.css.load_from_string(
                theme.fill(CSS, self.control.palette())))
        inner.append(self.pages)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.on_key)
        self.chat.add_controller(keys)
        self.chat.set_child(panel)
        self.control.greet()
        self.refresh()

    # --- what the controller needs -------------------------------------
    def post(self, function):
        GLib.idle_add(lambda: function() and False)

    def add_bubble(self, text, kind):
        label = Gtk.Label(label=text, wrap=True, selectable=True, xalign=0,
                          wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=36,
                          can_focus=False)
        label.set_halign(Gtk.Align.END if kind == "user" else Gtk.Align.START)
        label.set_css_classes(["bubble", kind])
        self.messages.append(label)
        return label

    def set_bubble(self, label, text, kind):
        label.set_label(text)
        label.set_css_classes(["bubble", kind])

    def clear_bubbles(self):
        while child := self.messages.get_first_child():
            self.messages.remove(child)

    def set_draft(self, text):
        self.entry.set_text(text)

    def show_update(self):
        self.settings.show_update()

    def announce(self, text):
        self.add_bubble(text, "pet")
        self.hop()

    def hop(self):
        self.pet.creature.hop()

    def chat_visible(self):
        return self.chat.get_visible()

    def show_chat(self):
        self.control.touch()
        self.hop()
        self.show_page("talk")
        self.chat.present()
        self.entry.grab_focus()

    def refresh(self):
        mood, status = self.control.state()
        recording, busy = self.control.voice.recording, self.control.busy
        self.pet.creature.mood = mood
        self.status.set_label(status)
        self.mic.set_label("Done" if recording else "Talk")
        self.mic.set_sensitive(not self.control.transcribing and not busy)
        self.mic.set_css_classes(["recording"] if recording else [])
        self.send_button.set_label("Stop" if busy else "Send")

    def load_pixels(self, path):
        try:
            _, width, height = GdkPixbuf.Pixbuf.get_file_info(path)
            if max(width, height) > MAX_SIZE:
                picture = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, MAX_SIZE, MAX_SIZE, True)
            else:
                picture = GdkPixbuf.Pixbuf.new_from_file(path)
        except GLib.Error as err:
            raise ValueError(err.message) from err
        picture = picture.apply_embedded_orientation() or picture
        if not picture.get_has_alpha():
            picture = picture.add_alpha(False, 0, 0, 0)
        width, height, stride = picture.get_width(), picture.get_height(), picture.get_rowstride()
        data = picture.get_pixels()
        return width, height, b"".join(
            data[y * stride:y * stride + width * 4] for y in range(height))

    # --- pictures ------------------------------------------------------
    def set_look(self):
        config = self.control.config
        return self.pet.set_look(config["pet"], config.pet()["image"])

    def show_pet(self):
        problem = self.set_look()
        self.title.set_label(self.control.config.name)
        self.settings.show_pet()
        self.settings.note.set_label(problem or "")
        self.show_theme()

    def show_theme(self):
        self.css.load_from_string(theme.fill(CSS, self.control.palette()))
        self.settings.show_theme()

    def add_picture(self, path):
        try:
            if not path:
                raise ValueError("it isn't a file on this computer")
            self.control.add_picture(path, self.settings.cutout.get_active())
            problem = None
        except (OSError, ValueError) as err:
            problem = f"I couldn't use that picture: {err}"
        self.settings.note.set_label(problem or "Saved as a new pet. You can rename it above.")
        if problem and self.pages.get_visible_child_name() != "settings":
            self.show_chat()
            self.add_bubble(problem, "error")

    def on_drop(self, _target, value, *_):
        files = value.get_files()
        if files:
            self.add_picture(files[0].get_path())
        return bool(files)

    # --- animation and movement ----------------------------------------
    def tick(self):
        self.frame += 1
        creature = self.pet.creature
        if creature.mood == "sleeping" and self.frame % 4:
            return True
        if self.frame % 4 == 0 and not self.follower.dragging:
            pos = cursor_position()
            if pos:
                geo = self.monitor.get_geometry()
                creature.look_towards(pos[0] - geo.x - self.x - PET_W / 2,
                                      pos[1] - geo.y - self.y - PET_H / 2)
            self.refresh()
        self.pet.queue_draw()
        return True

    def clamp(self, x, y):
        geo = self.monitor.get_geometry()
        return (int(min(max(x, 0), geo.width - PET_W)),
                int(min(max(y, 0), geo.height - PET_H)))

    def move(self, x, y):
        geo = self.monitor.get_geometry()
        self.x, self.y = self.clamp(x, y)
        Layer.set_margin(self.win, Layer.Edge.LEFT, self.x)
        Layer.set_margin(self.win, Layer.Edge.TOP, self.y)
        # Chat sits beside the pet, on whichever side has room.
        cx = self.x - CHAT_W - 8
        if cx < 8:
            cx = self.x + PET_W + 8
        cy = min(max(self.y + PET_H - CHAT_H, 50), geo.height - CHAT_H - 8)
        Layer.set_margin(self.chat, Layer.Edge.LEFT, cx)
        Layer.set_margin(self.chat, Layer.Edge.TOP, cy)

    def on_drag_begin(self, *_):
        cursor = cursor_position()
        # Sway has no way to ask for the cursor, but while a button is held it
        # reports the distance from the click, even as the window moves.
        self.dragged = (0, 0) if not cursor and os.environ.get("SWAYSOCK") else None
        cursor = cursor or self.dragged
        self.follower.begin(cursor, (self.x, self.y))
        if cursor and not self.following:
            self.following = True
            self.pet.add_tick_callback(self.follow)

    def follow(self, *_):
        cursor = None
        if self.follower.dragging:
            cursor = self.dragged or cursor_position()
        spot, self.following = self.follower.step(cursor, self.clamp)
        if spot != (self.x, self.y):
            self.move(*spot)
        return self.following

    def on_drag_update(self, _gesture, dx, dy):
        if self.dragged:
            self.dragged = dx, dy
            return
        # Elsewhere the distance is from the window, which moves along.
        follower = self.follower
        if not follower.cursor and (follower.moved or max(abs(dx), abs(dy)) > 6):
            follower.moved = True
            self.move(self.x + dx, self.y + dy)
            follower.target = (self.x, self.y)

    def on_drag_end(self, *_):
        self.follower.dragging = False
        self.control.touch()
        if self.follower.moved:
            save_position(*self.follower.target)
        else:
            self.toggle_chat()

    # --- chat ----------------------------------------------------------
    def on_key(self, _controller, key, *_):
        if key != Gdk.KEY_Escape:
            return False
        self.hide_chat()
        return True

    def show_page(self, page):
        self.pages.set_visible_child_name(page)
        self.gear.set_label("Back" if page == "settings" else "⚙")

    def toggle_settings(self):
        if self.pages.get_visible_child_name() == "settings":
            self.show_page("talk")
        else:
            self.settings.load()
            self.show_page("settings")

    def hide_chat(self):
        self.control.touch()
        self.chat.set_visible(False)

    def toggle_chat(self):
        self.hide_chat() if self.chat_visible() else self.show_chat()

    def send_entry(self):
        if not self.control.busy:
            text = self.entry.get_text()
            self.entry.set_text("")
            self.control.send(text)

    def send_or_stop(self):
        self.control.stop() if self.control.busy else self.send_entry()

    def shutdown_pet(self):
        if self.win is not None:
            self.control.close()
        self.quit()


def main(argv):
    pet = Pet()
    code = pet.run(argv)
    if pet.win is not None and pet.control.after_close:
        pet.control.after_close()
    return code
