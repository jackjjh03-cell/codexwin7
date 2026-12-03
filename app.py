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
        self.changing_account = False

        self.pending_prompt = ""
        self.build_window()
        self.load_accounts()
        self.load_recent_projects()
        self.show_thread()
        self.update_controls()
        self.window.after(70, self.poll)

    def build_window(self):
        window = self.window
        window.title(service.APP_NAME)
        window.geometry("1090x730")
        window.minsize(770, 540)
        style = ttk.Style(window)
        style.theme_use("clam")
        available = {family.casefold() for family in font.families(window)}
        self.family = "Segoe UI" if "segoe ui" in available else font.nametofont("TkDefaultFont").actual("family")
        self.ui_font = (self.family, 10)
        style.configure(".", background="#ffffff", foreground="#263148", font=self.ui_font)
        style.configure("TButton", background="#ffffff", bordercolor="#dbe2ef",
                        lightcolor="#ffffff", darkcolor="#ffffff", padding=(10, 6))
        style.map("TButton", background=[("active", "#edf2ff"), ("disabled", "#f5f6fa")])
        style.configure("Accent.TButton", background="#304fbb", foreground="#ffffff",
                        bordercolor="#304fbb", lightcolor="#304fbb", darkcolor="#304fbb")
        style.map("Accent.TButton", background=[("active", "#243e9b"), ("disabled", "#e3e8f5")],
                  foreground=[("disabled", "#68738b")])
        style.configure("Sidebar.TFrame", background="#eef2fa")
        style.configure("Sidebar.TLabel", background="#eef2fa")
        style.configure("Brand.TLabel", background="#eef2fa", font=(self.family, 12, "bold"))
        style.configure("Side.TLabel", font=(self.family, 10, "bold"))
        style.configure("Title.TLabel", font=(self.family, 14, "bold"))
        style.configure("Welcome.TLabel", font=(self.family, 21, "bold"))
        style.configure("Muted.TLabel", foreground="#566078")
        style.configure("Workspace.TNotebook", borderwidth=0, tabmargins=0,
                        bordercolor="#ffffff", lightcolor="#ffffff", darkcolor="#ffffff")
        style.layout("Workspace.TNotebook.Tab", [])
        style.configure("TCombobox", fieldbackground="#ffffff", bordercolor="#dbe2ef")
        style.map("TCombobox", fieldbackground=[("readonly", "#ffffff")])
        style.configure("Treeview", background="#eef2fa", fieldbackground="#eef2fa", rowheight=31, borderwidth=0)
        style.map("Treeview", background=[("selected", "#dbe5ff")], foreground=[("selected", "#203f94")])
        window.configure(background="#ffffff")

        sidebar = ttk.Frame(window, style="Sidebar.TFrame", padding=(13, 14))
        sidebar.pack(side="left", fill="y")
        self.build_sidebar(sidebar)
        body = ttk.Frame(window, padding=(16, 12, 16, 9))
        body.pack(side="left", fill="both", expand=True)
        self.build_header(body)
        self.build_workspace(body)
        self.build_composer(body)
        window.bind("<Control-o>", lambda event: self.folder_button.invoke())
        window.bind("<Control-f>", lambda event: self.thread_search.focus_set())
        window.bind("<Control-n>", lambda event: self.new_thread_button.invoke())
        window.bind("<Escape>", lambda event: self.tabs.select(self.chat_tab))

    def build_sidebar(self, sidebar):
        ttk.Label(sidebar, text=service.APP_NAME, style="Brand.TLabel").pack(anchor="w", pady=(1, 12))
        self.new_thread_button = ttk.Button(sidebar, text="New chat", command=self.new_thread, style="Accent.TButton")
        self.new_thread_button.pack(fill="x")
        ttk.Label(sidebar, text="Project", style="Sidebar.TLabel").pack(anchor="w", pady=(13, 3))
        project_row = ttk.Frame(sidebar, style="Sidebar.TFrame")
        project_row.pack(fill="x")
        self.recent_picker = ttk.Combobox(project_row, width=17, state="readonly")
        self.recent_picker.pack(side="left", fill="x", expand=True)
        self.recent_picker.bind("<<ComboboxSelected>>", self.choose_recent_folder)
        self.folder_button = ttk.Button(project_row, text="Open...", width=8, command=self.choose_folder)
        self.folder_button.pack(side="right", padx=(5, 0))

        self.thread_query = tk.StringVar()
        ttk.Label(sidebar, text="Find a chat by title", style="Sidebar.TLabel").pack(anchor="w", pady=(13, 3))
        self.thread_search = ttk.Entry(sidebar, textvariable=self.thread_query)
        self.thread_search.pack(fill="x", pady=(0, 5))
        listing = ttk.Frame(sidebar, style="Sidebar.TFrame")
        listing.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(listing, orient="vertical")
        scroll.pack(side="right", fill="y")
        self.thread_picker = ttk.Treeview(listing, show="tree", selectmode="browse", yscrollcommand=scroll.set)
        self.thread_picker.column("#0", width=185, minwidth=155, stretch=True)
        self.thread_picker.pack(side="left", fill="both", expand=True)
        scroll.configure(command=self.thread_picker.yview)
        self.thread_picker.bind("<<TreeviewSelect>>", self.pick_thread)
        self.thread_query.trace_add("write", self.filter_threads)

        self.chats_button = ttk.Menubutton(sidebar, text="Chat options", takefocus=True)
        self.chats_button.pack(fill="x", pady=(8, 8))
        self.chats_menu = self.popup_menu(self.chats_button)
        self.chats_menu.add_command(label="Import ChatGPT history...", command=self.import_history)
        self.chats_menu.add_separator()
        self.chats_menu.add_command(label="Rename selected chat...", command=self.rename_thread)
        self.chats_menu.add_command(label="Delete selected chat...", command=self.delete_thread)

        self.account_row = ttk.Frame(sidebar, style="Sidebar.TFrame")
        self.account_row.pack(fill="x")
        self.account = ttk.Combobox(self.account_row, state="readonly", width=23)
        self.connect = ttk.Button(self.account_row, text="Continue with ChatGPT", command=self.login)
        self.cancel = ttk.Button(self.account_row, text="Cancel sign-in", command=self.cancelled.set)
        self.plan_text = tk.StringVar(value="")
        self.account_label = ttk.Label(self.account_row, textvariable=self.plan_text, style="Sidebar.TLabel",
                                       wraplength=205, justify="left")
        self.account_button = ttk.Menubutton(self.account_row, text="Account options", takefocus=True)
        self.account_menu = self.popup_menu(self.account_button)
        self.account_menu.add_command(label="Switch account...", command=self.choose_account)
        self.account_menu.add_command(label="Sign out", command=self.logout)
        self.account_menu.add_separator()
        self.account_menu.add_command(label="Manage ChatGPT usage", command=lambda: webbrowser.open(
            "https://chatgpt.com/settings/usage"
        ))

    def build_header(self, body):
        header = ttk.Frame(body)
        header.pack(fill="x", pady=(0, 8))
        self.thread_heading = tk.StringVar()
        ttk.Label(header, textvariable=self.thread_heading, style="Title.TLabel", wraplength=355).pack(side="left")
        self.tools_button = ttk.Menubutton(header, text="Tools", takefocus=True)
        self.tools_button.pack(side="right", padx=(6, 0))
        self.tools_menu = self.popup_menu(self.tools_button)
        self.tools_menu.add_command(label="Project changes (Git)", command=self.show_git)
        self.tools_menu.add_command(label="Last command output", command=lambda: self.tabs.select(self.terminal_tab))
        self.model = ttk.Combobox(header, state="readonly", width=18)
        self.model.set("Choose a model")
        self.model.pack(side="right")

        subheader = ttk.Frame(body)
        subheader.pack(fill="x")
        ttk.Button(subheader, text="Chat", command=lambda: self.tabs.select(self.chat_tab)).pack(side="left")
        self.review_button = ttk.Button(subheader, text="Review", command=lambda: self.tabs.select(self.review))
        self.review_button.pack(side="left", padx=5)
        self.view_heading = tk.StringVar()
        ttk.Label(subheader, textvariable=self.view_heading, style="Muted.TLabel").pack(side="right")
        ttk.Separator(body).pack(fill="x", pady=(6, 8))

    def build_workspace(self, body):
        self.tabs = ttk.Notebook(body, style="Workspace.TNotebook")
        self.tabs.pack(fill="both", expand=True)
        self.tabs.bind("<<NotebookTabChanged>>", self.view_changed)
        self.chat_tab = ttk.Frame(self.tabs)
        self.tabs.add(self.chat_tab, text="Chat")
        self.older_button = ttk.Button(self.chat_tab, text="Load earlier messages", command=self.load_earlier)
        self.older_button.pack(anchor="center", pady=(0, 5))
        message_area = ttk.Frame(self.chat_tab)
        message_area.pack(fill="both", expand=True)
        self.transcript = self.text_view(message_area, height=7, flat=True)
        self.transcript.pack(fill="both", expand=True)
        self.transcript.tag_configure("speaker", foreground="#304fbb", font=(self.family, 10, "bold"), spacing1=10)
        self.transcript.tag_configure("message", spacing3=11)
        self.transcript.tag_configure("user", background="#edf2ff", lmargin1=16, lmargin2=16, rmargin=14)
        self.transcript.tag_configure("assistant", lmargin1=16, lmargin2=16, rmargin=14)
        self.transcript.tag_configure("activity", foreground="#59657e", lmargin1=16, lmargin2=16, rmargin=14)
        self.welcome = ttk.Frame(message_area)
        self.welcome_title = tk.StringVar()
        self.welcome_hint = tk.StringVar()
        ttk.Label(self.welcome, textvariable=self.welcome_title, style="Welcome.TLabel").pack()
        ttk.Label(self.welcome, textvariable=self.welcome_hint, style="Muted.TLabel",
                  wraplength=390, justify="center").pack(pady=(6, 12))
        self.welcome_button = ttk.Button(self.welcome, style="Accent.TButton")
        self.welcome_button.pack()

        self.review = ttk.Frame(self.tabs, padding=(2, 2))
        self.tabs.add(self.review, text="Review")
        self.summary = tk.StringVar(value="Proposed changes will appear here")
        ttk.Label(self.review, textvariable=self.summary, wraplength=525, justify="left").pack(anchor="w")
        review_row = ttk.Frame(self.review)
        review_row.pack(fill="x", pady=(8, 5))
        self.edit_picker = ttk.Combobox(review_row, state="readonly")
        self.edit_picker.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.edit_picker.bind("<<ComboboxSelected>>", self.show_diff)
        self.apply = ttk.Button(review_row, text="Apply edit", command=self.apply_selected, style="Accent.TButton")
        self.apply.pack(side="left")
        self.undo = ttk.Button(review_row, text="Undo last save", command=self.undo_save)
        self.undo.pack(side="left", padx=(6, 0))
        actions = ttk.Frame(self.review)
        actions.pack(fill="x", pady=(0, 5))
        self.skip_edit = ttk.Button(actions, text="Skip edit", command=self.skip_selected_edit)
        self.skip_edit.pack(side="left", padx=(0, 6))
        self.add_suggested = ttk.Button(actions, text="Review requested files", command=self.accept_suggested)
        self.add_suggested.pack(side="left", padx=(0, 6))
        self.run_command = ttk.Button(actions, text="Review command", command=self.approve_command)
        self.run_command.pack(side="left")
        self.diff = self.text_view(self.review, height=7, wrap="none", fixed=True)
        self.diff.pack(fill="both", expand=True)
        self.diff.tag_configure("added", foreground="#176039", background="#e5f5ee")
        self.diff.tag_configure("removed", foreground="#9c2338", background="#fbeef0")
        horizontal = ttk.Scrollbar(self.review, orient="horizontal", command=self.diff.xview)
        horizontal.pack(fill="x")
        self.diff.configure(xscrollcommand=horizontal.set)

        self.terminal_tab = ttk.Frame(self.tabs, padding=2)
        self.tabs.add(self.terminal_tab, text="Command output")
        self.terminal = self.text_view(self.terminal_tab, height=7, fixed=True)
        self.terminal.pack(fill="both", expand=True)
        self.git_tab = ttk.Frame(self.tabs, padding=2)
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
        self.git_output = self.text_view(self.git_tab, height=7, fixed=True)
        self.git_output.pack(fill="both", expand=True)

    def build_composer(self, body):
        self.composer = ttk.Frame(body)
        self.composer.pack(fill="x", pady=(7, 0))
        self.context_text = tk.StringVar(value="")
        self.context_label = ttk.Label(self.composer, textvariable=self.context_text, style="Muted.TLabel",
                                       wraplength=510, justify="left")
        self.context_label.pack(fill="x", pady=(0, 5))
        self.prompt = self.text_view(self.composer, height=3, editable=True)
        self.prompt.pack(fill="x")
        self.prompt_hint = ttk.Label(self.prompt.frame, text="Message Project File Assistant", style="Muted.TLabel")
        self.prompt_hint.bind("<Button-1>", lambda event: self.prompt.focus_set())
        self.prompt.bind("<FocusIn>", self.update_prompt_hint)
        self.prompt.bind("<FocusOut>", self.update_prompt_hint)
        self.prompt.bind("<<Modified>>", self.prompt_changed)
        self.update_prompt_hint()
        row = ttk.Frame(self.composer)
        row.pack(fill="x", pady=(6, 0))
        self.file_button = ttk.Button(row, text="Attach files", command=self.choose_files)
        self.file_button.pack(side="left")
        self.context_button = ttk.Menubutton(row, text="Context", takefocus=True)
        self.context_button.pack(side="left", padx=6)
        self.context_menu = self.popup_menu(self.context_button)
        self.context_menu.add_checkbutton(label="Share project filenames", variable=self.share_index)
        self.context_menu.add_checkbutton(label="Include command output in next message", variable=self.share_output)
        self.context_menu.add_checkbutton(label="Include imported messages in next message", variable=self.share_import)
        self.context_menu.add_separator()
        self.context_menu.add_command(label="View attached files...", command=self.show_attached_files)
        self.context_menu.add_command(label="Clear attached files", command=self.clear_files)
        self.submit = ttk.Button(row, text="Send", style="Accent.TButton", command=self.submit_edit)
        self.submit.pack(side="right")
        ttk.Label(row, text="Shift+Enter for a new line", style="Muted.TLabel").pack(side="right", padx=8)

        self.status = tk.StringVar(value="Sign in and open a folder to get started.")
        ttk.Label(body, textvariable=self.status, wraplength=495, justify="left",
                  style="Muted.TLabel").pack(fill="x", pady=(7, 0))
        self.prompt.bind("<Return>", self.send_shortcut)
        self.prompt.bind("<Control-Return>", self.send_shortcut)
        self.prompt.bind("<Shift-Return>", self.newline_shortcut)
        for option in (self.share_index, self.share_output, self.share_import):
            option.trace_add("write", self.refresh_context)

    @staticmethod
    def popup_menu(button):
        menu = tk.Menu(button, tearoff=False)
        button.configure(menu=menu)
        return menu

    def text_view(self, parent, height, wrap="word", fixed=False, editable=False, flat=False):
        return ScrolledText(
            parent, height=height, wrap=wrap, state="normal" if editable else "disabled",
            background="#ffffff", foreground="#263148", insertbackground="#263148",
            relief="flat", borderwidth=0, highlightthickness=0 if flat else 1,
            highlightbackground="#dbe2ef", highlightcolor="#5276cf", padx=10, pady=6,
            font="TkFixedFont" if fixed else self.ui_font, undo=editable,
        )

    def send_shortcut(self, event):
        self.submit.invoke()
        return "break"

    def newline_shortcut(self, event):
        self.prompt.insert("insert", "\n")
        return "break"

    def update_prompt_hint(self, event=None):
        if self.prompt.get("1.0", "end-1c") or self.prompt.tk.call("focus") == str(self.prompt):
            self.prompt_hint.place_forget()
        else:
            self.prompt_hint.place(x=11, y=7)

    def prompt_changed(self, event=None):
        if self.prompt.edit_modified():
            self.prompt.edit_modified(False)
            self.update_prompt_hint()

    def view_changed(self, event=None):
        active = self.tabs.select()
        title = {str(self.review): "Review proposed changes", str(self.git_tab): "Project changes",
                 str(self.terminal_tab): "Command output"}.get(active, "")
        self.view_heading.set(title)

    def choose_account(self):
        if not self.busy:
            self.changing_account = not self.changing_account
            self.update_account_controls()
            self.account.focus_set()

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
            (self.cancel, self.signing_in),
            (self.folder_button, not self.busy),
            (self.tools_button, self.project_folder is not None and not self.busy),
            (self.file_button, self.project_folder is not None and not self.busy),
            (self.context_button, ready),
            (self.submit, ready),
            (self.apply, bool(self.edits) and signed_in and not self.busy),
            (self.skip_edit, bool(self.edits) and signed_in and not self.busy),
            (self.undo, ready and self.last_save is not None),
            (self.new_thread_button, ready),
            (self.chats_button, ready),
            (self.thread_search, ready),
            (self.older_button, ready and self.has_earlier),
            (self.add_suggested, ready and bool(self.suggested)),
            (self.run_command, ready and self.suggested_command is not None and not self.edits),
            (self.welcome_button, not self.busy),
        ]
        for widget, enabled in buttons:
            widget.state(["!disabled"] if enabled else ["disabled"])
        for widget in self.git_commands:
            widget.state(["!disabled"] if self.project_folder is not None and not self.busy else ["disabled"])
        selected = ready and self.active_thread() is not None
        self.chats_menu.entryconfigure(0, state="normal" if ready else "disabled")
        for entry in (2, 3):
            self.chats_menu.entryconfigure(entry, state="normal" if selected else "disabled")
        self.tools_menu.entryconfigure(1, state="normal" if self.command_output else "disabled")
        self.context_menu.entryconfigure(1, state="normal" if self.command_output else "disabled")
        self.context_menu.entryconfigure(2, state="normal" if self.imported_thread else "disabled")
        self.context_menu.entryconfigure(4, state="normal" if self.files else "disabled")
        self.context_menu.entryconfigure(5, state="normal" if self.files else "disabled")
        pending = len(self.edits) + bool(self.suggested) + bool(self.suggested_command)
        self.review_button.configure(text="Review ({})".format(pending) if pending else "Review")
        self.review_button.state(["!disabled"] if pending or self.last_save else ["disabled"])
        if self.has_earlier:
            if not self.older_button.winfo_manager():
                self.older_button.pack(anchor="center", pady=(0, 5), before=self.welcome.master)
        else:
            self.older_button.pack_forget()
        self.update_account_controls()
        self.refresh_context()

    def update_account_controls(self):
        signed_in = self.session is not None
        widgets = []
        if self.signing_in:
            widgets.append((self.cancel, (0, 0)))
        elif not signed_in or self.changing_account:
            if len(self.accounts) > 1 or self.changing_account:
                widgets.append((self.account, (0, 5)))
            widgets.append((self.connect, (0, 0)))
        if signed_in:
            widgets.extend(((self.account_label, (6, 3)), (self.account_button, (0, 0))))
        desired = tuple(widget for widget, _ in widgets)
        if tuple(self.account_row.pack_slaves()) != desired:
            for widget in self.account_row.pack_slaves():
                widget.pack_forget()
            for widget, padding in widgets:
                widget.pack(fill="x", pady=padding)
        self.account_button.state(["disabled"] if self.busy else ["!disabled"])

    def refresh_context(self, *args):
        labels = []
        if self.files:
            names = ", ".join(path.name for path in self.files[:3])
            if len(self.files) > 3:
                names += " +{}".format(len(self.files) - 3)
            labels.append("Attached: " + names)
        if self.share_index.get():
            labels.append("Filenames on")
        if self.share_output.get():
            labels.append("Command output included")
        if self.share_import.get():
            labels.append("Imported messages included")
        self.context_text.set("  |  ".join(labels))
        if labels:
            if not self.context_label.winfo_manager():
                self.context_label.pack(fill="x", pady=(0, 5), before=self.prompt.frame)
        else:
            self.context_label.pack_forget()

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
                    if self.pending_prompt:
                        self.pending_prompt = ""
                        self.show_thread()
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
            self.changing_account = False
            self.plan_text.set(self.session.account.label)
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
        self.changing_account = False
        self.plan_text.set("")
        self.model.set("Choose a model")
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
        self.pending_prompt = ""
        self.reset_review()
        self.prompt.delete("1.0", "end")
        self.command_output = ""
        self.last_save = None
        self.share_output.set(False)
        self.share_import.set(False)
        self.imported_thread = self.conversations.is_imported(self.selected_thread)
        self.set_text(self.terminal, "")
        self.show_thread()
        self.tabs.select(self.chat_tab)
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
        heading = self.threads.get(thread, "New chat")
        if self.imported_thread:
            heading += " · Imported"
        self.thread_heading.set(heading)
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        if rows or self.pending_prompt:
            self.welcome.place_forget()
            self.write_messages("end-1c", rows)
            if self.pending_prompt:
                self.write_messages("end-1c", [(None, "You", self.pending_prompt)])
                self.transcript.insert("end-1c", "Waiting for a response...\n", "activity")
            self.transcript.see("end")
        else:
            self.show_welcome()
        self.transcript.configure(state="disabled")

    def show_welcome(self):
        self.welcome.place(relx=0.5, rely=0.42, anchor="center", relwidth=0.92)
        if not self.session:
            self.welcome_title.set("Work on your project")
            self.welcome_hint.set("Sign in with your ChatGPT account to start a conversation.")
            self.welcome_button.configure(text="Continue with ChatGPT", command=self.login)
        elif not self.project_folder:
            self.welcome_title.set("Open a project")
            self.welcome_hint.set("Choose the folder where you want to ask questions, edit files, or run tests.")
            self.welcome_button.configure(text="Choose a folder", command=self.choose_folder)
        else:
            self.welcome_title.set("What are you working on?")
            self.welcome_hint.set("Ask a question or describe a change. Attach project files if the assistant needs them.")
            self.welcome_button.configure(text="Start typing", command=self.prompt.focus_set)

    def write_messages(self, position, rows):
        chunks = []
        for _, role, text in rows:
            align = "user" if role == "You" else "assistant" if role == "Assistant" else "activity"
            chunks.extend((role + "\n", ("speaker", align), text + "\n", ("message", align)))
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
        self.selected_thread = None
        self.thread_query.set("")
        self.switch_thread()
        self.status.set("Ready for a new chat.")
        self.prompt.focus_set()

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
            self.recent_picker.set(self.project_folder.name or str(self.project_folder))
        else:
            self.recent_picker.set("No project open")

    def choose_recent_folder(self, event=None):
        index = self.recent_picker.current()
        if index >= 0:
            self.open_project(self.recent_folders[index])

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
        self.update_controls()

    def show_attached_files(self):
        names = [path.relative_to(self.project_folder).as_posix() for path in self.files]
        messagebox.showinfo("Attached project files", "\n".join(names), parent=self.window)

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
        selected = list(dict.fromkeys(self.files + [Path(name) for name in names]))
        try:
            project.read_project(self.project_folder, selected)
        except (ValueError, OSError) as error:
            self.status.set(str(error))
            return
        self.files = selected
        self.status.set("{} project file(s) attached.".format(len(selected)))
        self.update_controls()
        self.tabs.select(self.chat_tab)
        self.prompt.focus_set()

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
            self.pending_prompt = ""
            self.snapshots, summary, self.edits, self.suggested, self.suggested_command = response
            self.summary.set(summary if len(summary) <= 320 else summary[:317] + "...")
            if self.prompt.get("1.0", "end-1c").strip() == task and not self.suggested:
                self.prompt.delete("1.0", "end")
            self.share_output.set(False)
            self.share_import.set(False)
            self.show_thread()
            self.refresh_review()
            actionable = self.edits or self.suggested or self.suggested_command
            self.status.set("Open Review to see the proposal." if actionable else "Response received.")

        self.reset_review()
        self.pending_prompt = task
        self.tabs.select(self.chat_tab)
        self.show_thread()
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
            project.read_project(self.project_folder, selected)
        except (OSError, ValueError) as error:
            self.status.set(str(error))
            return
        self.files = selected
        self.suggested = []
        self.status.set("Requested files added. Send the request to share them.")
        self.update_controls()
        self.tabs.select(self.chat_tab)
        self.prompt.focus_set()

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
            self.tabs.select(self.terminal_tab)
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
        self.tabs.select(self.review)
        self.status.set("Saved " + name)
        self.update_controls()
        try:
            self.conversations.append(self.active_thread(), ("Local action", "Saved " + name))
            self.show_thread()
        except sqlite3.Error:
            self.status.set("Saved " + name + ". Could not update conversation history.")

    def skip_selected_edit(self):
        name = self.edit_picker.get()
        self.edits.pop(name)
        self.refresh_review()
        self.status.set("Skipped the proposed edit to " + name)
        self.update_controls()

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
