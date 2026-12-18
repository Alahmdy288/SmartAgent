# SmartAgent for Windows

Local-first AI workspace for software development, with an Arabic right-to-left web interface and local Ollama integration.

[العربية — دليل التثبيت والاستخدام](README_AR.md) · [Update guide (Arabic)](README_UPDATE_FIX_AR.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## What it does

- Chat with a locally installed Ollama model and manage separate project conversations.
- Import project files and review code; inspect evidence and approve intended edits.
- Organize staged workflows, project files, skills and agent roles.
- Optionally prepare local speech recognition with Whisper.
- Build a Windows executable and installer using the included build recipes.

SmartAgent is intended for a trusted, local development environment, not a public multi-user web server. Tool approval does not sandbox processes. Use trusted projects and test data first.

## Quick start

1. Install Python 3.11 or 3.12 and Ollama on Windows 10/11 x64.
2. Install an Ollama model that supports structured tool calls, and keep its service running locally.
3. Run `install.bat` from the source directory, then `run.bat`.
4. Open the browser window launched by SmartAgent, select the actual installed model and a test workspace.

See [the Arabic guide](README_AR.md) for voice setup, offline dependencies, updates, backups and building a Windows executable.

## Tests

```powershell
python -m unittest discover -s tests -q
node --test tests/test_ui_regression_node.js
python update_safe.py --verify-manifest
```

The test suite covers local HTTP, session handling, agent tools, workspace files, update integrity, voice compatibility and UI regressions. Mocked tests are not equivalent to a real Windows/Ollama/Whisper integration test.

## Release status

Source version 1.0.0; Windows EXE, installer, microphone and actual Ollama integration still require device testing. The included preview is from an earlier version and is not current verification evidence.

## License

This project is released under the [MIT License](LICENSE). Third-party dependencies retain their respective licenses.
