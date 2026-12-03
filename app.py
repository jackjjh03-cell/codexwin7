"""Windows 7-compatible Tk desktop interface."""

import json
import queue
import sqlite3
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText

import commands
import project
import service
from conversations import Conversations
from settings import Settings


class App:
    def __init__(self, window):
        self.window = window
        self.settings = Settings()
        self.conversations = Conversations(self.settings.directory)
        self.project_folder = None
        self.files = []
        self.snapshots = {}
        self.edits = {}
        self.suggested = []
        self.suggested_command = None
        self.command_output = ""
        self.last_save = None
        self.threads = {}
        self.share_index = tk.BooleanVar(value=False)
        self.share_output = tk.BooleanVar(value=False)
        self.session = None
        self.accounts = {}
        self.model_ids = {}
        self.results = queue.Queue()
        self.cancelled = threading.Event()
        self.busy = False
        self.signing_in = False

        window.title(service.APP_NAME)
        window.geometry("900x750")
        window.minsize(690, 630)
        panel = ttk.Frame(window, padding=14)
        panel.pack(fill="both", expand=True)

        account_row = ttk.Frame(panel)
        account_row.pack(fill="x")
        self.account = ttk.Combobox(account_row, state="readonly", width=33)
        self.account.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.connect = ttk.Button(account_row, text="Continue with ChatGPT", command=self.login)
        self.connect.pack(side="left", padx=(0, 6))
        self.disconnect = ttk.Button(account_row, text="Sign out", command=self.logout)
        self.disconnect.pack(side="left")
        self.cancel = ttk.Button(account_row, text="Cancel", command=self.cancelled.set)
        self.cancel.pack(side="left", padx=(6, 0))

        model_row = ttk.Frame(panel)
        model_row.pack(fill="x", pady=(7, 14))
        self.plan_text = tk.StringVar(value="Sign in to use your ChatGPT plan")
        ttk.Label(model_row, textvariable=self.plan_text).pack(side="left")
        ttk.Button(model_row, text="Manage usage", command=lambda: webbrowser.open(
            "https://chatgpt.com/settings/usage"
        )).pack(side="right")
        self.model = ttk.Combobox(model_row, state="readonly", width=36)
        self.model.pack(side="right", padx=6)
        ttk.Label(model_row, text="Model").pack(side="right")

        folder_row = ttk.Frame(panel)
        folder_row.pack(fill="x")
        self.folder_button = ttk.Button(folder_row, text="Project folder…", command=self.choose_folder)
        self.folder_button.pack(side="left")
        self.folder_text = tk.StringVar(value="No project folder selected")
        ttk.Label(folder_row, textvariable=self.folder_text).pack(side="left", padx=8)

        thread_row = ttk.Frame(panel)
        thread_row.pack(fill="x", pady=(5, 0))
        ttk.Label(thread_row, text="Conversation").pack(side="left", padx=(0, 6))
        self.thread_picker = ttk.Combobox(thread_row, state="readonly")
        self.thread_picker.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.thread_picker.bind("<<ComboboxSelected>>", self.switch_thread)
        self.new_thread_button = ttk.Button(thread_row, text="New", command=self.new_thread)
        self.new_thread_button.pack(side="left", padx=(0, 6))
        self.delete_thread_button = ttk.Button(thread_row, text="Delete", command=self.delete_thread)
        self.delete_thread_button.pack(side="left")

        file_row = ttk.Frame(panel)
        file_row.pack(fill="x", pady=(5, 3))
        self.file_button = ttk.Button(file_row, text="Select files…", command=self.choose_files)
        self.file_button.pack(side="left")
        self.file_text = tk.StringVar(value="Only selected UTF-8 files are sent with your request")
        ttk.Label(file_row, textvariable=self.file_text, wraplength=550, justify="left").pack(
            side="left", padx=8
        )
        options = ttk.Frame(panel)
        options.pack(fill="x", pady=(0, 8))
        self.index_box = ttk.Checkbutton(options, text="Share project filenames for discovery",
                                         variable=self.share_index)
        self.index_box.pack(side="left")
        self.output_box = ttk.Checkbutton(options, text="Include last command output in next request",
                                          variable=self.share_output)
        self.output_box.pack(side="left", padx=8)

        ttk.Label(panel, text="What should change?").pack(anchor="w")
        self.prompt = ScrolledText(panel, height=4, wrap="word", undo=True)
        self.prompt.pack(fill="x", pady=(3, 7))
        self.submit = ttk.Button(panel, text="Send request", command=self.submit_edit)
        self.submit.pack(anchor="w")

        self.tabs = ttk.Notebook(panel)
        self.tabs.pack(fill="both", expand=True, pady=(9, 0))
        conversation = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(conversation, text="Conversation")
        self.transcript = ScrolledText(conversation, height=8, wrap="word", state="disabled")
        self.transcript.pack(fill="both", expand=True)
        self.review = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(self.review, text="Review")
        self.summary = tk.StringVar(value="Proposed edits will appear here")
        ttk.Label(self.review, textvariable=self.summary, wraplength=650, justify="left").pack(anchor="w")
        review_row = ttk.Frame(self.review)
        review_row.pack(fill="x", pady=(5, 5))
        self.edit_picker = ttk.Combobox(review_row, state="readonly")
        self.edit_picker.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.edit_picker.bind("<<ComboboxSelected>>", self.show_diff)
        self.apply = ttk.Button(review_row, text="Apply selected edit", command=self.apply_selected)
        self.apply.pack(side="left")
        self.undo = ttk.Button(review_row, text="Undo last save", command=self.undo_save)
        self.undo.pack(side="left", padx=(6, 0))
        actions = ttk.Frame(self.review)
        actions.pack(fill="x", pady=(0, 5))
        self.add_suggested = ttk.Button(actions, text="Review requested files", command=self.accept_suggested)
        self.add_suggested.pack(side="left", padx=(0, 6))
        self.run_command = ttk.Button(actions, text="Review command", command=self.approve_command)
        self.run_command.pack(side="left")
        self.diff = ScrolledText(self.review, wrap="none", height=8, state="disabled", font="TkFixedFont")
        self.diff.pack(fill="both", expand=True)
        self.diff.tag_configure("added", foreground="#176039")
        self.diff.tag_configure("removed", foreground="#9c2338")
        terminal = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(terminal, text="Command output")
        self.terminal = ScrolledText(terminal, height=8, wrap="word", state="disabled")
        self.terminal.pack(fill="both", expand=True)

        self.status = tk.StringVar(value="Ready")
        ttk.Label(panel, textvariable=self.status, wraplength=650).pack(fill="x", pady=(8, 0))
        self.load_accounts()
        self.update_controls()
        self.window.after(70, self.poll)

    def load_accounts(self, active=None):
        self.accounts = {"Add a ChatGPT account…": None}
        for account in self.settings.accounts():
            label = "{} [{}]".format(account.label, account.client_id)
            self.accounts[label] = account
        self.account["values"] = tuple(self.accounts)
        for label, entry in self.accounts.items():
            if entry and active and entry.client_id == active.client_id:
                self.account.set(label)
                break
        else:
            self.account.current(1 if len(self.accounts) == 2 else 0)

    def update_controls(self):
        signed_in = self.session is not None
        ready = signed_in and self.project_folder is not None and not self.busy
        combinations = [
            (self.account, not self.busy), (self.model, signed_in and not self.busy),
            (self.edit_picker, bool(self.edits) and not self.busy),
            (self.thread_picker, ready and bool(self.threads)),
        ]
        for widget, enabled in combinations:
            widget.configure(state="readonly" if enabled else "disabled")
        buttons = [
            (self.connect, not self.busy),
            (self.disconnect, signed_in and not self.busy),
            (self.cancel, self.signing_in),
            (self.folder_button, not self.busy),
            (self.file_button, self.project_folder is not None and not self.busy),
            (self.submit, ready),
            (self.apply, bool(self.edits) and signed_in and not self.busy),
            (self.undo, ready and self.last_save is not None),
            (self.new_thread_button, ready),
            (self.delete_thread_button, ready and self.active_thread() is not None),
            (self.index_box, ready),
            (self.output_box, ready and bool(self.command_output)),
            (self.add_suggested, ready and bool(self.suggested)),
            (self.run_command, ready and self.suggested_command is not None and not self.edits),
        ]
        for widget, enabled in buttons:
            widget.state(["!disabled"] if enabled else ["disabled"])

    def work(self, label, operation, finish):
        self.busy = True
        self.status.set(label)
        self.update_controls()

        def run():
            try:
                self.results.put((finish, operation(), None))
            except Exception as error:
                self.results.put((finish, None, error))

        threading.Thread(target=run, daemon=True).start()

    def poll(self):
        try:
            finish, result, error = self.results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.busy = self.signing_in = False
            try:
                if error:
                    raise error
                finish(result)
            except service.SessionExpired as expired:
                self.status.set(str(expired))
            except (service.ServiceError, OSError, ValueError, sqlite3.Error) as expected:
                self.status.set(str(expected))
            except Exception:
                self.status.set("The operation could not finish. Close and reopen the client if it persists.")
            finally:
                self.update_controls()
        self.window.after(70, self.poll)

    def login(self):
        account = self.accounts[self.account.get()]
        self.signing_in = True
        self.cancelled.clear()

        def open_session():
            session = service.sign_in(self.settings.host_id, account, self.cancelled)
            self.settings.save_account(session.account)
            return session, service.models(session)

        def connected(result):
            self.session, self.model_ids = result
            self.plan_text.set("Using ChatGPT plan")
            self.model["values"] = tuple(self.model_ids)
            self.model.current(0)
            self.load_accounts(self.session.account)
            self.load_threads()
            self.status.set("Signed in as " + self.session.account.label)

        self.work("Complete sign-in in your browser…", open_session, connected)

    def logout(self):
        session = self.session
        self.session = None
        self.model_ids.clear()
        self.model.set("")
        self.model["values"] = ()
        self.plan_text.set("Sign in to use your ChatGPT plan")
        self.load_threads()

        def revoke():
            try:
                session.revoke()
                return True
            except service.ServiceError:
                return False

        def completed(revoked):
            self.status.set("Signed out." if revoked else
                            "Signed out locally. You can disconnect the app in ChatGPT settings.")

        self.work("Signing out…", revoke, completed)

    def reset_review(self):
        self.snapshots = {}
        self.edits = {}
        self.suggested = []
        self.suggested_command = None
        self.summary.set("Proposed edits will appear here")
        self.refresh_review()

    def active_thread(self):
        return self.threads.get(self.thread_picker.get())

    def load_threads(self, active=None):
        self.threads = {}
        if self.session and self.project_folder:
            rows = self.conversations.list(self.session.account.client_id, self.project_folder)
            self.threads = {"{} · {}".format(title, identifier[:8]): identifier
                            for identifier, title in rows}
        self.thread_picker["values"] = tuple(self.threads)
        self.thread_picker.set(next((label for label, identifier in self.threads.items()
                                     if identifier == active), next(iter(self.threads), "")))
        self.switch_thread()

    def switch_thread(self, event=None):
        self.reset_review()
        self.prompt.delete("1.0", "end")
        self.command_output = ""
        self.last_save = None
        self.share_output.set(False)
        self.set_text(self.terminal, "")
        self.show_thread()
        self.tabs.select(0)
        self.update_controls()

    @staticmethod
    def set_text(widget, value):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", value)
        widget.configure(state="disabled")

    def show_thread(self):
        thread = self.active_thread()
        entries = self.conversations.read(thread) if thread else []
        self.set_text(self.transcript, "\n\n".join("{}\n{}".format(role, text) for role, text in entries))
        self.transcript.see("end")

    def new_thread(self):
        title = simpledialog.askstring("New conversation", "Name", parent=self.window)
        if title and title.strip():
            try:
                identifier = self.conversations.create(
                    self.session.account.client_id, self.project_folder, title.strip()[:80]
                )
                self.load_threads(identifier)
            except sqlite3.Error as error:
                self.status.set(str(error))

    def delete_thread(self):
        if messagebox.askyesno("Delete conversation", "Delete this conversation from this PC?", parent=self.window):
            try:
                self.conversations.delete(self.active_thread())
                self.load_threads()
            except sqlite3.Error as error:
                self.status.set(str(error))

    def choose_folder(self):
        selected = filedialog.askdirectory(parent=self.window, mustexist=True)
        if selected:
            self.project_folder = Path(selected)
            self.folder_text.set(selected)
            self.files = []
            self.share_index.set(False)
            self.file_text.set("Only selected UTF-8 files are sent with your request")
            self.load_threads()
            self.status.set("Choose files, share filenames for discovery, or start with a question.")
            self.update_controls()

    def choose_files(self):
        names = filedialog.askopenfilenames(parent=self.window, initialdir=str(self.project_folder))
        if not names:
            return
        selected = [Path(name) for name in names]
        try:
            snapshots = project.read_project(self.project_folder, selected)
        except (ValueError, OSError) as error:
            self.status.set(str(error))
            return
        self.files = selected
        self.file_text.set(", ".join(snapshots))
        self.reset_review()
        self.status.set("Selected {} file(s)".format(len(selected)))
        self.update_controls()

    def submit_edit(self):
        task = self.prompt.get("1.0", "end-1c").strip()
        if not task:
            self.status.set("Describe the edit first.")
            return
        if len(task) > 12_000:
            self.status.set("Shorten your request to 12,000 characters.")
            return
        session = self.session
        model = self.model_ids[self.model.get()]
        folder = self.project_folder
        paths = list(self.files)
        discover = self.share_index.get()
        include_output = self.share_output.get()
        command_output = self.command_output if include_output else ""
        thread = self.active_thread()
        try:
            if not thread:
                thread = self.conversations.create(session.account.client_id, folder, task.splitlines()[0][:80])
                self.load_threads(thread)
                self.prompt.insert("1.0", task)
            history = self.conversations.context(thread)
        except sqlite3.Error as error:
            self.status.set(str(error))
            return

        def ask():
            snapshots = project.read_project(folder, paths)
            file_texts = {name: snapshot.text for name, snapshot in snapshots.items()}
            index = [name for name in project.project_index(folder) if name not in snapshots] if discover else []
            reply = service.propose(session, model, task, file_texts, history=history,
                                    index=index, command_output=command_output)
            summary, edits, destinations, suggested, command = project.parse_proposal(
                reply, snapshots, root=folder, index=index
            )
            if command is not None:
                command = commands.validate(command)
            snapshots.update(destinations)
            self.conversations.append(thread, ("You", task), ("Assistant", summary))
            return snapshots, summary, edits, suggested, command

        def show(response):
            self.snapshots, summary, self.edits, self.suggested, self.suggested_command = response
            self.summary.set(summary)
            if self.prompt.get("1.0", "end-1c").strip() == task and not self.suggested:
                self.prompt.delete("1.0", "end")
            self.share_output.set(False)
            self.show_thread()
            self.refresh_review()
            actionable = self.edits or self.suggested or self.suggested_command
            self.tabs.select(1 if actionable else 0)
            self.status.set("Review the proposal." if actionable else "Response received.")

        self.reset_review()
        self.work("Waiting for the model…", ask, show)

    def accept_suggested(self):
        names = self.suggested
        if not messagebox.askyesno(
            "Add requested files",
            "Include these files with your selection for the next request?\n\n" + "\n".join(names),
            parent=self.window,
        ):
            return
        try:
            selected = list(dict.fromkeys(
                self.files + [project.relative_file(self.project_folder, name) for name in names]
            ))
            snapshots = project.read_project(self.project_folder, selected)
        except (OSError, ValueError) as error:
            self.status.set(str(error))
            return
        self.files = selected
        self.file_text.set(", ".join(snapshots))
        self.suggested = []
        self.status.set("Requested files added. Send the request to share them.")
        self.update_controls()

    def approve_command(self):
        try:
            argv = commands.resolve(self.suggested_command)
            for directory in (*reversed(self.project_folder.parents), self.project_folder):
                project.inspect_path(directory, directory=True)
        except (OSError, ValueError) as error:
            self.status.set(str(error))
            return
        folder = self.project_folder
        thread = self.active_thread()
        formatted = json.dumps(argv, indent=2, ensure_ascii=False)
        if not messagebox.askyesno(
            "Run command on this PC",
            "Run this command with your Windows account permissions?\n\n"
            "Working folder: {}\n{}\n\nReview the executable and every argument. "
            "The program can access files and the network under your account.".format(folder, formatted),
            parent=self.window,
        ):
            return
        self.suggested_command = None
        self.command_output = ""
        self.share_output.set(False)
        self.set_text(self.terminal, formatted + "\n\nRunning…")

        def complete(result):
            self.command_output = formatted + "\n\n" + result
            self.set_text(self.terminal, self.command_output)
            self.tabs.select(2)
            self.status.set("Command finished. Its output stays local unless you include it.")
            exit_summary = result.split("\n", 1)[0]
            self.conversations.append(thread, ("Local action", "Ran {}. {}.".format(Path(argv[0]).name, exit_summary)))
            self.show_thread()

        self.work("Running approved command…", lambda: commands.run(argv, folder), complete)

    def refresh_review(self):
        self.edit_picker["values"] = tuple(self.edits)
        if self.edits:
            self.edit_picker.current(0)
        else:
            self.edit_picker.set("")
        self.show_diff()

    def show_diff(self, event=None):
        name = self.edit_picker.get()
        self.diff.configure(state="normal")
        self.diff.delete("1.0", "end")
        if name in self.edits:
            difference = project.diff_text(name, self.snapshots[name].text, self.edits[name])
            if self.snapshots[name].raw is None:
                self.diff.insert("end", "Create {}\n\n".format(name))
            for line in difference.splitlines(keepends=True):
                tag = "added" if line.startswith("+") else "removed" if line.startswith("-") else ""
                self.diff.insert("end", line, tag)
        self.diff.configure(state="disabled")

    def apply_selected(self):
        name = self.edit_picker.get()
        if not messagebox.askyesno(
            "Save file edit", "Apply the reviewed edit to {}?".format(name), parent=self.window
        ):
            return
        try:
            project.apply_edit(self.project_folder, self.snapshots[name], self.edits[name])
        except (ValueError, OSError) as error:
            self.status.set(str(error))
            return
        self.last_save = (name, self.snapshots[name], self.edits.pop(name))
        self.refresh_review()
        if self.tabs.index(self.tabs.select()) != 1:
            self.tabs.select(1)
        self.status.set("Saved " + name)
        self.update_controls()
        try:
            self.conversations.append(self.active_thread(), ("Local action", "Saved " + name))
            self.show_thread()
        except sqlite3.Error:
            self.status.set("Saved " + name + ". Could not update conversation history.")

    def undo_save(self):
        name, original, content = self.last_save
        if not messagebox.askyesno("Undo last save", "Undo the last save to {}?".format(name), parent=self.window):
            return
        try:
            project.undo_edit(self.project_folder, original, content)
        except (ValueError, OSError) as error:
            self.status.set(str(error))
            return
        self.last_save = None
        if original.raw is None:
            self.files = [path for path in self.files if path != original.path]
            self.file_text.set(", ".join(path.relative_to(self.project_folder).as_posix() for path in self.files)
                               or "Only selected UTF-8 files are sent with your request")
        self.status.set("Undid the save to " + name)
        self.update_controls()
        try:
            self.conversations.append(self.active_thread(), ("Local action", "Undid save to " + name))
            self.show_thread()
        except sqlite3.Error:
            self.status.set("Undid the save to " + name + ". Could not update conversation history.")


def main():
    window = tk.Tk()
    try:
        App(window)
    except (OSError, ValueError, sqlite3.Error) as error:
        messagebox.showerror(service.APP_NAME, str(error), parent=window)
        window.destroy()
        return
    window.mainloop()


if __name__ == "__main__":
    main()
