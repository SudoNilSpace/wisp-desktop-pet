"""The pet's windows on Windows, using Qt. Also runs on Linux for testing."""
import os
import sys

from PySide6.QtCore import QLockFile, QObject, QPoint, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QCursor, QDesktopServices, QIcon, QImage, QImageReader,
                           QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
                               QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from .config import STATE_DIR, WINDOWS, load_position, save_position
from .controller import Controller, Follower
from .creature import PET_H, PET_W, Creature
from .imaging import MAX_SIZE
from .providers import PROVIDERS

CHAT_W, CHAT_H = 380, 470
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

STYLE = """
#panel { background: #121212; border: 1px solid #2e2e2e; border-radius: 4px; }
QWidget { color: #ececec; font-size: 13px; }
QScrollArea, #page { background: transparent; border: none; }
#title { color: #ff8a3d; font-weight: 700; }
#status { color: #9a9a9a; font-size: 11px; }
QLabel[kind] { padding: 8px 12px; border-radius: 2px; }
QLabel[kind="user"] { background: #f07f35; color: #161616; }
QLabel[kind="pet"] { background: #212121; }
QLabel[kind="error"] { background: #4a1a1a; }
QLineEdit, QComboBox { background: #1c1c1c; border: 1px solid #2e2e2e;
  border-radius: 2px; padding: 6px; selection-background-color: #f07f35; }
QLineEdit:focus, QComboBox:focus { border-color: #f07f35; }
QComboBox QAbstractItemView { background: #1c1c1c; selection-background-color: #333333; }
QPushButton { background: #212121; border: none; border-radius: 2px; padding: 6px 10px; }
QPushButton:hover { background: #333333; }
QPushButton:disabled { color: #777777; }
QPushButton#send { background: #f07f35; color: #161616; }
QPushButton#send:hover { background: #ff9a57; }
QPushButton[recording="true"] { background: #b3261e; }
QScrollBar:vertical { background: transparent; width: 8px; }
QScrollBar::handle:vertical { background: #333333; min-height: 24px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QToolTip { background: #1c1c1c; color: #ececec; border: 1px solid #2e2e2e; }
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

    def set_image(self, path):
        """Show a picture ("" for Wisp). Returns a problem to report, or None."""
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
            self.app.shutdown_pet()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.app.use_picture(event.mimeData().urls()[0].toLocalFile())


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


class Settings(QWidget):
    """The page behind the gear button."""

    def __init__(self, app):
        super().__init__()
        self.setObjectName("page")
        self.app, self.control = app, app.control
        self.ids = list(PROVIDERS)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        layout.addWidget(text("Talk to", "title"))
        self.provider = QComboBox()
        self.provider.addItems([p.label for p in PROVIDERS.values()])
        self.provider.activated.connect(self.on_provider)
        layout.addWidget(self.provider)
        self.key = QLineEdit(placeholderText="Paste your API key")
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.returnPressed.connect(self.save_key)
        self.save = button("Save", "Check and save this key", self.save_key)
        layout.addLayout(row(self.key, self.save))
        self.account = text()
        self.sign_in = button("Sign in", "Opens your browser", self.on_sign_in)
        self.link = button("", "Opens your browser", self.open_link)
        account = row(self.account, self.sign_in, self.link)
        account.setStretch(0, 1)
        layout.addLayout(account)

        layout.addWidget(text("Model", "title"))
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.lineEdit().setPlaceholderText("Default model")
        self.model.editTextChanged.connect(self.control.choose_model)
        layout.addWidget(self.model)

        layout.addWidget(text("Pet", "title"))
        self.name = QLineEdit(placeholderText="Name")
        self.name.textEdited.connect(self.on_name)
        layout.addWidget(self.name)
        choose = button("Choose picture…", "Or drop a picture on the pet", self.choose)
        choose.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout.addLayout(row(
            choose, button("Use Wisp", "Go back to the built-in pet", app.use_wisp)))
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
        layout.addStretch()

    def load(self):
        """Show the current settings and check the login."""
        provider = self.control.provider
        self.provider.setCurrentIndex(self.ids.index(provider.id))
        self.show_models([])
        self.name.setText(self.control.config["name"])
        self.key.clear()
        self.note.clear()
        self.key.setVisible(provider.uses_key)
        self.save.setVisible(provider.uses_key)
        self.sign_in.hide()
        self.link.setText("Get a key" if provider.uses_key else "Install")
        self.link.setVisible(provider.uses_key)
        self.account.setText("Checking…")
        self.control.check_account(self.on_account(provider))

    def on_account(self, provider):
        def show(result, error):
            if self.control.provider is not provider:
                return  # another AI was picked meanwhile
            ready, message, models = result or (False, error, [])
            self.account.setText(message)
            if not provider.uses_key:
                installed = provider.find() is not None
                self.sign_in.setVisible(installed and not ready)
                self.sign_in.setEnabled(True)
                self.link.setVisible(not installed)
            elif ready:
                self.key.clear()
            self.show_models(models)
        return show

    def show_models(self, models):
        self.model.blockSignals(True)
        self.model.clear()
        self.model.addItems(models)
        self.model.setEditText(self.control.provider.model)
        self.model.blockSignals(False)

    def on_provider(self, index):
        self.control.choose_provider(self.ids[index])
        self.load()

    def save_key(self):
        key = self.key.text().strip()
        if key:
            self.account.setText("Checking the key…")
            self.control.save_key(key, self.on_account(self.control.provider))

    def on_sign_in(self):
        self.sign_in.setEnabled(False)
        self.account.setText("Finish signing in in your browser…")
        self.control.sign_in(self.on_account(self.control.provider))

    def open_link(self):
        QDesktopServices.openUrl(QUrl(self.control.provider.link))

    def on_name(self, name):
        self.control.rename(name)
        self.app.title.setText(self.control.config["name"])

    def choose(self):
        patterns = " ".join(f"*.{bytes(f).decode()}" for f in QImageReader.supportedImageFormats())
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose a picture for your pet", "", f"Pictures ({patterns})")
        if path:
            self.app.use_picture(path)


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
        self.build_chat()
        area = QApplication.primaryScreen().availableGeometry()
        self.move(*(load_position()
                    or (area.right() - PET_W - 40, area.bottom() - PET_H)))
        self.pet.show()
        problems = [p for p in (config.problem, self.pet.set_image(config["image"])) if p]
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

    def build_chat(self):
        self.chat = Overlay(CHAT_W, CHAT_H)
        self.chat.setStyleSheet(STYLE)
        self.chat.keyPressEvent = lambda event: (
            self.hide_chat() if event.key() == Qt.Key.Key_Escape else None)
        outer = QVBoxLayout(self.chat)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(objectName="panel")
        outer.addWidget(panel)
        inner = QVBoxLayout(panel)
        inner.setContentsMargins(12, 12, 12, 12)

        self.title = text(self.control.config["name"], "title")
        self.status = text()
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(self.title)
        titles.addWidget(self.status)
        self.gear = button("⚙", "Settings", self.toggle_settings)
        header = row(button("New", "Start a new conversation", self.control.new_chat),
                     self.gear, button("Quit", "Send the pet home", self.shutdown_pet),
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
        label.setFixedWidth(min(widest + 40, CHAT_W - 70))
        label.setText(value)
        label.setProperty("kind", kind)
        label.style().unpolish(label)
        label.style().polish(label)

    def clear_bubbles(self):
        while self.bubbles.count() > 1:
            self.bubbles.takeAt(0).widget().deleteLater()

    def set_draft(self, value):
        self.entry.setText(value)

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
        self.status.setText(status)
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
    def use_picture(self, path):
        try:
            if not path:
                raise ValueError("it isn't a file on this computer")
            self.control.use_picture(path, self.settings.cutout.isChecked())
            problem = self.pet.set_image(self.control.config["image"])
        except (OSError, ValueError) as err:
            problem = f"I couldn't use that picture: {err}"
        self.settings.note.setText(problem or "Here's the new me!")
        if problem and self.pages.currentIndex() == 0:
            self.show_chat()
            self.add_bubble(problem, "error")
        self.hop()

    def use_wisp(self):
        self.control.use_wisp()
        self.pet.set_image("")
        self.hop()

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

    def shutdown_pet(self):
        self.control.close()
        QApplication.quit()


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
    QTimer.singleShot(1500, app.quit)


def main(argv):
    app = QApplication(argv)
    app.setQuitOnLastWindowClosed(False)
    icon = QPixmap(PET_W, PET_H)
    icon.fill(Qt.GlobalColor.transparent)
    render(Creature(), None, icon)
    app.setWindowIcon(QIcon(icon))
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(STATE_DIR / "wisp.lock"))
    if not lock.tryLock(100):
        return 0  # already running
    pet = Pet()
    if "--smoke-test" in argv:
        smoke_test(pet, app)
    return app.exec()
