# Wisp

A small creature that lives on your desktop. Click it to type, or right-click it to
talk, and it answers using Claude, ChatGPT, DeepSeek or a model on your own computer.

This is an unofficial project. It isn't made or endorsed by Anthropic, OpenAI or DeepSeek.

## Install

**Windows:** download `WispSetup.exe` from the
[Releases page](https://github.com/SudoNilSpace/wisp-desktop-pet/releases/latest) and run
it. Wisp is then in the Start menu, where you can also pin it to the taskbar. `Wisp.exe`
is the same app as a single file that needs no installing. Neither is code-signed, so
Windows may show a SmartScreen warning.

**Linux:** needs Wayland with layer-shell support (Hyprland, Sway, KDE Plasma), GTK 4,
gtk4-layer-shell, PyGObject, libsecret, PipeWire and
[uv](https://docs.astral.sh/uv/). On Arch:

```bash
sudo pacman -S gtk4 gtk4-layer-shell python-gobject libsecret pipewire uv
./install.sh
claude-pet
```

## Use

| Action | Result |
| --- | --- |
| Click | Open or close the chat |
| Right-click | Start talking; right-click again to send |
| Middle-click | Close the pet (on Windows it goes to the tray, by the clock) |
| Drag | Move it |
| Drop a picture on it | Save that picture as a new pet |

On Linux, `claude-pet --toggle`, `--talk`, `--ask "text"`, `--summon` (show or close)
and `--quit` can be bound to shortcuts.

On Windows, bring a closed pet back from the tray icon, the Start menu or the taskbar.
To stop it completely, right-click the tray icon and choose Quit.

## Pets

Wisp, Moss, Luma and Bramble are built in, and you can add as many of your own as you
like. Click the gear in the chat to switch between them, rename them, edit their
personality or make a new one from a picture. Each pet keeps its own name and
personality, and switching starts a new conversation.

## Colors

Under **Colors** in Settings, pick a palette based on one of the built-in pets, have it
follow whichever pet you're using (including one made from your own picture), or change each color yourself. Text is adjusted if your
colors would make it hard to read.

## Choose an AI

Click the gear in the chat, then pick one under **Talk to**:

| Option | What you need |
| --- | --- |
| Claude account | [Claude Code](https://code.claude.com/docs/en/setup), signed in |
| ChatGPT account | [Codex CLI](https://github.com/openai/codex#quickstart), signed in with ChatGPT |
| OpenAI API key | A key from [platform.openai.com](https://platform.openai.com/api-keys) |
| DeepSeek API key | A key from [platform.deepseek.com](https://platform.deepseek.com/api_keys) |
| Local model | [Ollama](https://ollama.com/download), [LM Studio](https://lmstudio.ai) or any server with an OpenAI-style API |
| Other service | A key from OpenRouter, OrcaRouter, Google Gemini, Groq or Mistral, or the address of any other OpenAI-style API |

If Wisp can't find Claude Code or Codex after you install it, press **Check again**, or
**Find it…** to point to the file yourself.

For a local model, start Ollama or LM Studio's server and Wisp finds it by itself. For
anything else, type its address, such as `192.168.1.20:8000`, and press **Connect**.

API keys are billed by their provider, separately from any subscription.

## Privacy

- API keys are stored in the system keyring (Windows Credential Manager or Secret
  Service), not in a file.
- Speech is turned into text on your computer. Only the text is sent to the AI you chose,
  and with a local model it goes no further than that server.
- The speech model is downloaded from Hugging Face the first time you talk.

- Wisp asks GitHub for the latest version a few times a day. Set `check_updates` to
  `false` in the settings file to stop that.

## Updates

Wisp tells you when a new version is ready; press **Update** in Settings to install it.
Tick **Auto-update while I'm away** to have it done for you. Every download is
checked against the checksum GitHub publishes. On Linux, updating runs `git pull`.

## Settings file

`~/.config/claude-pet/config.json` on Linux, `%APPDATA%\Wisp\config.json` on Windows.
It also holds `drag_lag` and `whisper_model`. Restart after editing it.

## Development

```bash
python -m unittest discover -s tests -t .
```

`wisp/controller.py` holds the behaviour, `wisp/linux.py` the GTK windows and
`wisp/desktop.py` the Qt windows used on Windows. To build the exe on Windows:

```powershell
pip install -r requirements-windows.txt
python build_windows.py            # dist\Wisp.exe
python build_windows.py --folder   # then run Inno Setup on installer.iss
```

To release, set the version in `wisp/__init__.py` and push a matching tag, such as
`v1.1.0`. GitHub builds both downloads, tests them and publishes the release.

## License

MIT
