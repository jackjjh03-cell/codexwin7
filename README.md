# Project File Assistant

A desktop project assistant designed for Windows 7 SP1. Open a project folder, ask a question or describe a task, then review file edits, new files, and proposed build or test commands. Approved work runs on your PC. The client checks for intervening file changes before saving and can undo your last save during the open conversation.

The client uses the documented **Sign in with ChatGPT** flow and the Responses API. Your selected model runs on OpenAI's servers. The client communicates directly with OpenAI, uses eligible ChatGPT plan usage or credits, and has no independent subscription. It runs independently of Codex **Connect computer**. The supported local actions are editing and creating UTF-8 text files and running approved executable commands. Windows desktop automation is outside this version's capabilities.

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
2. Choose **Project folder…**. Use **Select files…** to choose specific UTF-8 files. If you don't know which files matter, enable **Share project filenames for discovery** and send your task. The client scans a bounded list of relative filenames locally, skipping hidden entries, common dependency folders, and many binary formats.
3. If the model requests additional files, use **Review requested files** to approve the list. Then choose **Send request** to share their contents. You can replace the selection with **Select files…**. A request includes the task, recent conversation text, the full contents of selected files, and a filename list when enabled. It supports up to 16 selected files, 96 KiB per file, and 256 KiB of file data total.
4. Review the diff for each proposed file. The diff displays line endings and control characters as escapes such as `\r\n`. Choose **Apply selected edit** and confirm to save that file. **Undo last save** restores the file if it has stayed unchanged since the save. Keep important projects in version control so you can restore earlier versions.
5. If the model proposes a test or build command, apply the relevant edits first. Choose **Review command** to inspect its executable, arguments, and working directory. The command runs with your account's permissions and can access files and the network as your account. The app captures output locally. Select **Include last command output in next request** only if you want to share it.
6. Use the conversation picker to resume a saved conversation, or choose **New** to separate tasks. The client keeps recent prompts, summaries, and local action notes in the local conversations database. Use **Delete** to remove the selected conversation from the app. Choose **Sign out** to end the session. Authentication tokens are kept in process memory. The app saves account registration metadata and conversations under `%LOCALAPPDATA%\ProjectFileAssistant`.

The first request is easiest to try on a copy of a small text file. For example, select `sample.txt` containing `draft`, then ask to replace `draft` with `ready` and review the diff.

## Developer checks

Run `python -m unittest -v` in the source directory. The tests use local fixtures and mocked OpenAI responses. They cover authorization and identity verification, filename-only discovery, request construction, local edits and undo, conversations, and command output. The Windows 7 graphical and browser sign-in flow needs a check on a Windows 7 machine.

[OpenAI sign-in documentation](https://developers.openai.com/siwc/token-sharing-open-source/sign-in) · [ChatGPT plan usage preview limits](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
