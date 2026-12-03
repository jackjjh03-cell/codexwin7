"""Windows 7-compatible Tk desktop interface."""

import json
import queue
import sqlite3
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, font, messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText

import chat_import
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
        self.selected_thread = None
        self.recent_folders = []
        self.earliest_entry = None
        self.has_earlier = False
        self.imported_thread = False
        self.share_import = tk.BooleanVar(value=False)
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
        window.geometry("1080x730")
        window.minsize(820, 590)
        style = ttk.Style(window)
        style.theme_use("clam")
        available = {family.casefold() for family in font.families(window)}
        family = "Segoe UI" if "segoe ui" in available else font.nametofont("TkDefaultFont").actual("family")
        self.ui_font = (family, 10)
        style.configure(".", background="#eef2f8", foreground="#202c41", font=self.ui_font)
        style.configure("TButton", background="#ffffff", bordercolor="#c8d4e6",
                        lightcolor="#ffffff", darkcolor="#ffffff", padding=(10, 6))
        style.map("TButton", background=[("active", "#e2ebfb"), ("disabled", "#e9edf4")])
        style.configure("Accent.TButton", background="#244fc0", foreground="#ffffff",
                        bordercolor="#244fc0", lightcolor="#244fc0", darkcolor="#244fc0")
        style.map("Accent.TButton", background=[("active", "#1c409e"), ("disabled", "#cbd3e2")],
                  foreground=[("disabled", "#344365")])
        style.configure("Heading.TLabel", font=(family, 15, "bold"))
        style.configure("Side.TLabel", font=(family, 10, "bold"))
        style.configure("TNotebook", borderwidth=1, bordercolor="#c8d4e6")
        style.configure("TNotebook.Tab", padding=(10, 5), background="#e2e9f5")
        style.map("TNotebook.Tab", background=[("selected", "#ffffff")])
        style.configure("TCombobox", fieldbackground="#ffffff", bordercolor="#c8d4e6")
        style.map("TCombobox", fieldbackground=[("readonly", "#ffffff")])
        style.configure("Treeview", background="#ffffff", fieldbackground="#ffffff", rowheight=28, borderwidth=0)
        style.map("Treeview", background=[("selected", "#dbe6ff")], foreground=[("selected", "#203f94")])
        window.configure(background="#eef2f8")

        panel = ttk.Frame(window, padding=(14, 10))
        panel.pack(fill="both", expand=True)
        header = ttk.Frame(panel)
        header.pack(fill="x", pady=(0, 10))
        ttk.Label(header, text=service.APP_NAME, style="Heading.TLabel").pack(side="left")
        self.cancel = ttk.Button(header, text="Cancel sign-in", command=self.cancelled.set)
        self.cancel.pack(side="right", padx=(6, 0))
        self.disconnect = ttk.Button(header, text="Sign out", command=self.logout)
        self.disconnect.pack(side="right", padx=(6, 0))
        self.connect = ttk.Button(header, text="Continue with ChatGPT", command=self.login)
        self.connect.pack(side="right", padx=(8, 0))
        self.account = ttk.Combobox(header, state="readonly", width=24)
        self.account.pack(side="right")

        body = ttk.Frame(panel)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        sidebar = ttk.Frame(body, padding=(0, 0, 12, 0))
        sidebar.grid(row=0, column=0, sticky="nsew")
        content = ttk.Frame(body)
        content.grid(row=0, column=1, sticky="nsew")

        ttk.Label(sidebar, text="Project", style="Side.TLabel").pack(anchor="w")
        self.recent_picker = ttk.Combobox(sidebar, width=27, state="readonly")
        self.recent_picker.pack(fill="x", pady=(4, 4))
        self.recent_picker.bind("<<ComboboxSelected>>", self.choose_recent_folder)
        self.folder_button = ttk.Button(sidebar, text="Open folder...", command=self.choose_folder)
        self.folder_button.pack(fill="x")
        self.git_button = ttk.Button(sidebar, text="Project changes", command=self.show_git)
        self.git_button.pack(fill="x", pady=(4, 0))
        ttk.Separator(sidebar).pack(fill="x", pady=11)

        row = ttk.Frame(sidebar)
        row.pack(fill="x")
        ttk.Label(row, text="Conversations", style="Side.TLabel").pack(side="left")
        self.new_thread_button = ttk.Button(row, text="New", command=self.new_thread)
        self.new_thread_button.pack(side="right")
        self.thread_query = tk.StringVar()
        ttk.Label(sidebar, text="Search titles").pack(anchor="w", pady=(6, 1))
        self.thread_search = ttk.Entry(sidebar, textvariable=self.thread_query)
        self.thread_search.pack(fill="x", pady=(0, 5))
        listing = ttk.Frame(sidebar)
        listing.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(listing, orient="vertical")
        scroll.pack(side="right", fill="y")
        self.thread_picker = ttk.Treeview(listing, show="tree", selectmode="browse", yscrollcommand=scroll.set)
        self.thread_picker.column("#0", width=190, minwidth=150, stretch=True)
        self.thread_picker.pack(side="left", fill="both", expand=True)
        scroll.configure(command=self.thread_picker.yview)
        self.thread_picker.bind("<<TreeviewSelect>>", self.pick_thread)
        self.thread_query.trace_add("write", self.filter_threads)
        row = ttk.Frame(sidebar)
        row.pack(fill="x", pady=(5, 0))
        self.rename_thread_button = ttk.Button(row, text="Rename", command=self.rename_thread)
        self.rename_thread_button.pack(side="left")
        self.delete_thread_button = ttk.Button(row, text="Delete", command=self.delete_thread)
        self.delete_thread_button.pack(side="left", padx=4)
        self.import_thread_button = ttk.Button(sidebar, text="Import ChatGPT history...", command=self.import_history)
        self.import_thread_button.pack(fill="x", pady=(5, 0))

        model_row = ttk.Frame(content)
        model_row.pack(fill="x", pady=(0, 5))
        self.plan_text = tk.StringVar(value="Sign in to use your ChatGPT plan")
        ttk.Label(model_row, textvariable=self.plan_text).pack(side="left")
        ttk.Button(model_row, text="Manage usage", command=lambda: webbrowser.open(
            "https://chatgpt.com/settings/usage"
        )).pack(side="right")
        self.model = ttk.Combobox(model_row, state="readonly", width=27)
        self.model.pack(side="right", padx=6)

        self.tabs = ttk.Notebook(content)
        self.tabs.pack(fill="both", expand=True)
        conversation = ttk.Frame(self.tabs, padding=9)
        self.tabs.add(conversation, text="Conversation")
        self.thread_heading = tk.StringVar(value="Open a project folder")
        ttk.Label(conversation, textvariable=self.thread_heading, style="Side.TLabel", wraplength=510).pack(anchor="w")
        self.older_button = ttk.Button(conversation, text="Load earlier messages", command=self.load_earlier)
        self.older_button.pack(anchor="w", pady=(5, 3))
        self.transcript = self.text_view(conversation, height=8)
        self.transcript.pack(fill="both", expand=True)
        self.transcript.tag_configure("speaker", foreground="#244fc0", font=(family, 10, "bold"), spacing1=8)
        self.transcript.tag_configure("message", spacing3=7)
        self.review = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(self.review, text="Review")
        self.summary = tk.StringVar(value="Proposed changes will appear here")
        ttk.Label(self.review, textvariable=self.summary, wraplength=515, justify="left").pack(anchor="w")
        review_row = ttk.Frame(self.review)
        review_row.pack(fill="x", pady=5)
        self.edit_picker = ttk.Combobox(review_row, state="readonly")
        self.edit_picker.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.edit_picker.bind("<<ComboboxSelected>>", self.show_diff)
        self.apply = ttk.Button(review_row, text="Apply edit", command=self.apply_selected)
        self.apply.pack(side="left")
        self.undo = ttk.Button(review_row, text="Undo last save", command=self.undo_save)
        self.undo.pack(side="left", padx=(6, 0))
        actions = ttk.Frame(self.review)
        actions.pack(fill="x", pady=(0, 5))
        self.add_suggested = ttk.Button(actions, text="Review requested files", command=self.accept_suggested)
        self.add_suggested.pack(side="left", padx=(0, 6))
        self.run_command = ttk.Button(actions, text="Review command", command=self.approve_command)
        self.run_command.pack(side="left")
        self.diff = self.text_view(self.review, height=8, wrap="none", fixed=True)
        self.diff.pack(fill="both", expand=True)
        self.diff.tag_configure("added", foreground="#176039", background="#e5f5ee")
        self.diff.tag_configure("removed", foreground="#9c2338", background="#fbeef0")
        horizontal = ttk.Scrollbar(self.review, orient="horizontal", command=self.diff.xview)
        horizontal.pack(fill="x")
        self.diff.configure(xscrollcommand=horizontal.set)
        terminal = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(terminal, text="Command output")
        self.terminal = self.text_view(terminal, height=8, fixed=True)
        self.terminal.pack(fill="both", expand=True)
        self.git_tab = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(self.git_tab, text="Project changes")
        git_actions = ttk.Frame(self.git_tab)
        git_actions.pack(fill="x", pady=(0, 6))
        self.git_commands = []
        for label, arguments in (
            ("Status", ["status", "--short", "--branch", "--ignore-submodules=all"]),
            ("Unstaged diff", ["diff", "--no-ext-diff", "--no-textconv", "--ignore-submodules=all"]),
            ("Staged diff", ["diff", "--cached", "--no-ext-diff", "--no-textconv", "--ignore-submodules=all"]),
        ):
            button = ttk.Button(git_actions, text=label, command=lambda args=arguments: self.read_git(args))
            button.pack(side="left", padx=(0, 5))
            self.git_commands.append(button)
        self.git_output = self.text_view(self.git_tab, height=8, fixed=True)
        self.git_output.pack(fill="both", expand=True)

        file_row = ttk.Frame(content)
        file_row.pack(fill="x", pady=(7, 2))
        self.file_button = ttk.Button(file_row, text="Select files...", command=self.choose_files)
        self.file_button.pack(side="left")
        self.clear_files_button = ttk.Button(file_row, text="Clear", command=self.clear_files)
        self.clear_files_button.pack(side="left", padx=5)
        self.file_text = tk.StringVar(value="No files selected")
        ttk.Label(file_row, textvariable=self.file_text, wraplength=380, justify="left").pack(side="left", padx=4)
        options = ttk.Frame(content)
        options.pack(fill="x")
        self.index_box = ttk.Checkbutton(options, text="Share filenames", variable=self.share_index)
        self.index_box.pack(side="left")
        self.output_box = ttk.Checkbutton(options, text="Include command output", variable=self.share_output)
        self.output_box.pack(side="left", padx=(4, 0))
        self.import_context_box = ttk.Checkbutton(options, text="Include imported messages", variable=self.share_import)
        self.import_context_box.pack(side="left", padx=(4, 0))
        ttk.Label(content, text="Ask about your project or describe a change").pack(anchor="w", pady=(6, 1))
        self.prompt = self.text_view(content, height=3, editable=True)
        self.prompt.pack(fill="x", pady=(0, 6))
        row = ttk.Frame(content)
        row.pack(fill="x")
        self.submit = ttk.Button(row, text="Send request", style="Accent.TButton", command=self.submit_edit)
        self.submit.pack(side="right")
        self.status = tk.StringVar(value="Sign in and open a folder to get started.")
        ttk.Label(row, textvariable=self.status, wraplength=430, justify="left").pack(side="left", fill="x")
        self.prompt.bind("<Control-Return>", self.send_shortcut)
        window.bind("<Control-o>", lambda event: self.folder_button.invoke())
        window.bind("<Control-f>", lambda event: self.thread_search.focus_set())
        self.load_accounts()
        self.update_controls()
        self.window.after(70, self.poll)

    def text_view(self, parent, height, wrap="word", fixed=False, editable=False):
        return ScrolledText(
            parent, height=height, wrap=wrap, state="normal" if editable else "disabled",
            background="#ffffff", foreground="#202c41", insertbackground="#202c41",
            relief="flat", borderwidth=0, highlightthickness=1,
            highlightbackground="#d7e0ee", highlightcolor="#5276cf", padx=9, pady=6,
            font="TkFixedFont" if fixed else self.ui_font, undo=editable,
        )

    def send_shortcut(self, event):
        self.submit.invoke()
        return "break"

    def load_accounts(self, active=None):
        self.accounts = {"Add a ChatGPT account...": None}
        for account in self.settings.accounts():
            label = "{} [{}]".format(account.label, account.client_id[-8:])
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
            (self.recent_picker, signed_in and not self.busy and bool(self.recent_folders)),
        ]
        for widget, enabled in combinations:
            widget.configure(state="readonly" if enabled else "disabled")
        buttons = [
            (self.connect, not self.busy),
            (self.disconnect, signed_in and not self.busy),
            (self.cancel, self.signing_in),
            (self.folder_button, not self.busy),
            (self.git_button, self.project_folder is not None and not self.busy),
            (self.file_button, self.project_folder is not None and not self.busy),
            (self.clear_files_button, bool(self.files) and not self.busy),
            (self.submit, ready),
            (self.apply, bool(self.edits) and signed_in and not self.busy),
            (self.undo, ready and self.last_save is not None),
            (self.new_thread_button, ready),
            (self.delete_thread_button, ready and self.active_thread() is not None),
            (self.rename_thread_button, ready and self.active_thread() is not None),
            (self.import_thread_button, ready),
            (self.thread_search, ready),
            (self.older_button, ready and self.has_earlier),
            (self.index_box, ready),
            (self.output_box, ready and bool(self.command_output)),
            (self.import_context_box, ready and self.imported_thread),
            (self.add_suggested, ready and bool(self.suggested)),
            (self.run_command, ready and self.suggested_command is not None and not self.edits),
        ]
        for widget, enabled in buttons:
            widget.state(["!disabled"] if enabled else ["disabled"])
        for widget in self.git_commands:
            widget.state(["!disabled"] if self.project_folder is not None and not self.busy else ["disabled"])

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
            old_session = self.session
            self.session, self.model_ids = result
            self.plan_text.set("Using ChatGPT plan")
            self.model["values"] = tuple(self.model_ids)
            self.model.current(0)
            self.load_accounts(self.session.account)
            if not old_session or old_session.account.client_id != self.session.account.client_id:
                self.clear_files()
            self.load_recent_projects()
            if self.project_folder is None:
                for path in self.recent_folders:
                    if Path(path).is_dir():
                        self.open_project(path)
                        break
            if self.project_folder is not None:
                self.conversations.remember_project(self.session.account.client_id, self.project_folder)
                self.load_recent_projects()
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
        self.clear_files()
        self.load_recent_projects()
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
        return self.selected_thread

    def load_threads(self, active=None):
        self.threads = {}
        if self.session and self.project_folder:
            rows = self.conversations.list(self.session.account.client_id, self.project_folder)
            self.threads = dict(rows)
        self.selected_thread = active if active in self.threads else next(iter(self.threads), None)
        self.filter_threads()
        self.switch_thread()

    def filter_threads(self, *args):
        displayed = self.thread_picker.get_children()
        if displayed:
            self.thread_picker.delete(*displayed)
        query = self.thread_query.get().strip().casefold()
        for identifier, title in self.threads.items():
            if query in title.casefold():
                self.thread_picker.insert("", "end", iid=identifier, text=title)
        if self.selected_thread and self.thread_picker.exists(self.selected_thread):
            self.thread_picker.selection_set(self.selected_thread)
            self.thread_picker.see(self.selected_thread)

    def pick_thread(self, event=None):
        selection = self.thread_picker.selection()
        if self.busy:
            if (selection != (self.selected_thread,) and self.selected_thread
                    and self.thread_picker.exists(self.selected_thread)):
                self.thread_picker.selection_set(self.selected_thread)
            return
        if selection and selection[0] != self.selected_thread:
            self.selected_thread = selection[0]
            self.switch_thread()

    def switch_thread(self):
        self.reset_review()
        self.prompt.delete("1.0", "end")
        self.command_output = ""
        self.last_save = None
        self.share_output.set(False)
        self.share_import.set(False)
        self.imported_thread = self.conversations.is_imported(self.selected_thread)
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
        rows = self.conversations.page(thread, limit=51) if thread else []
        self.has_earlier = len(rows) > 50
        rows = rows[-50:]
        self.earliest_entry = rows[0][0] if rows else None
        heading = self.threads.get(thread, "New conversation" if self.project_folder else "Open a project folder")
        if self.imported_thread:
            heading += " · Imported"
        self.thread_heading.set(heading)
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        if rows:
            self.write_messages("end-1c", rows)
            self.transcript.see("end")
        else:
            prompt = ("Describe a task below to start this conversation." if self.project_folder else
                      "Open a project folder from the sidebar, then start a conversation.")
            self.transcript.insert("1.0", prompt)
        self.transcript.configure(state="disabled")

    def write_messages(self, position, rows):
        chunks = []
        for _, role, text in rows:
            chunks.extend((role + "\n", "speaker", text + "\n", "message"))
        if chunks:
            self.transcript.insert(position, *chunks)

    def load_earlier(self):
        rows = self.conversations.page(self.active_thread(), before=self.earliest_entry, limit=51)
        self.has_earlier = len(rows) > 50
        rows = rows[-50:]
        if rows:
            self.earliest_entry = rows[0][0]
            self.transcript.configure(state="normal")
            self.write_messages("1.0", rows)
            self.transcript.configure(state="disabled")
            self.transcript.see("1.0")
        self.update_controls()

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

    def rename_thread(self):
        thread = self.active_thread()
        title = simpledialog.askstring(
            "Rename conversation", "Name", initialvalue=self.threads[thread], parent=self.window,
        )
        if title and title.strip():
            try:
                name = title.strip()[:120]
                self.conversations.rename(thread, name)
                self.threads[thread] = name
                self.filter_threads()
                self.thread_heading.set(name + (" · Imported" if self.imported_thread else ""))
            except sqlite3.Error as error:
                self.status.set(str(error))

    def import_history(self):
        path = filedialog.askopenfilename(
            parent=self.window, title="Open a ChatGPT export",
            filetypes=(("ChatGPT export", "*.zip *.json"), ("ZIP archive", "*.zip"), ("JSON file", "*.json")),
        )
        if path:
            self.work("Reading the export on this PC…", lambda: chat_import.load_export(Path(path)),
                      self.choose_imported_chats)

    def choose_imported_chats(self, chats):
        dialog = tk.Toplevel(self.window)
        dialog.title("Import ChatGPT history")
        dialog.transient(self.window)
        dialog.geometry("570x430")
        dialog.minsize(420, 300)
        panel = ttk.Frame(dialog, padding=14)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="Choose conversations for this project", style="Side.TLabel").pack(anchor="w")
        ttk.Label(
            panel, text="Imported messages stay on this PC unless you choose to include them in a request.",
            wraplength=470, justify="left",
        ).pack(anchor="w", pady=(4, 8))
        listing = ttk.Frame(panel)
        listing.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(listing)
        scroll.pack(side="right", fill="y")
        choices = tk.Listbox(listing, selectmode="extended", exportselection=False, yscrollcommand=scroll.set,
                             background="#ffffff", selectbackground="#dbe6ff", selectforeground="#203f94")
        choices.pack(side="left", fill="both", expand=True)
        scroll.configure(command=choices.yview)
        for chat in chats:
            choices.insert("end", "{}  ({})".format(chat.title, len(chat.entries)))
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(row, text="Select all", command=lambda: choices.selection_set(0, "end")).pack(side="left")
        ttk.Button(row, text="Cancel", command=dialog.destroy).pack(side="right")
        selected = []

        def confirm():
            selected.extend(chats[position] for position in choices.curselection())
            if selected:
                dialog.destroy()
            else:
                choices.focus_set()

        ttk.Button(row, text="Import selected", style="Accent.TButton", command=confirm).pack(side="right", padx=6)
        dialog.bind("<Escape>", lambda event: dialog.destroy())
        dialog.grab_set()
        choices.focus_set()
        self.window.wait_window(dialog)
        if not selected:
            self.status.set("Import cancelled.")
            return
        account = self.session.account.client_id
        folder = self.project_folder

        def imported(added):
            self.thread_query.set("")
            self.load_threads(added[0] if added else self.active_thread())
            duplicates = len(selected) - len(added)
            self.status.set("Imported {} conversations. {} already in this project.".format(len(added), duplicates))

        self.work("Saving conversations on this PC…",
                  lambda: self.conversations.import_chats(account, folder, selected), imported)

    def load_recent_projects(self):
        self.recent_folders = self.conversations.recent_projects(self.session.account.client_id) if self.session else []
        self.recent_picker["values"] = self.recent_folders
        if self.project_folder:
            self.recent_picker.set(str(self.project_folder))
        else:
            self.recent_picker.set("No folder selected")

    def choose_recent_folder(self, event=None):
        self.open_project(self.recent_picker.get())

    def choose_folder(self):
        selected = filedialog.askdirectory(parent=self.window, mustexist=True)
        if selected:
            self.open_project(selected)

    def open_project(self, selected):
        folder = Path(selected)
        if not folder.is_dir():
            self.status.set("That folder is unavailable. Choose another project folder.")
            self.load_recent_projects()
            return
        try:
            if self.session:
                self.conversations.remember_project(self.session.account.client_id, folder)
            self.project_folder = folder
            self.set_text(self.git_output, "")
            self.clear_files()
            self.share_index.set(False)
            self.thread_query.set("")
            self.load_recent_projects()
            self.load_threads()
            self.status.set("Choose files, share filenames for discovery, or start with a question.")
            self.update_controls()
        except sqlite3.Error as error:
            self.status.set(str(error))

    def clear_files(self):
        self.files = []
        self.file_text.set("No files selected")
        self.reset_review()
        self.update_controls()

    def show_git(self):
        self.tabs.select(self.git_tab)
        self.git_commands[0].invoke()

    def read_git(self, arguments):
        folder = self.project_folder
        try:
            argv = commands.resolve([
                "git", "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false", *arguments,
            ])
        except ValueError:
            self.set_text(self.git_output, "Git is unavailable. Install Git for Windows or add it to PATH.")
            self.status.set("Git is unavailable.")
            return

        def show(result):
            heading, _, output = result.partition("\n\n")
            if heading == "Exit code 0":
                self.set_text(self.git_output, output if output else "No changes to show.")
            else:
                self.set_text(self.git_output, result)
            self.status.set("Project changes refreshed." if heading == "Exit code 0" else "Git could not read this project.")

        self.work("Reading local Git changes…", lambda: commands.run(argv, folder), show)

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
            history = self.conversations.context(thread, include_imported=self.share_import.get())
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
            self.share_import.set(False)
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
