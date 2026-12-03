# Project File Assistant

A desktop client designed for Windows 7 SP1. Choose a project folder and the UTF-8 text files you want to share, describe the change, and review a diff. The client saves each edit on your PC when you approve it. If the file has changed since the proposal was made, request a fresh proposal before applying it.

The client uses the documented **Sign in with ChatGPT** flow and the Responses API. Your selected model runs on OpenAI's servers. The client communicates directly with OpenAI, uses eligible ChatGPT plan usage or credits, and has no independent subscription. It runs separately from Codex **Connect computer** and starts a new request for each task. It currently edits existing text files. Shell commands, desktop-app control, and file creation and deletion are outside this version's capabilities.

## Install on Windows 7 SP1

1. Extract the project ZIP to a folder you can write to.
2. Install [Python 3.8.10 for Windows](https://www.python.org/downloads/release/python-3810/). Choose the x86 or x86-64 installer for your Windows installation. Keep the installer's Tcl/Tk and Python Launcher options enabled. Python 3.8 has reached end of life. This release is targeted because its Windows installer supports Windows 7.
3. Open Command Prompt in the extracted folder and run:

   ```bat
   py -3.8 -m pip install --only-binary=:all: -r requirements.txt
   ```

4. Double-click `Start.cmd`, or run `py -3.8 app.py` in Command Prompt.

You also need a browser on the PC that can open OpenAI's sign-in page and finish your account's authentication, plus working HTTPS and an eligible ChatGPT account or workspace. Compatibility with your browser, TLS configuration and ChatGPT sign-in needs to be verified on your PC.

## Use

1. Select **Continue with ChatGPT** and finish sign-in in your browser. Returning accounts appear in the account list. **Manage usage** opens ChatGPT's usage settings.
2. Choose **Project folder…**, then **Select files…**. Pick only files you intend to share. The app sends their full contents and your prompt when you click **Request edit**. Each request supports up to 16 files, 96 KiB per file, and 256 KiB total.
3. Review the summary and the diff for each proposed file. The diff displays line endings and control characters as escapes such as `\r\n`. Choose **Apply selected edit** and confirm to save that file. Keep important projects in version control so you can restore earlier versions.
4. Choose **Sign out** to end the session. Authentication tokens are kept in process memory. The app saves account registration metadata under `%LOCALAPPDATA%\ProjectFileAssistant` so it can reuse an account registration next time.

The first request is easiest to try on a copy of a small text file. For example, select `sample.txt` containing `draft`, then ask to replace `draft` with `ready` and review the diff.

## Developer checks

Run `python -m unittest -v` in the source directory. The tests use local fixtures and mocked OpenAI responses. They exercise authorization callbacks and identity verification, the model request, and handling of local edits. The Windows 7 graphical and browser sign-in flow needs a check on a Windows 7 machine.

[OpenAI sign-in documentation](https://developers.openai.com/siwc/token-sharing-open-source/sign-in) · [ChatGPT plan usage preview limits](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
