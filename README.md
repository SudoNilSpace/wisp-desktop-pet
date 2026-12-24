# Wisp

A small creature that lives on your desktop. Click it to type, or right-click it to
talk, and it answers using Claude, ChatGPT or DeepSeek.

This is an unofficial project. It isn't made or endorsed by Anthropic, OpenAI or DeepSeek.

## Install

**Windows:** download `Wisp.exe` from the Releases page and run it. The file isn't
code-signed, so Windows may show a SmartScreen warning.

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
| Middle-click | Close the pet |
| Drag | Move it |
| Drop a picture on it | Turn that picture into your pet |

On Linux, `claude-pet --toggle`, `--talk`, `--ask "text"`, `--summon` (show or close)
and `--quit` can be bound to shortcuts.

## Choose an AI

Click the gear in the chat, then pick one under **Talk to**:

| Option | What you need |
| --- | --- |
| Claude account | [Claude Code](https://code.claude.com/docs/en/setup), signed in |
| ChatGPT account | [Codex CLI](https://developers.openai.com/codex/cli), signed in with ChatGPT |
| OpenAI API key | A key from [platform.openai.com](https://platform.openai.com/api-keys) |
| DeepSeek API key | A key from [platform.deepseek.com](https://platform.deepseek.com/api_keys) |

API keys are billed by their provider, separately from any subscription.

## Privacy

- API keys are stored in the system keyring (Windows Credential Manager or Secret
  Service), not in a file.
- Speech is turned into text on your computer. Only the text is sent to the AI you chose.
- The speech model is downloaded from Hugging Face the first time you talk.

## Settings file

`~/.config/claude-pet/config.json` on Linux, `%APPDATA%\Wisp\config.json` on Windows.
It also holds `personality`, `drag_lag` and `whisper_model`. Restart after editing it.

## Development

```bash
python -m unittest discover -s tests -t .
```

`wisp/controller.py` holds the behaviour, `wisp/linux.py` the GTK windows and
`wisp/desktop.py` the Qt windows used on Windows. To build the exe on Windows:

```powershell
pip install -r requirements-windows.txt
python build_windows.py
```

Pushing a tag such as `v1.0.0` builds `Wisp.exe` and publishes it as a release.

## License

MIT
