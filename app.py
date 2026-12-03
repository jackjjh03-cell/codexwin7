"""Windows 7-compatible Tk desktop interface."""

import queue
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

import project
import service
from settings import Settings


class App:
    def __init__(self, window):
        self.window = window
        self.settings = Settings()
        self.project_folder = None
        self.files = []
        self.snapshots = {}
        self.edits = {}
        self.session = None
        self.accounts = {}
        self.model_ids = {}
        self.results = queue.Queue()
        self.cancelled = threading.Event()
        self.busy = False
        self.signing_in = False

        window.title(service.APP_NAME)
        window.geometry("870x720")
        window.minsize(690, 590)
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

        file_row = ttk.Frame(panel)
        file_row.pack(fill="x", pady=(5, 10))
        self.file_button = ttk.Button(file_row, text="Select files…", command=self.choose_files)
        self.file_button.pack(side="left")
        self.file_text = tk.StringVar(value="Only selected UTF-8 files are sent with your request")
        ttk.Label(file_row, textvariable=self.file_text, wraplength=550, justify="left").pack(
            side="left", padx=8
        )

        ttk.Label(panel, text="What should change?").pack(anchor="w")
        self.prompt = ScrolledText(panel, height=4, wrap="word", undo=True)
        self.prompt.pack(fill="x", pady=(3, 7))
        self.submit = ttk.Button(panel, text="Request edit", command=self.submit_edit)
        self.submit.pack(anchor="w")

        ttk.Separator(panel).pack(fill="x", pady=10)
        self.summary = tk.StringVar(value="Proposed edits will appear here")
        ttk.Label(panel, textvariable=self.summary, wraplength=650, justify="left").pack(anchor="w")
        review_row = ttk.Frame(panel)
        review_row.pack(fill="x", pady=(5, 5))
        self.edit_picker = ttk.Combobox(review_row, state="readonly")
        self.edit_picker.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.edit_picker.bind("<<ComboboxSelected>>", self.show_diff)
        self.apply = ttk.Button(review_row, text="Apply selected edit", command=self.apply_selected)
        self.apply.pack(side="left")
        self.diff = ScrolledText(panel, wrap="none", height=8, state="disabled", font="TkFixedFont")
        self.diff.pack(fill="both", expand=True)
        self.diff.tag_configure("added", foreground="#176039")
        self.diff.tag_configure("removed", foreground="#9c2338")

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
        combinations = [
            (self.account, not self.busy), (self.model, signed_in and not self.busy),
            (self.edit_picker, bool(self.edits) and not self.busy),
        ]
        for widget, enabled in combinations:
            widget.configure(state="readonly" if enabled else "disabled")
        buttons = [
            (self.connect, not self.busy),
            (self.disconnect, signed_in and not self.busy),
            (self.cancel, self.signing_in),
            (self.folder_button, not self.busy),
            (self.file_button, self.project_folder is not None and not self.busy),
            (self.submit, signed_in and bool(self.files) and not self.busy),
            (self.apply, bool(self.edits) and signed_in and not self.busy),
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
            except (service.ServiceError, OSError, ValueError) as expected:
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
            self.reset_review()
            self.status.set("Signed in as " + self.session.account.label)

        self.work("Complete sign-in in your browser…", open_session, connected)

    def logout(self):
        session = self.session
        self.session = None
        self.model_ids.clear()
        self.model.set("")
        self.model["values"] = ()
        self.plan_text.set("Sign in to use your ChatGPT plan")
        self.reset_review()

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
        self.summary.set("Proposed edits will appear here")
        self.refresh_review()

    def choose_folder(self):
        selected = filedialog.askdirectory(parent=self.window, mustexist=True)
        if selected:
            self.project_folder = Path(selected)
            self.folder_text.set(selected)
            self.files = []
            self.file_text.set("Only selected UTF-8 files are sent with your request")
            self.reset_review()
            self.status.set("Select the project files to share")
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

        def ask():
            snapshots = project.read_project(folder, paths)
            file_texts = {name: snapshot.text for name, snapshot in snapshots.items()}
            reply = service.propose(session, model, task, file_texts)
            summary, edits = project.parse_proposal(reply, snapshots)
            return snapshots, summary, edits

        def show(response):
            self.snapshots, summary, self.edits = response
            self.summary.set(summary)
            self.refresh_review()
            self.status.set("Review the proposed edits." if self.edits else "No edits proposed.")

        self.reset_review()
        self.work("Waiting for the model to propose edits…", ask, show)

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
        del self.edits[name]
        self.refresh_review()
        self.status.set("Saved " + name)
        self.update_controls()


def main():
    window = tk.Tk()
    try:
        App(window)
    except (OSError, ValueError) as error:
        messagebox.showerror(service.APP_NAME, str(error), parent=window)
        window.destroy()
        return
    window.mainloop()


if __name__ == "__main__":
    main()
