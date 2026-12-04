# codexwin7

Project File Assistant is an independent desktop client for working in a local project folder on Windows 7 SP1. Sign in with your own eligible ChatGPT account, ask for a change, and review edits and test commands before they run on your PC.

## Start

1. Download and extract the [Windows ZIP](https://raw.githubusercontent.com/jackjjh03-cell/codexwin7/downloads/codexwin7-windows-v0.13.0.zip).
2. On Windows 7 SP1, install [Python 3.8.10](https://www.python.org/downloads/release/python-3810/). Choose the installer that matches Windows, 32-bit or 64-bit. Keep Python Launcher and Tcl/Tk enabled.
3. Double-click `Start.cmd`. On first launch it sets up a private environment using the libraries included in the release ZIP. A Git checkout downloads those libraries through pip.
4. Click **Continue with ChatGPT** and finish the sign-in prompt in your browser. The app uses your eligible ChatGPT plan or credits.

Use **Tools → Check setup** to see the Windows, Python, and Tk versions and check whether this PC can reach OpenAI over HTTPS. To verify the setup on Windows 7 SP1, try signing in, sending a message, and reviewing an edit to a disposable file. Then check **Output** with a sample command and try opening the Windows administrator prompt if you need elevated programs.

## General chat

Use **General chat** in the sidebar for questions, writing, or help with an attachment without opening a folder. **Attach files** accepts UTF-8 text, PDFs, PNGs, JPEGs, and WebP images. Under **Context**, **Search the web** enables web search when your model and account support it. General chats have their own local history.

Replies appear as they arrive. **Stop reply** keeps any text already received. When no answer has arrived, the prompt stays available to resend. Unsent text is saved locally by chat, including a new chat you haven't sent yet.

Choose **Tools → Dark mode** to switch the desktop theme. The **Thinking** menu offers the selected model's supported levels, including Standard, Extended, and Extra High when available. **Auto** uses the model's default. Theme and thinking preferences are saved on this PC.

The ChatGPT sign-in API supports a subset of ChatGPT features. Voice, image generation, and built-in computer use are outside this release.

## GitHub and web research

- Open **Tools → Connect GitHub**, enter `owner/repository` or the repository URL, then ask about it in **General chat**. The assistant can read directories and text files on the default branch, and look up recent issues or pull requests. Code search and private repositories require a GitHub token. For a private repository, create a fine-grained token for the selected repository with **Contents**, **Issues**, and **Pull requests** read access as needed. The client sends the token only to GitHub and keeps it in memory. Enable **Context → Use GitHub repository** again to use the same repository in another chat. [GitHub token setup](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens)
- Select **Research** in General chat and ask a question that needs several sources. The client uses web search with research instructions and shows a report with clickable citations. With Thinking set to **Auto**, Research uses **Extra High** when supported by the selected model. Your account and model must support web search.
- **Tools → Open ChatGPT in browser** opens the official site for your installed apps and official Deep Research. The desktop client uses its own repository connection and web research. Choose GitHub or web search for each request. [Sign-in API limits](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)

## Work in a project

- Open a project folder and choose **New chat**. Use **Attach files** to select UTF-8 files. Under **Context**, enable **Share project filenames** if you want the assistant to ask for specific files first.
- Press **Enter** to send or **Shift+Enter** for a new line. **Review** shows pending changes. Clicking **Apply edit** or **Move file** in the preview approves that change directly. **Undo last save** restores the previous contents if the saved file hasn't changed.
- Review the exact command before running a build or test. It runs with your Windows account's permissions. **Output** shows it running and lets you select **Stop command**. Output stays on your PC unless you include it in a request.
- Use **Tools → Search project** to find filenames and matching lines in UTF-8 files. Results stay local. Select the matching files you want to attach.
- Use **Tools → Project changes (Git)** to see Git status and diffs. Git must already be installed and available on PATH.

## Local plugins

Use **Tools → Local plugins → Install JSON** and select `examples/python-tests.json` to add the bundled Python test command. Select a plugin and choose **Stage for review**, or ask the assistant to use it in a project chat. **Review plugin** shows the executable, arguments, and working folder before approval. A local manifest supplies `id`, `name`, `description`, and a `command` array containing the executable name and fixed arguments. Project requests share the installed plugin IDs, names, and descriptions with the model. The sign-in API does not expose your ChatGPT apps or connectors. [Sign-in API limits](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)

## Run a project task

1. Open the project folder, enable **Project task**, and describe the goal. Task mode enables filename discovery. You can turn it off under **Context** before sending.
2. Open **Review** to approve requested file contents, individual edits, and local commands. The client continues after you resolve the proposed actions and keeps the original goal in context.
3. A successful command shares its exit status with the next step. If a command fails, inspect its output and select **Continue task**. Use **Context** to include the output only if you want to share it.

Select **Stop task** to stop follow-ups. A command you already approved can finish. A task runs in the current conversation. File edits and commands run on your computer, with ChatGPT providing the model online.

Reopen the same conversation to restore pending reviews and continue the task. Commands are never restarted automatically. The app checks interrupted file actions against the files on disk. **Undo last save** and **Undo last move** are saved locally with the conversation and can be used again to step back through earlier changes. Undo preserves any newer changes by refusing to replace a file that no longer matches the recorded result.

## Organize files

1. Open the folder you want to organize and choose **Tools → Organize files**.
2. Give it an instruction such as “Put PDFs in Documents and photos in Pictures.” The app sends relative filenames to ChatGPT and moves the files locally. File contents stay on your PC.
3. Open **Review** to check each source and destination. Move or skip individual files, or use **Review all moves** for a batch. The app creates subfolders as needed and refuses to overwrite existing files.

Use **Undo last move** in the same chat to restore the last approved move or batch. A file that changed after its preview or moved after its last approval needs a fresh review.

## Windows desktop tools

Under **Tools**, you can open the project in Explorer or choose a local file or application to open. **Run a program as administrator** lets you select a Windows executable and hands the request to Windows. You respond to the UAC prompt yourself. The assistant applies changes, runs commands, and requests elevation only through the relevant controls.

## Chat history

Your conversations in this app are saved on this PC by account and project. **Search all chats** or **Ctrl+F** finds titles and message text locally. Open a result to jump to the match, even in older messages or saved chats whose project folder is unavailable. Use **Latest messages** to return to the newest part of the conversation. **Chat options → Pin chat** keeps a conversation near the top of its workspace sidebar.

**Chat options** can copy the last reply or export the full transcript as Markdown or plain text. Exports contain messages and local action notes. They exclude unsent drafts and the contents of attached files.

The sign-in API does not expose current or past conversations from ChatGPT. To bring over past conversations, open **Chat options → How to export ChatGPT history**, request a data export, then choose **Import ChatGPT history** in General chat or a project. Select the ZIP or a conversation JSON file. The app imports text from the active branch of each selected chat. Imported messages stay local unless you choose to include them under **Context**. [ChatGPT export instructions](https://help.openai.com/en/articles/7260999-how-do-i-export-my-chatgpt-history-and-data)

Model inference runs on OpenAI's servers. Selected file contents, prompts, and recent conversation context are sent to the API. This app works independently of Codex **Connect computer**.

Run the tests with `python -m unittest -v` in an environment with `requirements.txt` installed. They cover the browser callback, signature verification, request handling, and local project work. Live sign-in on Windows 7 still needs an on-device check.
