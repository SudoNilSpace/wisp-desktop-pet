"""The pet's windows on Windows, using Qt. Also runs on Linux for testing."""
import getpass
import os
import sys
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, QPoint, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QCursor, QDesktopServices, QFontDatabase, QIcon, QImage,
                           QImageReader, QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QCheckBox, QColorDialog, QComboBox, QFileDialog, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox,
                               QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy,
                               QStackedWidget,
                               QSystemTrayIcon, QVBoxLayout, QWidget)

from . import theme, updates
from .config import BUILT_IN, STATE_DIR, WINDOWS, load_position, save_position
from .controller import Controller, Follower
from .creature import PET_H, PET_W, Creature
from .imaging import MAX_SIZE
from .providers import PROVIDERS

CHAT_W, CHAT_H = 360, 440  # the same as on Linux
ASSETS = Path(__file__).resolve().parent / "assets"
RESTING = STATE_DIR / "resting"
LINKS = {"key": "Get a key", "command": "How to install", "local": "Get Ollama",
         "service": "Get a key"}
ADDRESS_HINTS = {"local": "Address (blank to search)", "service": "api.example.com/v1"}
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

STYLE = """
#panel { background: $background; border: 1px solid $border; border-radius: 4px; }
QWidget { color: $text; font-family: "JetBrains Mono"; font-size: 14px; }
QScrollArea, #page { background: transparent; border: none; }
#title { color: $title; font-weight: 700; }
#status { color: $muted; font-size: 11px; }
QLabel[kind] { border-radius: 2px; }
QLabel[kind="user"] { background: $accent; color: $on_accent; }
QLabel[kind="pet"] { background: $surface; }
QLabel[kind="error"] { background: #4a1a1a; color: #ffecec; }
QLineEdit, QComboBox, QPlainTextEdit { background: $input; border: 1px solid $border;
  border-radius: 2px; padding: 4px 8px; min-height: 25px; selection-background-color: $accent; }
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus { border-color: $accent; }
QComboBox { background: $surface; border: none; padding: 5px 10px; font-weight: 700; }
QComboBox::drop-down { border: none; width: 24px; }
QCheckBox::indicator { width: 18px; height: 18px; background: $input;
  border: 1px solid $outline; border-radius: 2px; }
QCheckBox::indicator:checked { background: $accent; image: url("ICONS/check.png"); }
QComboBox::down-arrow { image: url("ICONS/arrow.png"); width: 12px; height: 12px; }
QComboBox QAbstractItemView { background: $input; selection-background-color: $hover; }
QPushButton { background: $surface; border: none; border-radius: 2px; padding: 4px 10px;
  min-height: 27px; font-weight: 700; }
QPushButton:hover { background: $hover; }
QPushButton:disabled { color: $muted; }
QPushButton#send { background: $accent; color: $on_accent; }
QPushButton#send:hover { background: $accent_hover; }
QPushButton[recording="true"] { background: #b3261e; color: #ffffff; }
QScrollBar:vertical { background: transparent; width: 8px; }
QScrollBar::handle:vertical { background: $hover; min-height: 24px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QToolTip { background: $input; color: $text; border: 1px solid $border; }
"""


def color(value, alpha=1.0):
    result = QColor(value)
    result.setAlphaF(alpha)
    return result


class Canvas:
    def __init__(self, painter, image):
        self.painter, self.picture = painter, image
        self.save, self.restore = painter.save, painter.restore
        self.translate, self.scale = painter.translate, painter.scale

    def dot(self, x, y, r, fill, alpha=1.0):
        self.painter.setPen(Qt.PenStyle.NoPen)
        self.painter.setBrush(color(fill, alpha))
        self.painter.drawEllipse(QRectF(x - r, y - r, r * 2, r * 2))

    def shape(self, start, curves, fill):
        path = QPainterPath()
        path.moveTo(*start)
        for curve in curves:
            path.cubicTo(*curve)
        path.closeSubpath()
        self.painter.fillPath(path, color(fill))

    def line(self, width, fill, start, curve):
        path = QPainterPath()
        path.moveTo(*start)
        path.cubicTo(*curve)
        pen = QPen(color(fill), width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        self.painter.strokePath(path, pen)

    def image(self, x, y, width, height, smooth):
        self.painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, smooth)
        self.painter.drawImage(QRectF(x, y, width, height), self.picture)


def render(creature, image, target):
    painter = QPainter(target)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    creature.draw(Canvas(painter, image))
    painter.end()


class Overlay(QWidget):
    def __init__(self, width, height):
        super().__init__(None, Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(width, height)


class PetWindow(Overlay):
    def __init__(self, app):
        super().__init__(PET_W, PET_H)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.app = app
        self.creature = Creature()
        self.picture = None
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click to chat · right-click to talk · "
                        "middle-click to close · drag to move")

    def set_look(self, name, path):
        """Show a built-in pet, or a picture. Returns a problem to report, or None."""
        self.creature.look_name = name
        self.picture = self.creature.image_size = None
        if path:
            reader = QImageReader(os.path.expanduser(path))
            picture = reader.read()
            if picture.isNull():
                return f"I couldn't load the image {path}: {reader.errorString()}"
            self.picture = picture
            self.creature.image_size = picture.width(), picture.height()
        return None

    def paintEvent(self, _event):
        render(self.creature, self.picture, self)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.app.drag_begin()
        elif event.button() == Qt.MouseButton.RightButton:
            self.app.control.toggle_talk()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.app.drag_end()
        elif event.button() == Qt.MouseButton.MiddleButton:
            self.app.close_pet()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.app.add_picture(event.mimeData().urls()[0].toLocalFile())


def button(label, tip, callback):
    widget = QPushButton(label)
    widget.setToolTip(tip)
    widget.clicked.connect(lambda: callback())
    return widget


def text(value="", name="status"):
    label = QLabel(value)
    label.setObjectName(name)
    label.setWordWrap(True)
    return label


def row(*widgets):
    layout = QHBoxLayout()
    layout.setSpacing(6)
    for widget in widgets:
        layout.addWidget(widget)
    return layout


class Choice(QComboBox):
    """Ignores the wheel, so scrolling the page can't change it by accident."""

    def wheelEvent(self, event):
        event.ignore()


class Settings(QWidget):
    """The page behind the gear button."""

    def __init__(self, app):
        super().__init__()
        self.setObjectName("page")
        self.app, self.control = app, app.control
        self.ids = list(PROVIDERS)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 6, 0)
        layout.setSpacing(8)

        layout.addWidget(text("Talk to", "title"))
        self.provider = Choice()
        self.provider.addItems([p.label for p in PROVIDERS.values()])
        self.provider.activated.connect(self.on_provider)
        layout.addWidget(self.provider)
        self.service = Choice()
        self.service.activated.connect(self.on_service)
        layout.addWidget(self.service)
        self.key = QLineEdit(placeholderText="Paste your API key")
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.returnPressed.connect(self.save_key)
        self.save = button("Save", "Check and save this key", self.save_key)
        layout.addLayout(row(self.key, self.save))
        self.address = QLineEdit(placeholderText="Address (blank to search)")
        self.address.returnPressed.connect(self.connect_server)
        self.connect_button = button("Connect", "Connect to this address",
                                     self.connect_server)
        layout.addLayout(row(self.address, self.connect_button))
        self.account = text()
        self.sign_in = button("Sign in", "Opens your browser", self.on_sign_in)
        self.link = button("", "Opens your browser", self.open_link)
        account = row(self.account, self.sign_in)
        account.setStretch(0, 1)
        layout.addLayout(account)
        self.locate = button("Find it…", "Show me where the command is", self.find_command)
        self.recheck = button("Check again", "Look for it again", self.load)
        layout.addLayout(row(self.link, self.locate, self.recheck))

        layout.addWidget(text("Model", "title"))
        self.model = Choice()
        self.model.activated.connect(self.on_model)
        layout.addWidget(self.model)
        self.typed = QLineEdit(placeholderText="Exact model name")
        self.typed.textEdited.connect(
            lambda name: name.strip() and self.control.choose_model(name))
        layout.addWidget(self.typed)

        layout.addWidget(text("Pet", "title"))
        self.pet = Choice()
        self.pet.activated.connect(lambda i: self.control.choose_pet(self.pet_ids[i]))
        self.remove_button = button("Delete", "Delete this pet", self.remove_pet)
        pets = row(self.pet, self.remove_button)
        pets.setStretch(0, 1)
        layout.addLayout(pets)
        self.name = QLineEdit(placeholderText="Name")
        self.name.textEdited.connect(self.on_name)
        layout.addWidget(self.name)
        layout.addWidget(text("Personality", "title"))
        self.personality = QPlainTextEdit(tabChangesFocus=True)
        self.personality.setFixedHeight(100)
        layout.addWidget(self.personality)
        layout.addLayout(row(
            button("Save personality", "Used from the next message on", self.save_personality),
            button("Reset", "Go back to the original", self.reset_personality)))

        layout.addWidget(text("Make a pet", "title"))
        layout.addWidget(button("New pet from picture…", "Or drop a picture on the pet",
                                self.choose))
        self.cutout = QCheckBox("Remove plain background")
        self.cutout.setChecked(True)
        layout.addWidget(self.cutout)
        if WINDOWS:
            autostart = QCheckBox("Start when I log in")
            autostart.setChecked(starts_at_login())
            autostart.toggled.connect(set_start_at_login)
            layout.addWidget(autostart)
        self.note = text()
        layout.addWidget(self.note)

        layout.addWidget(text("Colors", "title"))
        self.themes = [key for key, _ in self.control.theme_choices()]
        self.theme = Choice()
        self.theme.addItems([name for _, name in self.control.theme_choices()])
        self.theme.activated.connect(lambda i: self.control.choose_theme(self.themes[i]))
        layout.addWidget(self.theme)
        self.colors = {}
        for part, name in theme.PARTS.items():
            self.colors[part] = button("", f"Change {name.lower()}",
                                       lambda part=part: self.pick_color(part))
            self.colors[part].setFixedWidth(64)
            line = row(QLabel(name), self.colors[part])
            line.setStretch(0, 1)
            layout.addLayout(line)
        self.show_theme()

        layout.addWidget(text("Updates", "title"))
        self.version = text()
        layout.addWidget(self.version)
        self.update_button = button("Check for updates", "", self.on_update)
        layout.addWidget(self.update_button)
        auto = QCheckBox("Auto-update while I'm away")
        auto.setChecked(self.control.config["auto_update"])
        auto.toggled.connect(self.control.set_auto_update)
        layout.addWidget(auto)
        layout.addStretch()
        self.show_update()

    def load(self):
        """Show the current settings and check the login."""
        provider = self.control.provider
        self.provider.setCurrentIndex(self.ids.index(provider.id))
        self.show_models([])
        self.key.clear()
        self.note.clear()
        self.show_pet()
        server = provider.kind in ("local", "service")
        if server:
            self.address.setText(self.control.config[provider.setting])
            self.address.setPlaceholderText(ADDRESS_HINTS[provider.kind])
        for widget in (self.key, self.save):
            widget.setVisible(provider.kind in ("key", "service"))
        for widget in (self.address, self.connect_button):
            widget.setVisible(provider.kind == "local")
        self.sign_in.hide()
        self.link.setText(LINKS[provider.kind])
        self.link.setVisible(provider.kind == "key")
        self.service.setVisible(provider.kind == "service")
        if provider.kind == "service":
            self.service.clear()
            self.service.addItems([name for _, name in self.control.service_choices()])
            self.service.setCurrentIndex(self.control.service_chosen())
            self.show_service(self.control.service_chosen())
        self.locate.hide()
        self.recheck.hide()
        self.account.setText("Checking…")
        self.control.check_account(self.on_account(provider))

    def on_account(self, provider):
        def show(result, error):
            if self.control.provider is not provider:
                return  # another AI was picked meanwhile
            ready, message, models = result or (False, error, [])
            self.account.setText(message)
            if provider.kind in ("local", "service"):
                if provider.kind == "local":
                    self.link.setVisible(not ready)
                if ready:
                    self.key.clear()
                    self.address.setText(provider.address)
            elif provider.kind == "command":
                installed = provider.find() is not None
                self.sign_in.setVisible(installed and not ready)
                self.sign_in.setEnabled(True)
                self.link.setVisible(not installed)
                self.locate.setVisible(not ready)
                self.recheck.setVisible(not ready)
            elif ready:
                self.key.clear()
            self.show_models(models)
        return show

    def show_pet(self):
        config = self.control.config
        self.pet_ids = config.pet_ids()
        self.pet.clear()
        self.pet.addItems([config.pet(i)["name"] for i in self.pet_ids])
        self.pet.setCurrentIndex(self.pet_ids.index(config["pet"]))
        self.remove_button.setVisible(config["pet"] not in BUILT_IN)
        self.name.setText(config.name)
        self.personality.setPlainText(config.pet()["personality"])

    def remove_pet(self):
        name = self.control.config.name
        if QMessageBox.question(self, "Delete pet", f"Delete {name} for good?") \
                == QMessageBox.StandardButton.Yes:
            self.control.remove_pet()

    def save_personality(self):
        self.control.set_personality(self.personality.toPlainText())
        self.show_pet()
        self.note.setText(f"Saved. {self.control.config.name} will use it from now on.")

    def reset_personality(self):
        self.control.set_personality("")
        self.show_pet()
        self.note.setText("Back to the original personality.")

    def find_command(self):
        command = self.control.provider.command
        path, _ = QFileDialog.getOpenFileName(self, f"Find the {command} command", "",
                                              f"{command} ({command}*);;All files (*)")
        if path:
            self.control.choose_command(path)
            self.load()

    def show_models(self, models):
        choices = self.control.model_choices(models)
        self.models = [model for model, _ in choices]
        self.model.clear()
        self.model.addItems([label for _, label in choices])
        current = self.control.provider.model
        self.model.setCurrentIndex(self.models.index(current) if current in self.models else 0)
        self.typed.hide()

    def on_model(self, index):
        model = self.models[index]
        self.typed.setVisible(model is None)
        if model is None:
            self.typed.clear()
            self.typed.setFocus()
        else:
            self.control.choose_model(model)

    def on_provider(self, index):
        self.control.choose_provider(self.ids[index])
        self.load()

    def save_key(self):
        key = self.key.text().strip()
        if self.control.provider.kind == "service":
            self.connect_server()
        elif key:
            self.account.setText("Checking the key…")
            self.control.save_key(key, self.on_account(self.control.provider))

    def show_service(self, index):
        """Only ask for an address if the service isn't a known one."""
        address = self.control.service_choices()[index][0]
        for widget in (self.address, self.connect_button):
            widget.setVisible(address is None)
        for widget in (self.key, self.save):
            widget.setVisible(address != "")
        self.link.setVisible(bool(address))
        return address

    def on_service(self, index):
        address = self.show_service(index)
        self.key.clear()
        self.address.setText(address or "")
        self.show_models([])
        self.account.clear()
        if address:
            self.connect_server()

    def connect_server(self):
        self.account.setText("Connecting…")
        self.control.connect_server(self.address.text(), self.key.text().strip(),
                                    self.on_account(self.control.provider))

    def show_theme(self):
        chosen = self.control.config["theme"]
        self.theme.setCurrentIndex(self.themes.index(chosen) if chosen in self.themes else 0)
        for part, value in self.control.palette().items():
            self.colors[part].setStyleSheet(
                f"background: {value}; border: 1px solid #808080; min-height: 20px;")

    def pick_color(self, part):
        # Not a child of the chat, whose style would spill into the dialog.
        chosen = QColorDialog.getColor(QColor(self.control.palette()[part]), None,
                                       theme.PARTS[part])
        if chosen.isValid():
            self.control.set_color(part, chosen.name())

    def show_update(self):
        control = self.control
        self.version.setText(control.update_note)
        self.update_button.setText(f"Update to {control.update['version']}" if control.update
                                   else "Check for updates")
        self.update_button.setEnabled(not control.updating)

    def on_update(self):
        self.control.install_update() if self.control.update else self.control.check_updates()

    def on_sign_in(self):
        self.sign_in.setEnabled(False)
        self.account.setText("Finish signing in in your browser…")
        self.control.sign_in(self.on_account(self.control.provider))

    def open_link(self):
        QDesktopServices.openUrl(QUrl(self.control.provider.link))

    def on_name(self, name):
        self.control.rename(name)
        self.app.title.setText(self.control.config.name)
        self.pet.setItemText(self.pet.currentIndex(), self.control.config.name)

    def choose(self):
        patterns = " ".join(f"*.{bytes(f).decode()}" for f in QImageReader.supportedImageFormats())
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose a picture for your pet", "", f"Pictures ({patterns})")
        if path:
            self.app.add_picture(path)


def launch_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    return f'"{sys.executable}" "{os.path.abspath(sys.argv[0])}"'


def starts_at_login():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, "Wisp")[0] == launch_command()
    except OSError:
        return False


def set_start_at_login(enabled):
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if enabled:
            winreg.SetValueEx(key, "Wisp", 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(key, "Wisp")
            except FileNotFoundError:
                pass


class Pet(QObject):
    posted = Signal(object)

    def __init__(self):
        super().__init__()
        self.posted.connect(lambda function: function(), Qt.ConnectionType.QueuedConnection)
        self.control = Controller(self)
        config = self.control.config
        self.follower = Follower(config["drag_lag"])
        self.frame = 0
        self.pet = PetWindow(self)
        self.build_tray()
        self.build_chat()
        area = QApplication.primaryScreen().availableGeometry()
        self.move(*(load_position()
                    or (area.right() - PET_W - 40, area.bottom() - PET_H)))
        self.pet.show()
        problems = [p for p in (config.problem, self.set_look()) if p]
        for problem in problems:
            self.add_bubble(problem, "error")
        if problems:
            self.show_chat()
        self.ticker = QTimer(self, interval=33)
        self.ticker.timeout.connect(self.tick)
        self.ticker.start()
        self.follow_timer = QTimer(self, interval=8)
        self.follow_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.follow_timer.timeout.connect(self.follow)
        # An update while the pet was tucked away shouldn't bring it back out.
        if RESTING.exists():
            RESTING.unlink()
            if self.tray:
                self.explained = True
                self.close_pet()
        self.control.watch_for_updates()

    def build_chat(self):
        self.chat = Overlay(CHAT_W, CHAT_H)
        self.chat.setStyleSheet(style_sheet(self.control.palette()))
        self.chat.keyPressEvent = lambda event: (
            self.hide_chat() if event.key() == Qt.Key.Key_Escape else None)
        outer = QVBoxLayout(self.chat)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(objectName="panel")
        outer.addWidget(panel)
        inner = QVBoxLayout(panel)
        inner.setContentsMargins(12, 12, 12, 12)

        self.title = text(self.control.config.name, "title")
        self.status = text()
        for label in (self.title, self.status):
            label.setWordWrap(False)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(self.title)
        titles.addWidget(self.status)
        self.gear = button("⚙", "Settings", self.toggle_settings)
        header = row(button("New", "Start a new conversation", self.control.new_chat),
                     self.gear, button("Hide", "Close the pet; reopen it from the taskbar's tray "
                                       "or the Start menu", self.close_pet),
                     button("✕", "Close (Esc)", self.hide_chat))
        header.insertLayout(0, titles, 1)
        inner.addLayout(header)

        self.messages = QWidget(objectName="page")
        self.bubbles = QVBoxLayout(self.messages)
        self.bubbles.setContentsMargins(0, 0, 0, 0)
        self.bubbles.setSpacing(8)
        self.bubbles.addStretch()
        scroll = QScrollArea(widgetResizable=True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(self.messages)
        bar = scroll.verticalScrollBar()
        bar.rangeChanged.connect(lambda _low, high: bar.setValue(high))
        self.entry = QLineEdit(placeholderText="Say something…")
        self.entry.returnPressed.connect(self.send_entry)
        self.mic = button("Talk", "Record your voice", self.control.toggle_talk)
        self.send_button = button("Send", "Send, or stop a reply", self.send_or_stop)
        self.send_button.setObjectName("send")
        talk = QWidget(objectName="page")
        layout = QVBoxLayout(talk)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(scroll)
        layout.addLayout(row(self.entry, self.mic, self.send_button))

        self.settings = Settings(self)
        settings_scroll = QScrollArea(widgetResizable=True)
        settings_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        settings_scroll.setWidget(self.settings)
        self.pages = QStackedWidget()
        self.pages.addWidget(talk)
        self.pages.addWidget(settings_scroll)
        inner.addWidget(self.pages)
        self.control.greet()
        self.refresh()

    # --- what the controller needs -------------------------------------
    def post(self, function):
        self.posted.emit(function)

    def add_bubble(self, value, kind):
        label = QLabel(value)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setContentsMargins(12, 8, 12, 8)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        side = Qt.AlignmentFlag.AlignRight if kind == "user" else Qt.AlignmentFlag.AlignLeft
        # Add it first: the text is measured with the font the panel gives it.
        self.bubbles.insertWidget(self.bubbles.count() - 1, label, 0, side)
        self.set_bubble(label, value, kind)
        return label

    def set_bubble(self, label, value, kind):
        # Wrapped labels guess a narrow width, so size them to their text.
        label.ensurePolished()
        widest = max(label.fontMetrics().horizontalAdvance(line)
                     for line in value.split("\n"))
        label.setText(value)
        label.setProperty("kind", kind)
        label.style().unpolish(label)
        label.style().polish(label)
        width = min(widest + 26, CHAT_W - 42)
        # Without an exact height, Qt cuts the last lines off long messages.
        label.setMinimumSize(0, 0)
        label.setFixedSize(width, label.heightForWidth(width))

    def clear_bubbles(self):
        while self.bubbles.count() > 1:
            self.bubbles.takeAt(0).widget().deleteLater()

    def set_draft(self, value):
        self.entry.setText(value)

    def show_update(self):
        self.settings.show_update()

    def announce(self, value):
        self.add_bubble(value, "pet")
        self.hop()
        if self.tray:
            self.tray.showMessage(self.control.config.name, value)

    def hop(self):
        self.pet.creature.hop()

    def chat_visible(self):
        return self.chat.isVisible()

    def show_chat(self):
        self.control.touch()
        self.hop()
        self.show_page(0)
        self.chat.show()
        self.chat.activateWindow()
        self.entry.setFocus()

    def refresh(self):
        mood, status = self.control.state()
        recording, busy = self.control.voice.recording, self.control.busy
        self.pet.creature.mood = mood
        self.status.setText(self.status.fontMetrics().elidedText(
            status, Qt.TextElideMode.ElideRight, self.status.width()))
        self.mic.setText("Done" if recording else "Talk")
        self.mic.setEnabled(not self.control.transcribing and not busy)
        if self.mic.property("recording") != recording:
            self.mic.setProperty("recording", recording)
            self.mic.style().unpolish(self.mic)
            self.mic.style().polish(self.mic)
        self.send_button.setText("Stop" if busy else "Send")

    def load_pixels(self, path):
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        picture = reader.read()
        if picture.isNull():
            raise ValueError(reader.errorString())
        if max(picture.width(), picture.height()) > MAX_SIZE:
            picture = picture.scaled(MAX_SIZE, MAX_SIZE, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
        picture = picture.convertToFormat(QImage.Format.Format_RGBA8888)
        return picture.width(), picture.height(), bytes(picture.constBits())

    # --- pictures ------------------------------------------------------
    def set_look(self):
        config = self.control.config
        problem = self.pet.set_look(config["pet"], config.pet()["image"])
        self.show_tray_icon()
        return problem

    def show_pet(self):
        problem = self.set_look()
        self.title.setText(self.control.config.name)
        self.settings.show_pet()
        self.settings.note.setText(problem or "")
        self.show_theme()

    def show_theme(self):
        self.chat.setStyleSheet(style_sheet(self.control.palette()))
        self.settings.show_theme()

    def add_picture(self, path):
        try:
            if not path:
                raise ValueError("it isn't a file on this computer")
            self.control.add_picture(path, self.settings.cutout.isChecked())
            problem = None
        except (OSError, ValueError) as err:
            problem = f"I couldn't use that picture: {err}"
        self.settings.note.setText(problem or "Saved as a new pet. You can rename it above.")
        if problem and self.pages.currentIndex() == 0:
            self.show_chat()
            self.add_bubble(problem, "error")

    # --- animation and movement ----------------------------------------
    def tick(self):
        self.frame += 1
        creature = self.pet.creature
        if creature.mood == "sleeping" and self.frame % 4:
            return
        if self.frame % 4 == 0 and not self.follower.dragging:
            pos = QCursor.pos()
            creature.look_towards(pos.x() - self.x - PET_W / 2, pos.y() - self.y - PET_H / 2)
            self.refresh()
        self.pet.update()

    @staticmethod
    def area(x, y):
        """The usable area of the screen the pet is mostly on."""
        middle = QPoint(int(x + PET_W / 2), int(y + PET_H / 2))
        screen = QApplication.screenAt(middle) or QApplication.primaryScreen()
        return screen.availableGeometry()

    def clamp(self, x, y):
        area = self.area(x, y)
        return (int(min(max(x, area.x()), area.x() + area.width() - PET_W)),
                int(min(max(y, area.y()), area.y() + area.height() - PET_H)))

    def move(self, x, y):
        self.x, self.y = self.clamp(x, y)
        self.pet.move(self.x, self.y)
        # Chat sits beside the pet, on whichever side has room.
        area = self.area(self.x, self.y)
        cx = self.x - CHAT_W - 8
        if cx < area.x() + 8:
            cx = self.x + PET_W + 8
        cy = max(self.y + PET_H - CHAT_H, area.y() + 8)
        self.chat.move(cx, cy)

    def drag_begin(self):
        pos = QCursor.pos()
        self.follower.begin((pos.x(), pos.y()), (self.x, self.y))
        self.follow_timer.start()

    def follow(self):
        pos = QCursor.pos()
        spot, going = self.follower.step((pos.x(), pos.y()), self.clamp)
        if spot != (self.x, self.y):
            self.move(*spot)
        if not going:
            self.follow_timer.stop()

    def drag_end(self):
        self.follower.dragging = False
        self.control.touch()
        if self.follower.moved:
            save_position(*self.follower.target)
        else:
            self.toggle_chat()

    # --- chat ----------------------------------------------------------
    def show_page(self, index):
        self.pages.setCurrentIndex(index)
        self.gear.setText("Back" if index else "⚙")

    def toggle_settings(self):
        if self.pages.currentIndex():
            self.show_page(0)
        else:
            self.settings.load()
            self.show_page(1)

    def hide_chat(self):
        self.control.touch()
        self.chat.hide()

    def toggle_chat(self):
        self.hide_chat() if self.chat_visible() else self.show_chat()

    def send_entry(self):
        if not self.control.busy:
            value = self.entry.text()
            self.entry.clear()
            self.control.send(value)

    def send_or_stop(self):
        self.control.stop() if self.control.busy else self.send_entry()

    # --- closing and reopening -----------------------------------------
    def build_tray(self):
        self.tray = None
        self.explained = False
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(self)
        self.menu = QMenu()
        self.menu.addAction("Show pet", self.open_pet)
        self.menu.addAction("Settings", self.open_settings)
        self.menu.addSeparator()
        self.menu.addAction("Quit", self.shutdown_pet)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(
            lambda reason: reason == QSystemTrayIcon.ActivationReason.Trigger
            and self.toggle_pet())

    def show_tray_icon(self):
        if self.tray:
            self.tray.setIcon(portrait(self.pet.creature, self.pet.picture))
            self.tray.setToolTip(self.control.config.name)
            self.tray.show()

    def toggle_pet(self):
        self.close_pet() if self.pet.isVisible() else self.open_pet()

    def open_pet(self):
        self.control.touch()
        self.move(self.x, self.y)
        self.pet.show()
        self.pet.raise_()
        self.ticker.start()
        self.hop()

    def open_settings(self):
        self.open_pet()
        self.show_chat()
        if self.pages.currentIndex() == 0:
            self.toggle_settings()

    def close_pet(self):
        """Tuck the pet into the tray, where it can be reopened."""
        if not self.tray:
            self.shutdown_pet()
            return
        self.control.discard_recording()
        self.refresh()
        self.chat.hide()
        self.pet.hide()
        self.ticker.stop()
        if not self.explained:
            self.explained = True
            self.tray.showMessage(
                f"{self.control.config.name} is resting",
                "Click the icon by the clock to bring your pet back, or right-click it to quit.")

    def on_message(self):
        """Another copy was started, and passes on what it was asked to do."""
        socket = self.server.nextPendingConnection()
        socket.waitForReadyRead(1000)
        if bytes(socket.readAll()) == b"quit":
            self.shutdown_pet()
        else:
            self.open_pet()

    def listen(self):
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        QLocalServer.removeServer(channel())
        self.server.newConnection.connect(self.on_message)
        self.server.listen(channel())

    def shutdown_pet(self):
        if self.control.after_close and not self.pet.isVisible():
            RESTING.touch()
        if self.tray:
            self.tray.hide()
        self.control.close()
        QApplication.quit()


def channel():
    return f"wisp-desktop-pet-{getpass.getuser()}"


def tell_running_pet(message):
    socket = QLocalSocket()
    socket.connectToServer(channel())
    if socket.waitForConnected(1000):
        socket.write(message)
        socket.waitForBytesWritten(1000)
        socket.disconnectFromServer()


def portrait(creature, image):
    pixmap = QPixmap(PET_W, PET_H)
    pixmap.fill(Qt.GlobalColor.transparent)
    render(creature, image, pixmap)
    return QIcon(pixmap)


def style_sheet(palette):
    """The style in these colors, with a matching arrow and tick."""
    shades = theme.shades(palette)
    folder = STATE_DIR / "icons"
    folder.mkdir(parents=True, exist_ok=True)
    for name, fill, points in (("arrow", shades["text"], ((2, 8), (12, 18), (22, 8))),
                               ("check", shades["on_accent"], ((5, 12), (10, 17), (19, 7)))):
        picture = QPixmap(24, 24)
        picture.fill(Qt.GlobalColor.transparent)
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath(QPointF(*points[0]))
        for point in points[1:]:
            path.lineTo(*point)
        if name == "arrow":
            painter.fillPath(path, QColor(fill))
        else:
            painter.strokePath(path, QPen(QColor(fill), 3.2))
        painter.end()
        # Qt remembers pictures by name, so each color needs its own.
        file = folder / f"{name}-{fill[1:]}.png"
        picture.save(str(file))
    css = STYLE.replace("ICONS/arrow", f"{folder.as_posix()}/arrow-{shades['text'][1:]}")
    css = css.replace("ICONS/check", f"{folder.as_posix()}/check-{shades['on_accent'][1:]}")
    return theme.fill(css, palette)


def load_style(app):
    """Look the same on every version of Windows, and the same as on Linux."""
    app.setStyle("Fusion")
    for font in ASSETS.glob("*.ttf"):
        QFontDatabase.addApplicationFont(str(font))


def smoke_test(pet, app):
    """Used by the build: exercise the parts packaging tends to break."""
    import faster_whisper
    import keyring
    import sounddevice
    assets = os.path.join(os.path.dirname(faster_whisper.__file__), "assets")
    if not os.listdir(assets):
        raise RuntimeError("the voice activity model is missing")
    print("keyring:", keyring.get_keyring(), "audio devices:", len(sounddevice.query_devices()))
    pet.show_chat()
    pet.toggle_settings()
    for pet_id in BUILT_IN:
        pet.control.config["pet"] = pet_id
        pet.show_pet()
        pet.pet.grab()
    if pet.tray:
        pet.close_pet()
        pet.open_pet()
    if "JetBrains Mono" not in QFontDatabase.families():
        raise RuntimeError("the font is missing")
    print("tray:", bool(pet.tray))
    QTimer.singleShot(1500, app.quit)


def main(argv):
    app = QApplication(argv)
    app.setQuitOnLastWindowClosed(False)
    load_style(app)
    app.setApplicationDisplayName("Wisp")
    app.setWindowIcon(portrait(Creature(), None))
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(STATE_DIR / "wisp.lock"))
    if "--quit" in argv:  # used by the installer, before replacing files
        if not lock.tryLock(100):
            tell_running_pet(b"quit")
            lock.tryLock(5000)
        return 0
    if "--update" in argv:  # update without opening the pet first
        try:
            release = updates.check()
            if release:
                updates.install(release)()
        except updates.UpdateError as err:
            print(err)
            return 1
        return 0
    # After an update, the previous version may still be closing.
    if not lock.tryLock(15000 if "--updated" in argv else 100):
        tell_running_pet(b"show")  # already running, perhaps tucked away
        return 0
    updates.tidy()
    pet = Pet()
    pet.listen()
    if "--smoke-test" in argv:
        smoke_test(pet, app)
    code = app.exec()
    if pet.control.after_close:
        lock.unlock()
        pet.control.after_close()
    return code
