# codexwin7

Project File Assistant is an independent desktop client for working in a local project folder on Windows 7 SP1. Sign in with your own eligible ChatGPT account, ask for a change, and review edits and test commands before they run on your PC.

## Start

1. Download and extract the [Windows ZIP](https://raw.githubusercontent.com/jackjjh03-cell/codexwin7/downloads/codexwin7-windows-v0.4.0.zip).
2. On Windows 7 SP1, install [Python 3.8.10](https://www.python.org/downloads/release/python-3810/). Choose the installer that matches Windows, 32-bit or 64-bit. Keep Python Launcher and Tcl/Tk enabled.
3. Double-click `Start.cmd`. On first launch it sets up a private environment using the libraries included in the release ZIP. A Git checkout downloads those libraries through pip.
4. Click **Continue with ChatGPT** and finish the sign-in prompt in your browser. The app uses your eligible ChatGPT plan or credits.

## Work in a project

- Open a project folder and select the UTF-8 files you want to share. Enable **Share project filenames for discovery** if you want the assistant to ask for specific files first.
- Review each diff before applying it. **Undo last save** restores the previous file contents if the saved file hasn't changed.
- Review the exact command before running a build or test. It runs with your Windows account's permissions. Command output stays on your PC unless you include it in a request.
- Use **Project changes** to view Git status, staged changes, or unstaged changes. Git must already be installed and available on PATH.

## Chat history

Your conversations in this app are saved on this PC by account and project. Search by title in the sidebar, or use **Load earlier messages** to read more of a conversation.

To bring in past ChatGPT chats, [export your ChatGPT data](https://help.openai.com/en/articles/7260999-how-do-i-export-my-chatgpt-history-and-data). Open a project, select **Import ChatGPT history…**, choose the ZIP or the conversation JSON file, and pick chats to import. The app imports text from the active branch of each selected chat. An imported chat's messages stay local unless you select **Include imported messages** when sending a request. ChatGPT account history does not sync automatically.

Model inference runs on OpenAI's servers. Selected file contents, prompts, and recent conversation context are sent to the API. This app works independently of Codex **Connect computer**.

Run the tests with `python -m unittest -v` in an environment with `requirements.txt` installed. They cover the browser callback, signature verification, request handling, and local project work. Live sign-in on Windows 7 still needs an on-device check.
