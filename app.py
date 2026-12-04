"""Windows 7-compatible Tk desktop interface."""

import json
import os
import platform
import queue
import re
import sqlite3
import sys
import tempfile
import threading
import tkinter as tk
import webbrowser
from dataclasses import asdict, dataclass, field
from pathlib import Path
from tkinter import filedialog, font, messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText
from uuid import uuid4

import chat_import
import chat_files
import commands
import desktop
import github_source
import plugins
import project
import service
import workspace_state
from conversations import GENERAL_CHAT, Conversations
from settings import Settings
from ui_theme import Theme

SOURCE_LINK = re.compile(r"https?://[^\s<>\[\]{}]+")


@dataclass
class ProjectTask:
    objective: str
    model: str
    organizing: bool = False
    steps: int = 0
    actions: list = field(default_factory=list)
    started: bool = False
    paused: bool = False
    requesting: bool = False
    effort: str = "auto"


@dataclass
class LiveReply:
    thread: str
    message: str
    events: object = field(default_factory=queue.Queue)
    cancelled: object = field(default_factory=threading.Event)
    text: str = ""


class App:
    def __init__(self, window):
        self.window = window
        self.settings = Settings()
        self.preferences = self.settings.preferences()
        self.dark_mode = tk.BooleanVar(value=self.preferences.get("dark_mode") is True)
        self.plugins = plugins.Registry(self.settings.directory)
        self.conversations = Conversations(self.settings.directory)
        self.journal = workspace_state.Journal(self.conversations, self.settings.directory)
        self.project_folder = None
        self.history_scope = None
        self.files = []
        self.snapshots = {}
        self.edits = {}
        self.moves = {}
        self.suggested = []
        self.suggested_command = None
        self.suggested_plugin = None
        self.command_output = ""
        self.undo_rows = []
        self.plan_id = None
        self.live_command = None
        self.command_events = queue.Queue()
        self.live_reply = None
        self.draft_key = None
        self.draft_value = ""
        self.draft_after = None
        self.close_requested = False
        self.search_results = {}
        self.chat_matches = {}
        self.match_query = ""
        self.threads = {}
        self.pinned_threads = set()
        self.selected_thread = None
        self.recent_folders = []
        self.earliest_entry = None
        self.has_earlier = False
        self.has_later = False
        self.imported_thread = False
        self.share_import = tk.BooleanVar(value=False)
        self.share_index = tk.BooleanVar(value=False)
        self.share_output = tk.BooleanVar(value=False)
        self.search_web = tk.BooleanVar(value=False)
        self.research_web = tk.BooleanVar(value=False)
        self.share_github = tk.BooleanVar(value=False)
        self.github_repository = None
        self.session = None
        self.accounts = {}
        self.model_ids = {}
        self.results = queue.Queue()
        self.cancelled = threading.Event()
        self.busy = False
        self.signing_in = False
        self.changing_account = False
        self.task_run = None
        self.task_mode = tk.BooleanVar(value=False)
        self.organize_mode = False
        self.organization_thread = None
        self.previous_index_option = False

        self.pending_prompt = ""
        self.build_window()
        self.load_accounts()
        self.load_recent_projects()
        self.show_thread()
        self.update_controls()
        self.poll_callback = self.window.after(70, self.poll)
        self.window.protocol("WM_DELETE_WINDOW", self.close)

    def build_window(self):
        window = self.window
        window.title(service.APP_NAME)
        window.geometry("1090x730")
        window.minsize(770, 540)
        available = {family.casefold() for family in font.families(window)}
        self.family = "Segoe UI" if "segoe ui" in available else font.nametofont("TkDefaultFont").actual("family")
        self.ui_font = (self.family, 10)
        self.theme = Theme(window, self.family)
        self.theme.apply(self.dark_mode.get())

        sidebar = ttk.Frame(window, style="Sidebar.TFrame", padding=(13, 14))
        sidebar.pack(side="left", fill="y")
        self.build_sidebar(sidebar)
        body = ttk.Frame(window, padding=(16, 12, 16, 9))
        body.pack(side="left", fill="both", expand=True)
        self.build_header(body)
        self.build_workspace(body)
        self.build_composer(body)
        self.theme.refresh_widgets(window)
        self.theme.style_overlays(self.transcript, self.diff)
        window.bind("<Control-o>", lambda event: self.folder_button.invoke())
        window.bind("<Control-f>", lambda event: self.chat_search_button.invoke())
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
        self.general_button = ttk.Button(sidebar, text="General chat", command=self.open_general_chat)
        self.general_button.pack(fill="x", pady=(5, 0))

        self.thread_query = tk.StringVar()
        ttk.Label(sidebar, text="Find a chat by title", style="Sidebar.TLabel").pack(anchor="w", pady=(13, 3))
        self.thread_search = ttk.Entry(sidebar, textvariable=self.thread_query)
        self.thread_search.pack(fill="x", pady=(0, 5))
        self.chat_search_button = ttk.Button(sidebar, text="Search all chats", command=self.open_chat_search)
        self.chat_search_button.pack(fill="x", pady=(0, 5))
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
        self.chats_menu.add_separator()
        self.chats_menu.add_command(label="Export transcript...", command=self.export_conversation)
        self.chats_menu.add_command(label="Copy last reply", command=self.copy_latest_reply)
        self.chats_menu.add_command(label="Pin chat", command=self.toggle_pin)
        self.chats_menu.add_separator()
        self.chats_menu.add_command(label="How to export ChatGPT history", command=lambda: webbrowser.open(
            "https://help.openai.com/en/articles/7260999-how-do-i-export-my-chatgpt-history-and-data"
        ))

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
        self.tools_menu.add_command(label="Organize files...", command=self.begin_organizing)
        self.tools_menu.add_separator()
        self.tools_menu.add_command(label="Open project in Explorer", command=self.open_in_explorer)
        self.tools_menu.add_command(label="Open a file or app...", command=self.open_local_item)
        self.tools_menu.add_command(label="Run a program as administrator...", command=self.request_administrator)
        self.tools_menu.add_command(label="Search project...", command=self.open_project_search)
        self.tools_menu.add_command(label="Check setup...", command=self.check_setup)
        self.tools_menu.add_separator()
        self.tools_menu.add_checkbutton(label="Dark mode", variable=self.dark_mode, command=self.toggle_theme)
        self.tools_menu.add_command(label="Local plugins...", command=self.open_plugins)
        self.tools_menu.add_separator()
        self.tools_menu.add_command(label="Connect GitHub...", command=self.connect_github)
        self.tools_menu.add_command(label="Open ChatGPT in browser", command=lambda: webbrowser.open(
            "https://chatgpt.com/"
        ))
        self.model = ttk.Combobox(header, state="readonly", width=18)
        self.model.set("Choose a model")
        self.model.pack(side="right")
        self.model.bind("<<ComboboxSelected>>", self.update_thinking_levels)

        subheader = ttk.Frame(body)
        subheader.pack(fill="x")
        ttk.Button(subheader, text="Chat", command=lambda: self.tabs.select(self.chat_tab)).pack(side="left")
        self.review_button = ttk.Button(subheader, text="Review", command=lambda: self.tabs.select(self.review))
        self.review_button.pack(side="left", padx=5)
        self.output_button = ttk.Button(subheader, text="Output", command=lambda: self.tabs.select(self.terminal_tab))
        self.output_button.pack(side="left")
        self.thinking = ttk.Combobox(subheader, state="readonly", width=11)
        self.thinking.pack(side="right", padx=(5, 0))
        self.thinking.bind("<<ComboboxSelected>>", self.choose_thinking_level)
        ttk.Label(subheader, text="Thinking", style="Muted.TLabel").pack(side="right", padx=(8, 0))
        self.view_heading = tk.StringVar()
        ttk.Label(subheader, textvariable=self.view_heading, style="Muted.TLabel").pack(side="right")
        self.update_thinking_levels()
        ttk.Separator(body).pack(fill="x", pady=(6, 8))

    def save_preference(self, key, value):
        self.preferences[key] = value
        try:
            self.settings.save_preferences(self.preferences)
        except OSError as error:
            self.status.set("Could not save preferences. {}".format(error))

    def toggle_theme(self):
        self.theme.apply(self.dark_mode.get())
        self.theme.style_overlays(self.transcript, self.diff)
        self.save_preference("dark_mode", self.dark_mode.get())

    def update_thinking_levels(self, event=None):
        model = self.model_ids.get(self.model.get())
        levels = service.thinking_levels(model)
        saved = self.preferences.get("thinking")
        self.thinking["values"] = [service.THINKING_LABELS[level] for level in levels]
        self.thinking.set(service.THINKING_LABELS[saved if saved in levels else "auto"])
        self.thinking.configure(state="readonly" if self.session and not self.busy and len(levels) > 1 else "disabled")

    def selected_effort(self):
        return next((level for level, label in service.THINKING_LABELS.items() if label == self.thinking.get()), "auto")

    def choose_thinking_level(self, event=None):
        self.save_preference("thinking", self.selected_effort())

    def build_workspace(self, body):
        self.tabs = ttk.Notebook(body, style="Workspace.TNotebook")
        self.tabs.pack(fill="both", expand=True)
        self.tabs.bind("<<NotebookTabChanged>>", self.view_changed)
        self.chat_tab = ttk.Frame(self.tabs)
        self.tabs.add(self.chat_tab, text="Chat")
        self.history_nav = ttk.Frame(self.chat_tab)
        self.older_button = ttk.Button(self.history_nav, text="Load earlier messages", command=self.load_earlier)
        self.latest_button = ttk.Button(self.history_nav, text="Latest messages", command=self.show_latest)
        message_area = ttk.Frame(self.chat_tab)
        message_area.pack(fill="both", expand=True)
        self.transcript = self.text_view(message_area, height=7, flat=True)
        self.transcript.pack(fill="both", expand=True)
        self.transcript.tag_configure("speaker", font=(self.family, 10, "bold"), spacing1=10)
        self.transcript.tag_configure("message", spacing3=11)
        self.transcript.tag_configure("user", lmargin1=16, lmargin2=16, rmargin=14)
        self.transcript.tag_configure("assistant", lmargin1=16, lmargin2=16, rmargin=14)
        self.transcript.tag_configure("activity", lmargin1=16, lmargin2=16, rmargin=14)
        self.transcript.tag_bind("source_link", "<ButtonRelease-1>", self.open_reply_link)
        self.transcript.tag_bind("source_link", "<Enter>", lambda event: self.transcript.configure(cursor="hand2"))
        self.transcript.tag_bind("source_link", "<Leave>", lambda event: self.transcript.configure(cursor="xterm"))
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
        self.review_moves_button = ttk.Button(actions, text="Review all moves...", command=self.review_all_moves)
        self.add_suggested = ttk.Button(actions, text="Review requested files", command=self.accept_suggested)
        self.add_suggested.pack(side="left", padx=(0, 6))
        self.run_command = ttk.Button(actions, text="Review command", command=self.approve_command)
        self.run_command.pack(side="left")
        self.skip_action_button = ttk.Menubutton(actions, text="Skip action", takefocus=True)
        self.skip_action_button.pack(side="left", padx=(6, 0))
        self.skip_action_menu = self.popup_menu(self.skip_action_button)
        self.skip_action_menu.add_command(label="Skip requested files", command=self.skip_requested_files)
        self.skip_action_menu.add_command(label="Skip command", command=self.skip_command)
        self.diff = self.text_view(self.review, height=7, wrap="none", fixed=True)
        self.diff.pack(fill="both", expand=True)
        horizontal = ttk.Scrollbar(self.review, orient="horizontal", command=self.diff.xview)
        horizontal.pack(fill="x")
        self.diff.configure(xscrollcommand=horizontal.set)

        self.terminal_tab = ttk.Frame(self.tabs, padding=2)
        self.tabs.add(self.terminal_tab, text="Command output")
        self.stop_command_button = ttk.Button(self.terminal_tab, text="Stop command", command=self.stop_command)
        self.stop_command_button.pack(anchor="w", pady=(0, 5))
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
        self.build_project_search()
        self.build_chat_search()

    def build_chat_search(self):
        self.chat_search_tab = ttk.Frame(self.tabs, padding=2)
        self.tabs.add(self.chat_search_tab, text="Search chats")
        controls = ttk.Frame(self.chat_search_tab)
        controls.pack(fill="x", pady=(0, 7))
        self.chat_query = tk.StringVar()
        self.chat_search_entry = ttk.Entry(controls, textvariable=self.chat_query)
        self.chat_search_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.chat_scope_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(controls, text="Current workspace only", variable=self.chat_scope_only).pack(side="left")
        self.find_chats_button = ttk.Button(controls, text="Search", command=self.find_chats)
        self.find_chats_button.pack(side="right", padx=(6, 0))
        self.chat_search_entry.bind("<Return>", lambda event: self.find_chats_button.invoke())
        panel = ttk.Frame(self.chat_search_tab)
        panel.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(panel)
        scroll.pack(side="right", fill="y")
        self.chat_result_tree = ttk.Treeview(
            panel, columns=("workspace", "match"), show="tree headings", selectmode="browse", yscrollcommand=scroll.set,
        )
        for column, heading, width, minimum in (
            ("#0", "Conversation", 170, 90), ("workspace", "Workspace", 108, 62), ("match", "Match", 230, 80),
        ):
            self.chat_result_tree.heading(column, text=heading)
            self.chat_result_tree.column(column, width=width, minwidth=minimum)
        self.chat_result_tree.pack(side="left", fill="both", expand=True)
        scroll.configure(command=self.chat_result_tree.yview)
        self.open_hit_button = ttk.Button(self.chat_search_tab, text="Open match", command=self.open_chat_match)
        self.open_hit_button.pack(anchor="e", pady=(6, 0))
        self.chat_result_tree.bind("<<TreeviewSelect>>", lambda event: self.update_controls())
        self.chat_result_tree.bind("<Double-1>", lambda event: self.open_hit_button.invoke())
        self.chat_result_tree.bind("<Return>", lambda event: self.open_hit_button.invoke())

    def build_project_search(self):
        self.project_search_tab = ttk.Frame(self.tabs, padding=2)
        self.tabs.add(self.project_search_tab, text="Search project")
        panel = ttk.Frame(self.project_search_tab)
        panel.pack(fill="x", pady=(0, 7))
        self.project_query = tk.StringVar()
        self.project_search_entry = ttk.Entry(panel, textvariable=self.project_query)
        self.project_search_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.search_contents = tk.BooleanVar(value=True)
        ttk.Checkbutton(panel, text="File contents", variable=self.search_contents).pack(side="left")
        self.project_search_button = ttk.Button(panel, text="Search", command=self.run_project_search)
        self.project_search_button.pack(side="right")
        self.project_search_entry.bind("<Return>", lambda event: self.project_search_button.invoke())
        results = ttk.Frame(self.project_search_tab)
        results.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(results, orient="vertical")
        scroll.pack(side="right", fill="y")
        self.search_tree = ttk.Treeview(results, columns=("line", "text"), show="tree headings",
                                        selectmode="extended", yscrollcommand=scroll.set)
        self.search_tree.heading("#0", text="File")
        self.search_tree.heading("line", text="Line")
        self.search_tree.heading("text", text="Match")
        self.search_tree.column("#0", width=180, minwidth=120)
        self.search_tree.column("line", width=46, stretch=False)
        self.search_tree.column("text", width=210, minwidth=85)
        self.search_tree.pack(side="left", fill="both", expand=True)
        scroll.configure(command=self.search_tree.yview)
        self.search_attach = ttk.Button(self.project_search_tab, text="Attach selected files", command=self.attach_search)
        self.search_attach.pack(anchor="e", pady=(7, 0))
        self.search_tree.bind("<<TreeviewSelect>>", lambda event: self.update_controls())

    def build_composer(self, body):
        footer = ttk.Frame(body)
        footer.pack(side="bottom", fill="x", before=self.tabs)
        self.composer = ttk.Frame(footer)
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
        self.context_menu.add_checkbutton(label="Share project filenames", variable=self.share_index,
                                          command=self.save_project)
        self.context_menu.add_checkbutton(label="Include command output in next message", variable=self.share_output)
        self.context_menu.add_checkbutton(label="Include imported messages in next message", variable=self.share_import)
        self.context_menu.add_separator()
        self.context_menu.add_command(label="View attached files...", command=self.show_attached_files)
        self.context_menu.add_command(label="Clear attached files", command=self.clear_and_save_files)
        self.context_menu.add_separator()
        self.context_menu.add_checkbutton(label="Search the web", variable=self.search_web,
                                          command=lambda: self.select_chat_source(self.search_web))
        self.context_menu.add_checkbutton(label="Use GitHub repository", variable=self.share_github,
                                          command=lambda: self.select_chat_source(self.share_github))
        self.submit = ttk.Button(row, text="Send", style="Accent.TButton", command=self.submit_edit)
        self.submit.pack(side="right")
        self.stop_reply_button = ttk.Button(row, text="Stop reply", command=self.stop_reply)
        self.task_checkbox = ttk.Checkbutton(row, text="Project task", variable=self.task_mode,
                                            command=self.toggle_task_mode)
        self.research_checkbox = ttk.Checkbutton(row, text="Research", variable=self.research_web,
                                                 command=lambda: self.select_chat_source(self.research_web))
        self.continue_button = ttk.Button(row, text="Continue task", style="Accent.TButton",
                                          command=self.resume_task)
        self.stop_button = ttk.Button(row, text="Stop task", command=self.stop_task)

        self.status = tk.StringVar(value="Sign in to chat or work on a project.")
        ttk.Label(footer, textvariable=self.status, wraplength=495, justify="left",
                  style="Muted.TLabel").pack(fill="x", pady=(7, 0))
        self.prompt.bind("<Return>", self.send_shortcut)
        self.prompt.bind("<Control-Return>", self.send_shortcut)
        self.prompt.bind("<Shift-Return>", self.newline_shortcut)
        for option in (self.share_index, self.share_output, self.share_import,
                       self.search_web, self.research_web, self.share_github):
            option.trace_add("write", self.refresh_context)

    def select_chat_source(self, selected):
        if selected.get():
            for option in (self.search_web, self.research_web, self.share_github):
                if option is not selected:
                    option.set(False)

    @staticmethod
    def popup_menu(button):
        menu = tk.Menu(button, tearoff=False)
        button.configure(menu=menu)
        return menu

    def text_view(self, parent, height, wrap="word", fixed=False, editable=False, flat=False):
        view = ScrolledText(
            parent, height=height, wrap=wrap, state="normal" if editable else "disabled",
            relief="flat", borderwidth=0, highlightthickness=0 if flat else 1,
            padx=10, pady=6,
            font="TkFixedFont" if fixed else self.ui_font, undo=editable,
        )
        self.theme.refresh_widgets(view.frame)
        return view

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
            if self.draft_key:
                if self.draft_after is not None:
                    self.window.after_cancel(self.draft_after)
                self.draft_after = self.window.after(300, self.flush_draft)

    def flush_draft(self):
        if self.draft_after is not None:
            self.window.after_cancel(self.draft_after)
            self.draft_after = None
        if self.draft_key is None:
            return
        text = self.prompt.get("1.0", "end-1c")
        if text != self.draft_value:
            try:
                self.conversations.save_draft(*self.draft_key, text)
                self.draft_value = text
            except sqlite3.Error:
                self.status.set("The draft could not be saved on this PC.")

    def load_draft(self):
        self.draft_key = None
        self.draft_value = ""
        if self.session:
            self.draft_key = (self.session.account.client_id, self.conversation_scope(), self.active_thread())
            try:
                self.draft_value = self.conversations.draft(*self.draft_key)
            except sqlite3.Error:
                self.status.set("The saved draft could not be loaded.")
        self.prompt.delete("1.0", "end")
        if self.draft_value:
            self.prompt.insert("1.0", self.draft_value)
        self.prompt.edit_reset()
        self.prompt.edit_modified(False)
        self.update_prompt_hint()

    def sent_draft(self, message):
        if self.prompt.get("1.0", "end-1c").strip() == message:
            return self.draft_value
        return None

    def clear_sent_prompt(self):
        self.draft_value = ""
        self.prompt.delete("1.0", "end")
        self.prompt.edit_reset()
        self.update_prompt_hint()

    def view_changed(self, event=None):
        active = self.tabs.select()
        title = {str(self.review): "Review proposed changes", str(self.git_tab): "Project changes",
                 str(self.project_search_tab): "Search project",
                 str(self.chat_search_tab): "Search chats",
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
        chat_ready = signed_in and not self.busy
        has_project = self.project_folder is not None
        ready = chat_ready and has_project
        desktop_ready = desktop.available() and not self.busy
        combinations = [
            (self.account, not self.busy), (self.model, signed_in and not self.busy),
            (self.thinking, chat_ready and len(self.thinking["values"]) > 1),
            (self.edit_picker, bool(self.edits or self.moves) and not self.busy),
            (self.recent_picker, signed_in and not self.busy and bool(self.recent_folders)),
        ]
        for widget, enabled in combinations:
            widget.configure(state="readonly" if enabled else "disabled")
        buttons = [
            (self.connect, not self.busy),
            (self.cancel, self.signing_in),
            (self.folder_button, not self.busy),
            (self.general_button, (has_project or self.history_scope is not None) and not self.busy),
            (self.tools_button, not self.busy),
            (self.file_button, (has_project or signed_in) and not self.busy and not self.organize_mode),
            (self.context_button, chat_ready),
            (self.submit, chat_ready and self.task_run is None),
            (self.task_checkbox, ready and self.task_run is None),
            (self.research_checkbox, chat_ready and not has_project),
            (self.apply, bool(self.edits or self.moves) and signed_in and not self.busy),
            (self.skip_edit, bool(self.edits or self.moves) and signed_in and not self.busy),
            (self.undo, ready and bool(self.undo_rows)),
            (self.new_thread_button, chat_ready),
            (self.chats_button, chat_ready),
            (self.thread_search, chat_ready),
            (self.older_button, chat_ready and self.has_earlier),
            (self.latest_button, chat_ready and self.has_later),
            (self.chat_search_button, chat_ready),
            (self.find_chats_button, chat_ready),
            (self.open_hit_button, chat_ready and bool(self.chat_result_tree.selection())),
            (self.add_suggested, ready and bool(self.suggested)),
            (self.run_command, ready and self.suggested_command is not None and not self.edits and not self.suggested),
            (self.skip_action_button, ready and (bool(self.suggested) or self.suggested_command is not None)),
            (self.welcome_button, not self.busy),
            (self.output_button, self.live_command is not None or bool(self.command_output)),
            (self.stop_command_button, self.live_command is not None and not self.live_command.is_set()),
            (self.project_search_button, has_project and not self.busy),
            (self.search_attach, ready and bool(self.search_tree.selection()) and not self.organize_mode),
        ]
        for widget, enabled in buttons:
            widget.state(["!disabled"] if enabled else ["disabled"])
        for widget in self.git_commands:
            widget.state(["!disabled"] if self.project_folder is not None and not self.busy else ["disabled"])
        selected = chat_ready and self.active_thread() is not None
        self.chats_menu.entryconfigure(0, state="normal" if chat_ready else "disabled")
        for entry in (2, 3, 5, 6, 7):
            self.chats_menu.entryconfigure(entry, state="normal" if selected else "disabled")
        self.chats_menu.entryconfigure(7, label="Unpin chat" if self.active_thread() in self.pinned_threads else "Pin chat")
        self.tools_menu.entryconfigure(0, state="normal" if has_project else "disabled")
        self.tools_menu.entryconfigure(1, state="normal" if self.command_output else "disabled")
        self.tools_menu.entryconfigure(2, state="normal" if ready and not self.task_run else "disabled")
        self.tools_menu.entryconfigure(4, state="normal" if desktop_ready and has_project else "disabled")
        for entry in (5, 6):
            self.tools_menu.entryconfigure(entry, state="normal" if desktop_ready else "disabled")
        self.tools_menu.entryconfigure(7, state="normal" if has_project and not self.busy else "disabled")
        self.tools_menu.entryconfigure("Connect GitHub...", state="normal" if chat_ready else "disabled")
        self.context_menu.entryconfigure(0, state="normal" if has_project else "disabled")
        self.context_menu.entryconfigure(1, state="normal" if self.command_output and not self.organize_mode else "disabled")
        self.context_menu.entryconfigure(2, state="normal" if self.imported_thread and not self.organize_mode else "disabled")
        self.context_menu.entryconfigure(4, state="normal" if self.files else "disabled")
        self.context_menu.entryconfigure(5, state="normal" if self.files else "disabled")
        self.context_menu.entryconfigure(7, state="normal" if not has_project else "disabled")
        self.context_menu.entryconfigure(8, state="normal" if self.github_repository and not has_project else "disabled")
        self.skip_action_menu.entryconfigure(0, state="normal" if self.suggested else "disabled")
        self.skip_action_menu.entryconfigure(1, state="normal" if self.suggested_command is not None else "disabled")
        pending = len(self.edits) + len(self.moves) + bool(self.suggested) + bool(self.suggested_command)
        self.review_button.configure(text="Review ({})".format(pending) if pending else "Review")
        self.review_button.state(["!disabled"] if pending or self.undo_rows else ["disabled"])
        self.run_command.configure(text="Review plugin" if self.suggested_plugin else "Review command")
        self.undo.configure(text="Undo last move" if self.undo_rows and "move" in self.undo_rows[0][2]
                            else "Undo last save")
        if len(self.moves) > 1 and ready:
            self.review_moves_button.pack(side="left", padx=(0, 6))
        else:
            self.review_moves_button.pack_forget()
        for widget, visible in ((self.older_button, self.has_earlier), (self.latest_button, self.has_later)):
            if visible:
                widget.pack(side="left", padx=(0, 5))
            else:
                widget.pack_forget()
        if self.has_earlier or self.has_later:
            if not self.history_nav.winfo_manager():
                self.history_nav.pack(anchor="center", pady=(0, 5), before=self.welcome.master)
        else:
            self.history_nav.pack_forget()
        self.update_account_controls()
        self.update_task_controls()
        self.refresh_context()

    def toggle_task_mode(self):
        if self.task_mode.get():
            self.previous_index_option = self.share_index.get()
            self.share_index.set(True)
            self.status.set("Project tasks use filenames to find files and pause for your approval.")
        else:
            self.organize_mode = False
            self.share_index.set(self.previous_index_option)
            self.status.set("Ready.")
        self.update_controls()

    def update_task_controls(self):
        visible = self.task_checkbox if self.project_folder else self.research_checkbox
        hidden = self.research_checkbox if self.project_folder else self.task_checkbox
        hidden.pack_forget()
        if not visible.winfo_manager():
            visible.pack(side="left", padx=(0, 5), after=self.context_button)
        if self.task_run:
            self.submit.pack_forget()
            self.stop_reply_button.pack_forget()
            self.stop_button.pack(side="right")
            if self.task_run.paused and not self.busy:
                self.continue_button.pack(side="right", padx=(0, 6))
            else:
                self.continue_button.pack_forget()
        elif self.live_reply:
            self.submit.pack_forget()
            self.stop_button.pack_forget()
            self.continue_button.pack_forget()
            self.stop_reply_button.pack(side="right")
        else:
            self.stop_button.pack_forget()
            self.continue_button.pack_forget()
            self.stop_reply_button.pack_forget()
            self.submit.pack(side="right")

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
        if self.organize_mode:
            labels.append("Organize files")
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
        if not self.project_folder:
            if self.research_web.get():
                labels.append("Multi-source web research")
            elif self.search_web.get():
                labels.append("Web search on")
            if self.share_github.get() and self.github_repository:
                labels.append("GitHub: " + self.github_repository.name)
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
        self.poll_callback = None
        self.poll_reply()
        if self.live_command is not None:
            chunks = []
            while True:
                try:
                    chunks.append(self.command_events.get_nowait())
                except queue.Empty:
                    break
            if chunks:
                self.terminal.configure(state="normal")
                self.terminal.insert("end", "".join(chunks))
                self.terminal.see("end")
                self.terminal.configure(state="disabled")
        try:
            finish, result, error = self.results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.busy = self.signing_in = False
            try:
                if error:
                    if self.live_command is not None:
                        self.live_command = None
                        if self.task_run:
                            self.task_run.paused = True
                            self.save_project()
                    step_failed = self.task_run and self.task_run.requesting
                    if step_failed:
                        self.task_run.requesting = False
                        self.task_run.paused = True
                    if self.pending_prompt or step_failed:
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
        if self.close_requested and self.live_command is None:
            self.close()
        else:
            self.poll_callback = self.window.after(70, self.poll)

    def stop_command(self):
        if self.live_command is not None:
            self.live_command.set()
            self.status.set("Stopping the command…")
            self.update_controls()

    def close(self):
        self.flush_draft()
        if self.live_command is not None:
            self.close_requested = True
            self.stop_command()
        else:
            if self.live_reply is not None:
                self.stop_reply()
            if self.poll_callback is not None:
                self.window.after_cancel(self.poll_callback)
                self.poll_callback = None
            self.window.destroy()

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
            self.update_thinking_levels()
            self.load_accounts(self.session.account)
            if not old_session or old_session.account.client_id != self.session.account.client_id:
                self.history_scope = None
                self.github_repository = None
                self.share_github.set(False)
                self.clear_files()
                self.show_chat_matches([])
                self.chat_query.set("")
            self.load_recent_projects()
            if self.project_folder is None and self.history_scope is None:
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
        self.github_repository = None
        self.share_github.set(False)
        self.model_ids.clear()
        self.model.set("")
        self.model["values"] = ()
        self.changing_account = False
        self.plan_text.set("")
        self.model.set("Choose a model")
        self.update_thinking_levels()
        self.history_scope = None
        self.clear_files()
        self.show_chat_matches([])
        self.chat_query.set("")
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
        self.moves = {}
        self.plan_id = None
        self.suggested = []
        self.suggested_command = None
        self.suggested_plugin = None
        self.summary.set("Proposed edits will appear here")
        self.refresh_review()

    def active_thread(self):
        return self.selected_thread

    def save_project(self, entries=(), sent_draft=None):
        root, thread = self.project_folder, self.active_thread()
        if not root or not thread:
            return True
        try:
            data = None
            if self.task_run or self.edits or self.moves or self.suggested or self.suggested_command:
                data = {
                    "task": asdict(self.task_run) if self.task_run else None,
                    "plan": self.plan_id,
                    "files": [path.relative_to(root).as_posix() for path in self.files],
                    "discover": self.share_index.get(),
                    "edits": [[name, workspace_state.pack_snapshot(root, self.snapshots[name]), text]
                              for name, text in self.edits.items()],
                    "moves": [[name, workspace_state.pack_move(root, move)] for name, move in self.moves.items()],
                    "read": self.suggested,
                    "command": self.suggested_command,
                    "plugin": self.suggested_plugin,
                    "summary": self.summary.get(),
                }
            self.conversations.save_checkpoint(thread, data, entries, sent_draft)
            return True
        except (sqlite3.Error, ValueError) as error:
            self.status.set("Could not save project progress. {}".format(error))
            return False

    def restore_project(self):
        thread, root = self.active_thread(), self.project_folder
        if not thread or not root:
            return
        try:
            saved = self.conversations.checkpoint(thread)
            plan = saved["plan"] if saved else None
            resolved, uncertain, self.undo_rows = self.journal.restore(thread, root, plan)
            if saved:
                self.plan_id = plan
                self.files = [workspace_state.local_path(root, name) for name in saved["files"]]
                self.share_index.set(saved["discover"])
                self.summary.set(saved["summary"])
                self.suggested = saved["read"]
                self.suggested_command = saved["command"]
                self.suggested_plugin = saved.get("plugin")
                if saved["task"]:
                    self.task_run = ProjectTask(**saved["task"])
                    self.task_run.requesting = False
                    self.task_mode.set(True)
                    self.organize_mode = self.task_run.organizing
                    self.organization_thread = thread if self.organize_mode else None
                    if self.task_run.model not in self.model_ids.values():
                        self.task_run.model = self.model_ids.get(self.model.get(), self.task_run.model)
                consumed = {name for name, phase in resolved.items() if phase in ("applied", "undone")}
                pending = {}
                for name, snapshot, text in saved["edits"]:
                    if name not in consumed:
                        self.snapshots[name] = workspace_state.unpack_snapshot(root, snapshot)
                        self.edits[name] = text
                    else:
                        pending[name] = "Saved"
                for name, move in saved["moves"]:
                    if name not in consumed:
                        self.moves[name] = workspace_state.unpack_move(root, move)
                    else:
                        pending[name] = "Moved"
                if self.task_run:
                    self.task_run.paused = not (self.edits or self.moves or self.suggested or self.suggested_command)
                    for name, action in pending.items():
                        if resolved[name] == "applied":
                            self.task_run.actions.append("{} {} before reopening the conversation.".format(action, name))
                self.refresh_review()
                self.save_project()
                self.status.set("Project progress restored. Review pending actions or continue the task.")
            if uncertain:
                self.status.set("An interrupted action needs review. Check the affected files before continuing.")
        except (OSError, RuntimeError, TypeError, ValueError, KeyError, sqlite3.Error) as error:
            self.status.set("Could not restore project progress. {}".format(error))

    def conversation_scope(self):
        return self.project_folder or self.history_scope or GENERAL_CHAT

    def load_threads(self, active=None):
        self.threads = {}
        self.pinned_threads = set()
        if self.session:
            account, scope = self.session.account.client_id, self.conversation_scope()
            rows = self.conversations.list(account, scope)
            self.threads = dict(rows)
            self.pinned_threads = self.conversations.pins(account, scope)
        self.selected_thread = active if active in self.threads else next(iter(self.threads), None)
        self.filter_threads()
        self.switch_thread()

    def filter_threads(self, *args):
        displayed = self.thread_picker.get_children()
        if displayed:
            self.thread_picker.delete(*displayed)
        query = self.thread_query.get().strip().casefold()
        for identifier, title in sorted(self.threads.items(), key=lambda item: item[0] not in self.pinned_threads):
            if query in title.casefold():
                if identifier in self.pinned_threads:
                    title = "★ " + title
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
        self.flush_draft()
        self.task_run = None
        if self.organize_mode and self.selected_thread != self.organization_thread:
            self.organize_mode = False
            self.task_mode.set(False)
            self.share_index.set(self.previous_index_option)
        self.pending_prompt = ""
        self.reset_review()
        self.load_draft()
        self.command_output = ""
        self.undo_rows = []
        self.share_output.set(False)
        self.share_import.set(False)
        self.files = []
        self.search_web.set(False)
        self.research_web.set(False)
        self.share_github.set(False)
        self.imported_thread = self.conversations.is_imported(self.selected_thread)
        self.restore_project()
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

    def show_thread(self, *, anchor=None, query=""):
        thread = self.active_thread()
        rows = []
        self.has_later = False
        if anchor is not None:
            rows, self.has_earlier, self.has_later = self.conversations.around(thread, anchor)
        if not rows:
            rows = self.conversations.page(thread, limit=51) if thread else []
            self.has_earlier = len(rows) > 50
            rows = rows[-50:]
        self.earliest_entry = rows[0][0] if rows else None
        self.update_thread_heading()
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        if rows or self.pending_prompt or (self.task_run and self.task_run.requesting):
            self.welcome.place_forget()
            hit = self.write_history(rows, anchor, query)
            if self.pending_prompt:
                self.write_messages("end-1c", [(None, "You", self.pending_prompt)])
            if self.live_reply and self.live_reply.text:
                self.write_messages("end-1c", [(None, "Assistant", self.live_reply.text)])
            elif self.pending_prompt or (self.task_run and self.task_run.requesting):
                self.transcript.insert("end-1c", "Waiting for a response...\n", "activity")
            self.transcript.see(hit or "end")
        else:
            self.show_welcome()
        self.transcript.configure(state="disabled")

    def update_thread_heading(self):
        heading = self.threads.get(self.active_thread(), "New chat")
        if self.imported_thread:
            heading += " · Imported"
        if self.history_scope:
            heading += " · Saved history"
        self.thread_heading.set(heading)

    def show_welcome(self):
        self.welcome.place(relx=0.5, rely=0.42, anchor="center", relwidth=0.92)
        if not self.session:
            self.welcome_title.set("Work on your project")
            self.welcome_hint.set("Sign in with your ChatGPT account to start a conversation.")
            self.welcome_button.configure(text="Continue with ChatGPT", command=self.login)
        elif not self.project_folder:
            self.welcome_title.set("What’s on your mind?")
            self.welcome_hint.set("Ask a question or attach a document or image. Open a project to work on files.")
            self.welcome_button.configure(text="Start typing", command=self.prompt.focus_set)
        else:
            self.welcome_title.set("What are you working on?")
            self.welcome_hint.set("Ask a question or describe a change. Attach project files if the assistant needs them.")
            self.welcome_button.configure(text="Start typing", command=self.prompt.focus_set)

    def write_messages(self, position, rows):
        chunks = []
        for _, role, text in rows:
            align = "user" if role == "You" else "assistant" if role == "Assistant" else "activity"
            tags = ("message", align)
            chunks.extend((role + "\n", ("speaker", align)))
            cursor = 0
            if role == "Assistant":
                for match in SOURCE_LINK.finditer(text):
                    link = match.group().rstrip(".,;!?")
                    unmatched = link.count(")") - link.count("(")
                    trailing = len(link) - len(link.rstrip(")"))
                    if unmatched > 0 and trailing:
                        link = link[:-min(unmatched, trailing)]
                    chunks.extend((text[cursor:match.start()], tags, link, (*tags, "source_link")))
                    cursor = match.start() + len(link)
            chunks.extend((text[cursor:] + "\n", tags))
        if chunks:
            self.transcript.insert(position, *chunks)

    def open_reply_link(self, event):
        widget = self.transcript
        index = widget.index("@{},{}".format(event.x, event.y))
        link = widget.tag_prevrange("source_link", index + " + 1 chars")
        if link and widget.compare(index, "<", link[1]) and widget.compare(index, ">=", link[0]):
            webbrowser.open(widget.get(*link))

    def write_history(self, rows, anchor, query):
        index = next((i for i, row in enumerate(rows) if row[0] == anchor), None)
        if index is None:
            self.write_messages("end-1c", rows)
            return None
        self.write_messages("end-1c", rows[:index])
        start = self.transcript.index("end-1c")
        self.write_messages("end-1c", rows[index:index + 1])
        end = self.transcript.index("end-1c")
        self.write_messages("end-1c", rows[index + 1:])
        size = tk.IntVar(value=0)
        body = self.transcript.index("{} + 1 lines linestart".format(start))
        hit = self.transcript.search(query, body, stopindex=end, nocase=True, count=size) if query else ""
        if hit and size.get():
            self.transcript.tag_add("search_hit", hit, "{} + {} chars".format(hit, size.get()))
        else:
            hit = start
            self.transcript.tag_add("search_hit", start, "{} lineend".format(start))
        return hit

    def show_latest(self):
        self.show_thread()
        self.update_controls()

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
        if self.organize_mode:
            self.organize_mode = False
            self.task_mode.set(False)
            self.share_index.set(self.previous_index_option)
        self.selected_thread = None
        self.thread_query.set("")
        self.switch_thread()
        self.status.set("Ready for a new chat.")
        self.prompt.focus_set()

    def delete_thread(self):
        if messagebox.askyesno("Delete conversation", "Delete this conversation from this PC?", parent=self.window):
            try:
                with self.journal.locked():
                    self.conversations.delete(self.active_thread())
                self.draft_key = None
                self.load_threads()
            except (sqlite3.Error, RuntimeError) as error:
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
                self.update_thread_heading()
            except sqlite3.Error as error:
                self.status.set(str(error))

    def toggle_pin(self):
        thread = self.active_thread()
        pin = thread not in self.pinned_threads
        try:
            self.conversations.pin(thread, pin)
            if pin:
                self.pinned_threads.add(thread)
            else:
                self.pinned_threads.discard(thread)
            self.filter_threads()
            self.update_controls()
            self.status.set("Chat pinned." if pin else "Chat unpinned.")
        except sqlite3.Error as error:
            self.status.set(str(error))

    def open_chat_search(self):
        self.tabs.select(self.chat_search_tab)
        self.chat_search_entry.focus_set()

    def find_chats(self):
        account = self.session.account.client_id
        query = self.chat_query.get().strip()
        folder = self.conversation_scope() if self.chat_scope_only.get() else None

        def show(matches):
            self.match_query = query
            self.show_chat_matches(matches)
            if matches:
                self.status.set("{} saved chat matches. Open a match to see it in context.".format(len(matches)))
            else:
                self.status.set("No saved chats matched the search.")

        self.work("Searching chats on this PC…", lambda: self.conversations.search(account, query, folder), show)

    def show_chat_matches(self, matches):
        children = self.chat_result_tree.get_children()
        if children:
            self.chat_result_tree.delete(*children)
        self.chat_matches.clear()
        for match in matches:
            folder = "General chat" if match.folder == GENERAL_CHAT else Path(match.folder).name or match.folder
            row = self.chat_result_tree.insert(
                "", "end", text=match.title, values=(folder, "{} · {}".format(match.role, match.excerpt)),
            )
            self.chat_matches[row] = match

    def open_chat_match(self):
        selection = self.chat_result_tree.selection()
        if not selection:
            return
        match = self.chat_matches.get(selection[0])
        if not match:
            return
        current = os.path.normcase(str(self.conversation_scope()))
        if match.folder == current:
            if self.active_thread() != match.thread:
                self.load_threads(match.thread)
        elif match.folder == GENERAL_CHAT:
            self.open_general_chat(active=match.thread)
        elif Path(match.folder).is_dir():
            self.open_project(match.folder, active=match.thread)
        else:
            self.open_general_chat(active=match.thread, archive=match.folder)
        if self.active_thread() != match.thread:
            self.status.set("This conversation is no longer available.")
            return
        self.tabs.select(self.chat_tab)
        self.show_thread(anchor=match.entry, query=self.match_query)
        self.update_controls()
        if self.history_scope:
            self.status.set("Opened saved history. The original project folder is unavailable.")
        else:
            self.status.set("Opened the matching chat message." if match.entry is not None else "Opened the matching chat.")

    def export_conversation(self):
        thread = self.active_thread()
        path = filedialog.asksaveasfilename(
            parent=self.window, title="Export transcript", initialfile="conversation.md", defaultextension=".md",
            filetypes=(("Markdown", "*.md"), ("Plain text", "*.txt")),
        )
        if not path:
            return
        destination = Path(path)

        def write():
            fd, temporary = tempfile.mkstemp(prefix=".conversation-", dir=str(destination.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    self.conversations.transcript(thread, stream, markdown=destination.suffix.lower() == ".md")
                os.replace(temporary, destination)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)

        self.work("Exporting the transcript…", write,
                  lambda result: self.status.set("Saved " + destination.name))

    def copy_latest_reply(self):
        try:
            answer = self.conversations.latest_reply(self.active_thread())
            if not answer:
                self.status.set("This conversation has no assistant reply yet.")
                return
            self.window.clipboard_clear()
            self.window.clipboard_append(answer)
            self.status.set("Copied the latest reply.")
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
        destination = "this project" if self.project_folder else "General chat"
        ttk.Label(panel, text="Choose conversations for " + destination, style="Side.TLabel").pack(anchor="w")
        ttk.Label(
            panel, text="Imported messages stay on this PC unless you choose to include them in a request.",
            wraplength=470, justify="left",
        ).pack(anchor="w", pady=(4, 8))
        listing = ttk.Frame(panel)
        listing.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(listing)
        scroll.pack(side="right", fill="y")
        choices = tk.Listbox(listing, selectmode="extended", exportselection=False, yscrollcommand=scroll.set)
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
        self.theme.refresh_widgets(dialog)
        dialog.grab_set()
        choices.focus_set()
        self.window.wait_window(dialog)
        if not selected:
            self.status.set("Import cancelled.")
            return
        account = self.session.account.client_id
        folder = self.conversation_scope()

        def imported(added):
            self.thread_query.set("")
            self.load_threads(added[0] if added else self.active_thread())
            duplicates = len(selected) - len(added)
            self.status.set("Imported {} conversations. {} already here.".format(len(added), duplicates))

        self.work("Saving conversations on this PC…",
                  lambda: self.conversations.import_chats(account, folder, selected), imported)

    def load_recent_projects(self):
        self.recent_folders = self.conversations.recent_projects(self.session.account.client_id) if self.session else []
        self.recent_picker["values"] = self.recent_folders
        if self.project_folder:
            self.recent_picker.set(self.project_folder.name or str(self.project_folder))
        elif self.history_scope:
            self.recent_picker.set("Saved project history")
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

    def open_general_chat(self, *, active=None, archive=None):
        self.project_folder = None
        self.history_scope = archive
        self.organize_mode = False
        self.task_mode.set(False)
        self.share_index.set(False)
        self.thread_query.set("")
        self.load_recent_projects()
        self.load_threads(active)
        self.status.set("Saved project chats opened." if archive else "General chat is ready.")
        self.prompt.focus_set()

    def open_project(self, selected, *, active=None):
        folder = Path(selected)
        if not folder.is_dir():
            self.status.set("That folder is unavailable. Choose another project folder.")
            self.load_recent_projects()
            return
        try:
            if self.session:
                self.conversations.remember_project(self.session.account.client_id, folder)
            self.project_folder = folder
            self.history_scope = None
            self.show_search_results([])
            self.organize_mode = False
            self.search_web.set(False)
            self.set_text(self.git_output, "")
            self.clear_files()
            self.task_mode.set(False)
            self.share_index.set(False)
            self.thread_query.set("")
            self.load_recent_projects()
            self.load_threads(active)
            if not (self.task_run or self.edits or self.moves or self.suggested or self.suggested_command):
                self.status.set("Choose files, share filenames for discovery, or start with a question.")
            self.update_controls()
        except sqlite3.Error as error:
            self.status.set(str(error))

    def clear_files(self):
        self.files = []
        self.update_controls()

    def clear_and_save_files(self):
        self.clear_files()
        self.save_project()

    def check_setup(self):
        python_version = ".".join(str(part) for part in sys.version_info[:3])
        tk_version = self.window.tk.call("info", "patchlevel")
        account_status = "Signed in" if self.session else "Signed out"
        folder = self.project_folder

        def check():
            try:
                service.get_json(service.ISSUER + "/.well-known/openid-configuration")
                connection = "Reached OpenAI over HTTPS"
            except service.ServiceError as error:
                connection = str(error)
            return "\n".join((
                platform.system() + " " + platform.release(),
                "Python {} · Tk {}".format(python_version, tk_version),
                "ChatGPT account · " + account_status,
                "Project folder · " + (str(folder) if folder else "None selected"),
                "Connection · " + connection,
            ))

        def show(result):
            self.status.set("Setup check finished.")
            messagebox.showinfo("Setup check", result, parent=self.window)

        self.work("Checking Python, Tk, and the OpenAI connection…", check, show)

    def begin_organizing(self):
        self.new_thread()
        self.organize_mode = True
        self.organization_thread = None
        self.task_mode.set(True)
        self.previous_index_option = self.share_index.get()
        self.share_index.set(True)
        self.clear_files()
        self.show_thread()
        self.status.set("Describe how to organize the folder. The planner gets filenames only.")
        self.prompt.focus_set()

    def show_attached_files(self):
        names = [
            path.relative_to(self.project_folder).as_posix() if self.project_folder else path.name
            for path in self.files
        ]
        messagebox.showinfo("Attached files", "\n".join(names), parent=self.window)

    def open_in_explorer(self):
        self.launch_desktop_item(self.project_folder)

    def connect_github(self):
        dialog = tk.Toplevel(self.window)
        dialog.title("Connect GitHub")
        dialog.transient(self.window)
        dialog.resizable(False, False)
        panel = ttk.Frame(dialog, padding=15)
        panel.pack(fill="both", expand=True)
        old = self.github_repository
        name = tk.StringVar(value=old.name if old else "")
        token = tk.StringVar(value=old.token if old else "")
        hint = tk.StringVar()
        ttk.Label(panel, text="Repository URL or owner/repository").pack(anchor="w")
        name_entry = ttk.Entry(panel, textvariable=name, width=49)
        name_entry.pack(fill="x", pady=(3, 10))
        ttk.Label(panel, text="Personal access token for code search or private access").pack(anchor="w")
        ttk.Entry(panel, textvariable=token, show="*").pack(fill="x", pady=(3, 6))
        ttk.Label(panel, text="Public repositories work with a blank token. The token stays in memory. "
                  "When GitHub is enabled in General chat, the model can read the selected repository.",
                  wraplength=405, justify="left").pack(anchor="w")
        ttk.Button(panel, text="Create a read-only token…", command=lambda: webbrowser.open(
            "https://github.com/settings/personal-access-tokens/new"
        )).pack(anchor="w", pady=(6, 0))
        ttk.Label(panel, textvariable=hint, wraplength=405, style="Muted.TLabel").pack(anchor="w", pady=5)

        def connect():
            try:
                repository = github_source.Repository(name.get(), token.get().strip())
            except ValueError as error:
                hint.set(str(error))
                return
            dialog.destroy()

            def verified(_):
                self.github_repository = repository
                if not self.project_folder:
                    self.share_github.set(True)
                    self.select_chat_source(self.share_github)
                self.status.set("Connected to {}. Use GitHub in General chat.".format(repository.name))

            self.work("Checking GitHub repository access…", repository.verify, verified)

        def disconnect():
            self.github_repository = None
            self.share_github.set(False)
            dialog.destroy()
            self.status.set("GitHub disconnected.")
            self.update_controls()

        actions = ttk.Frame(panel)
        actions.pack(fill="x", pady=(5, 0))
        if old:
            ttk.Button(actions, text="Disconnect", command=disconnect).pack(side="left")
        ttk.Button(actions, text="Cancel", command=dialog.destroy).pack(side="right")
        ttk.Button(actions, text="Connect", style="Accent.TButton", command=connect).pack(side="right", padx=6)
        dialog.bind("<Return>", lambda event: connect())
        dialog.bind("<Escape>", lambda event: dialog.destroy())
        self.theme.refresh_widgets(dialog)
        dialog.grab_set()
        name_entry.focus_set()

    def open_plugins(self):
        try:
            installed = self.plugins.load()
        except (OSError, ValueError) as error:
            self.status.set("Could not load local plugins. {}".format(error))
            return
        dialog = tk.Toplevel(self.window)
        dialog.title("Local plugins")
        dialog.transient(self.window)
        dialog.geometry("550x490")
        dialog.minsize(430, 380)
        panel = ttk.Frame(dialog, padding=14)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="Install a plugin JSON file to add a command to project work. "
                  "The assistant sees plugin names and descriptions. Commands run after your approval.",
                  wraplength=400, justify="left").pack(anchor="w", pady=(0, 8))
        listing = ttk.Frame(panel)
        listing.pack(fill="x")
        choices = tk.Listbox(listing, height=6, exportselection=False)
        choices.pack(side="left", fill="x", expand=True)
        scroll = ttk.Scrollbar(listing, command=choices.yview)
        scroll.pack(side="right", fill="y")
        choices.configure(yscrollcommand=scroll.set)
        details = self.text_view(panel, height=5, fixed=True)
        details.pack(pady=(8, 0), fill="both", expand=True)
        hint = tk.StringVar()
        ttk.Label(panel, textvariable=hint, style="Muted.TLabel", wraplength=400).pack(anchor="w", pady=5)
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=(5, 0))

        def selected():
            positions = choices.curselection()
            return tuple(installed.values())[positions[0]] if positions else None

        def show_details(event=None):
            plugin = selected()
            self.set_text(details, "{}\n\n{}".format(plugin.description, json.dumps(plugin.command, indent=2))
                          if plugin else "No plugin selected.")
            stage.state(["!disabled"] if plugin and self.can_stage_plugin() else ["disabled"])
            remove.state(["!disabled"] if plugin else ["disabled"])

        def refresh(identifier=None):
            choices.delete(0, "end")
            for position, plugin in enumerate(installed.values()):
                choices.insert("end", "{} ({})".format(plugin.name, plugin.id))
                if plugin.id == identifier:
                    choices.selection_set(position)
                    choices.see(position)
            if installed and not choices.curselection():
                choices.selection_set(0)
            show_details()

        def install():
            path = filedialog.askopenfilename(parent=dialog, title="Choose a plugin manifest",
                                              filetypes=(("Plugin manifest", "*.json"),))
            if not path:
                return
            try:
                plugin = self.plugins.install(Path(path))
                installed[plugin.id] = plugin
            except (OSError, ValueError) as error:
                hint.set(str(error))
                return
            refresh(plugin.id)
            hint.set("Installed " + plugin.name + ".")

        def uninstall():
            plugin = selected()
            if plugin:
                try:
                    self.plugins.remove(plugin.id)
                except (OSError, ValueError) as error:
                    hint.set(str(error))
                    return
                installed.pop(plugin.id)
                refresh()
                hint.set("Removed " + plugin.name + ".")

        def stage_selected():
            plugin = selected()
            if plugin and self.stage_plugin(plugin):
                dialog.destroy()
            else:
                hint.set(self.status.get())

        ttk.Button(row, text="Install JSON...", command=install).pack(side="left")
        remove = ttk.Button(row, text="Remove", command=uninstall)
        remove.pack(side="left", padx=5)
        ttk.Button(row, text="Close", command=dialog.destroy).pack(side="right")
        stage = ttk.Button(row, text="Stage for review", style="Accent.TButton", command=stage_selected)
        stage.pack(side="right", padx=5)
        choices.bind("<<ListboxSelect>>", show_details)
        dialog.bind("<Escape>", lambda event: dialog.destroy())
        if not self.can_stage_plugin():
            hint.set("Sign in, open a project, and finish any pending review to stage a plugin.")
        self.theme.refresh_widgets(dialog)
        refresh()
        dialog.grab_set()
        choices.focus_set()

    def can_stage_plugin(self):
        return bool(self.session and self.project_folder and not (
            self.busy or self.task_run or self.organize_mode or self.edits or self.moves
            or self.suggested or self.suggested_command
        ))

    def stage_plugin(self, plugin):
        if not self.can_stage_plugin():
            return False
        if not self.active_thread():
            try:
                draft = self.prompt.get("1.0", "end-1c")
                attachments = self.files
                thread = self.conversations.create(self.session.account.client_id, self.conversation_scope(),
                                                   plugin.name, draft=draft)
                self.draft_key = None
                self.load_threads(thread)
                self.files = attachments
            except sqlite3.Error as error:
                self.status.set(str(error))
                return False
        previous = self.plan_id, self.summary.get()
        self.plan_id = uuid4().hex
        self.suggested_command, self.suggested_plugin = list(plugin.command), plugin.id
        self.summary.set("Plugin: " + plugin.name)
        if not self.save_project():
            self.suggested_command = self.suggested_plugin = None
            self.plan_id, summary = previous
            self.summary.set(summary)
            return False
        self.tabs.select(self.review)
        self.update_controls()
        self.status.set("Review the plugin command before running it.")
        return True

    def open_local_item(self):
        self.choose_desktop_item()

    def request_administrator(self):
        self.choose_desktop_item(administrator=True)

    def choose_desktop_item(self, *, administrator=False):
        options = {"parent": self.window, "initialdir": str(self.project_folder or Path.home())}
        if administrator:
            options.update(title="Choose a program to run as administrator", filetypes=(("Windows programs", "*.exe"),))
        else:
            options["title"] = "Choose a file or program to open"
        selected = filedialog.askopenfilename(**options)
        if selected:
            self.launch_desktop_item(Path(selected), administrator=administrator)

    def launch_desktop_item(self, path, *, administrator=False):
        def complete(opened):
            if not opened:
                self.status.set("Administrator launch cancelled.")
            else:
                self.status.set("Opened {}.".format(path.name or str(path)))

        status = "Respond to Windows’ administrator prompt…" if administrator else "Opening in Windows…"
        self.work(status, lambda: desktop.open_item(path, administrator=administrator), complete)

    def show_git(self):
        self.tabs.select(self.git_tab)
        self.git_commands[0].invoke()

    def open_project_search(self):
        self.tabs.select(self.project_search_tab)
        self.project_search_entry.focus_set()

    def run_project_search(self):
        folder = self.project_folder
        query, contents = self.project_query.get(), self.search_contents.get()

        def show(results):
            self.show_search_results(results)
            self.status.set("{} local matches.".format(len(results)))

        self.work("Searching project files on this PC…",
                  lambda: project.search_project(folder, query, contents=contents), show)

    def show_search_results(self, results):
        existing = self.search_tree.get_children()
        if existing:
            self.search_tree.delete(*existing)
        self.search_results.clear()
        for name, line, snippet in results:
            identifier = self.search_tree.insert("", "end", text=name, values=(line or "", snippet))
            self.search_results[identifier] = name

    def attach_search(self):
        root = self.project_folder
        try:
            found = [project.relative_file(root, self.search_results[item]) for item in self.search_tree.selection()]
            selected = list(dict.fromkeys(self.files + found))
            project.read_project(root, selected)
        except (ValueError, OSError) as error:
            self.status.set(str(error))
            return
        self.files = selected
        if self.save_project():
            self.status.set("{} file(s) attached. Send a message to share them with ChatGPT.".format(len(selected)))
        self.tabs.select(self.chat_tab)
        self.prompt.focus_set()
        self.update_controls()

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
        names = filedialog.askopenfilenames(parent=self.window, initialdir=str(self.project_folder or Path.home()))
        if not names:
            return
        selected = list(dict.fromkeys(self.files + [Path(name) for name in names]))
        try:
            if self.project_folder:
                project.read_project(self.project_folder, selected)
            else:
                chat_files.attachment_parts(selected)
        except (ValueError, OSError) as error:
            self.status.set(str(error))
            return
        self.files = selected
        if self.project_folder and not self.save_project():
            return
        self.status.set("{} file(s) attached.".format(len(selected)))
        self.update_controls()
        self.tabs.select(self.chat_tab)
        self.prompt.focus_set()

    def submit_edit(self):
        objective = self.prompt.get("1.0", "end-1c").strip()
        if not objective:
            self.status.set("Describe the edit first.")
            return
        if len(objective) > 12_000:
            self.status.set("Shorten your request to 12,000 characters.")
            return
        if self.organize_mode and not self.share_index.get():
            self.status.set("Enable Share project filenames under Context to plan moves.")
            return
        model = self.model_ids[self.model.get()]
        try:
            if not self.active_thread():
                attachments = self.files
                source_options = (self.search_web, self.research_web, self.share_github)
                source_values = [option.get() for option in source_options]
                draft = self.prompt.get("1.0", "end-1c")
                thread = self.conversations.create(
                    self.session.account.client_id, self.conversation_scope(), objective.splitlines()[0][:80],
                    draft=draft,
                )
                self.draft_key = None
                if self.organize_mode:
                    self.organization_thread = thread
                self.load_threads(thread)
                self.files = attachments
                for option, value in zip(source_options, source_values):
                    option.set(value)
            else:
                self.flush_draft()
        except sqlite3.Error as error:
            self.status.set(str(error))
            return
        if not self.project_folder:
            self.request_chat(objective, model)
            return
        if self.task_mode.get():
            self.task_run = ProjectTask(objective, model, organizing=self.organize_mode, effort=self.selected_effort())
        self.request_step(objective, model, new_message=True)

    def request_chat(self, message, model):
        thread = self.active_thread()
        try:
            history = self.conversations.context(thread, include_imported=self.share_import.get())
        except sqlite3.Error as error:
            self.status.set(str(error))
            return
        session, paths, search = self.session, list(self.files), self.search_web.get()
        effort = self.selected_effort()
        research = self.research_web.get()
        repository = self.github_repository if self.share_github.get() else None
        reply = LiveReply(thread, message)

        def run():
            try:
                service.check_reply_cancelled(reply.cancelled)
                attachments = chat_files.attachment_parts(paths)
                answer = service.chat(
                    session, model, message, history=history, attachments=attachments, search=search,
                    on_delta=lambda text: reply.events.put(("delta", text)), cancelled=reply.cancelled, effort=effort,
                    research=research, github=repository,
                    on_progress=lambda text: reply.events.put(("progress", text)),
                )
                reply.events.put(("done", answer))
            except Exception as error:
                reply.events.put(("error", error))

        self.live_reply = reply
        self.busy = True
        self.pending_prompt = message
        self.tabs.select(self.chat_tab)
        self.show_thread()
        activity = "Waiting for a response…"
        if research:
            activity = "Preparing web research…"
        elif repository:
            activity = "Preparing GitHub request…"
        self.status.set(activity)
        self.update_controls()
        threading.Thread(target=run, daemon=True).start()

    def poll_reply(self, *, stopping=False):
        reply = self.live_reply
        if reply is None:
            return
        deltas = []
        while True:
            try:
                kind, value = reply.events.get_nowait()
            except queue.Empty:
                break
            if kind == "delta":
                deltas.append(value)
            elif kind == "progress":
                self.status.set(value)
            elif kind == "done":
                self.finish_reply(reply, value, "Response received.")
                return
            else:
                note = "Reply stopped." if stopping else "Reply interrupted."
                status = str(value) if isinstance(value, (service.ServiceError, ValueError, OSError)) else note
                self.finish_reply(reply, reply.text + "".join(deltas), status, note)
                return
        if stopping:
            self.finish_reply(reply, reply.text + "".join(deltas), "Reply stopped.", "Reply stopped.")
        elif deltas:
            self.show_reply_delta(reply, "".join(deltas))

    def show_reply_delta(self, reply, delta):
        first = not reply.text
        reply.text += delta
        if first:
            self.show_thread()
            self.status.set("Responding…")
            return
        at_bottom = self.transcript.yview()[1] >= 0.98
        self.transcript.configure(state="normal")
        self.transcript.insert("end-2c", delta, ("message", "assistant"))
        if at_bottom:
            self.transcript.see("end")
        self.transcript.configure(state="disabled")

    def finish_reply(self, reply, answer, status, note=None):
        self.live_reply = None
        self.pending_prompt = ""
        self.busy = False
        if answer.strip():
            entries = [("You", reply.message), ("Assistant", answer)]
            if note:
                entries.append(("Local action", note))
            sent = self.sent_draft(reply.message)
            try:
                self.conversations.append(reply.thread, *entries, sent_draft=sent)
                if sent is not None:
                    self.clear_sent_prompt()
            except sqlite3.Error:
                status = "The reply could not be saved to conversation history."
        self.share_import.set(False)
        self.show_thread()
        self.status.set(status)
        self.update_controls()

    def stop_reply(self):
        if self.live_reply:
            self.live_reply.cancelled.set()
            self.poll_reply(stopping=True)

    def request_step(self, objective, model, *, new_message=False):
        session = self.session
        folder = self.project_folder
        thread = self.active_thread()
        paths = list(self.files)
        discover = self.share_index.get()
        command_output = self.command_output if self.share_output.get() else ""
        task = self.task_run
        if task and task.organizing and not discover:
            task.paused = True
            self.status.set("Enable Share project filenames under Context to continue organizing.")
            self.update_controls()
            return
        try:
            history = self.conversations.context(thread, include_imported=self.share_import.get())
        except sqlite3.Error as error:
            if task:
                task.paused = True
            self.status.set(str(error))
            self.update_controls()
            return
        options = {"history": history, "command_output": command_output}
        effort = task.effort if task else self.selected_effort()
        if effort in service.thinking_levels(model) and effort != "auto":
            options["effort"] = effort
        if task:
            task.steps += 1
            task.requesting = True
            task.paused = False
            options["task_progress"] = task.actions[-32:]

        def ask():
            if task and task.organizing:
                names = project.project_index(folder, organizing=True)
                if not names:
                    return {}, "No eligible files were found in the selected folder.", {}, [], None, None, {}
                reply = service.propose(session, model, objective, {}, move_index=names, **options)
                summary, moves = project.parse_moves(reply, folder, names)
                return {}, summary, {}, [], None, None, moves
            snapshots = project.read_project(folder, paths)
            file_texts = {name: snapshot.text for name, snapshot in snapshots.items()}
            index = [name for name in project.project_index(folder) if name not in snapshots] if discover else []
            installed = self.plugins.load()
            reply = service.propose(session, model, objective, file_texts, index=index,
                                    local_plugins=[plugin.metadata() for plugin in installed.values()], **options)
            summary, edits, destinations, suggested, command = project.parse_proposal(
                reply, snapshots, root=folder, index=index, local_plugins=installed,
            )
            plugin_id = None
            if isinstance(command, plugins.Plugin):
                plugin_id, command = command.id, list(command.command)
            if command is not None:
                command = commands.validate(command)
            snapshots.update(destinations)
            return snapshots, summary, edits, suggested, command, plugin_id, {}

        def show(response):
            self.pending_prompt = ""
            if task and self.task_run is not task:
                self.show_thread()
                self.status.set("Project task stopped.")
                return
            snapshots, summary, edits, suggested, command, plugin_id, moves = response
            messages = [("You", objective)] if new_message else []
            messages.append(("Assistant", summary))
            self.snapshots, self.edits, self.suggested, self.suggested_command = snapshots, edits, suggested, command
            self.suggested_plugin = plugin_id
            self.moves = moves
            self.plan_id = uuid4().hex
            if task:
                task.requesting = False
                task.started = True
            self.summary.set(summary if len(summary) <= 320 else summary[:317] + "...")
            sent = self.sent_draft(objective) if new_message and (task or not self.suggested) else None
            self.share_output.set(False)
            self.share_import.set(False)
            self.refresh_review()
            actionable = self.edits or self.moves or self.suggested or self.suggested_command
            if task and not actionable:
                self.task_run = None
            saved = self.save_project(messages, sent)
            if saved and sent is not None:
                self.clear_sent_prompt()
            self.show_thread()
            if not saved:
                return
            if actionable:
                self.status.set("Open Review to approve the next action." if task else "Open Review to see the proposal.")
            else:
                self.status.set("Project task summary is in the chat." if task else "Response received.")

        self.reset_review()
        if not self.save_project():
            if task:
                task.requesting = False
                task.paused = True
            self.update_controls()
            return
        self.pending_prompt = objective if new_message else ""
        self.tabs.select(self.chat_tab)
        self.show_thread()
        label = "Project task · step {}".format(task.steps) if task else "Waiting for the model…"
        self.work(label, ask, show)

    def continue_task(self, action=None):
        task = self.task_run
        if task and action:
            task.actions.append(action)
        if not self.save_project() or not task or self.close_requested:
            return
        if self.edits or self.moves or self.suggested or self.suggested_command or task.paused or self.busy:
            return
        self.request_step(task.objective, task.model, new_message=not task.started)

    def resume_task(self):
        if self.task_run:
            self.task_run.paused = False
            self.continue_task()

    def stop_task(self):
        if not self.task_run:
            return
        requesting = self.task_run.requesting
        self.task_run = None
        self.pending_prompt = ""
        self.show_thread()
        if not self.save_project():
            self.update_controls()
            return
        if self.busy:
            state = "The pending response will be ignored." if requesting else "The approved local action can finish."
            self.status.set("Project task stopped. " + state)
        else:
            self.status.set("Project task stopped.")
        self.update_controls()

    def accept_suggested(self):
        names = self.suggested
        active_task = self.task_run is not None
        explanation = ("Share these files as the project task continues?" if active_task else
                       "Include these files with your selection for the next request?")
        if not messagebox.askyesno(
            "Add requested files",
            explanation + "\n\n" + "\n".join(names),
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
        if active_task:
            self.status.set("Requested files approved.")
            self.update_controls()
            self.continue_task("Approved reading " + ", ".join(names))
            return
        if not self.save_project():
            return
        self.status.set("Requested files added. Send the request to share them.")
        self.update_controls()
        self.tabs.select(self.chat_tab)
        self.prompt.focus_set()

    def approve_command(self):
        heading = "Run command on this PC"
        try:
            if self.suggested_plugin:
                plugin = self.plugins.load().get(self.suggested_plugin)
                if plugin is None or list(plugin.command) != self.suggested_command:
                    raise ValueError("This plugin changed or was removed. Skip it and stage it again if installed.")
                heading = "Run plugin: " + plugin.name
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
            heading,
            "Run this command with your Windows account permissions?\n\n"
            "Working folder: {}\n{}\n\nReview the executable and every argument. "
            "The program can access files and the network under your account.".format(folder, formatted),
            parent=self.window,
        ):
            return
        approved = self.suggested_command, self.suggested_plugin
        self.suggested_command = self.suggested_plugin = None
        if self.task_run:
            self.task_run.actions.append("Approved {}. No exit status was recorded yet.".format(Path(argv[0]).name))
        if not self.save_project():
            self.suggested_command, self.suggested_plugin = approved
            if self.task_run:
                self.task_run.actions.pop()
            return
        self.command_output = ""
        self.share_output.set(False)
        self.set_text(self.terminal, formatted + "\n\nRunning…")
        self.tabs.select(self.terminal_tab)
        stop = threading.Event()
        events = queue.Queue()
        self.command_events = events
        self.live_command = stop

        def complete(result):
            self.live_command = None
            self.command_output = formatted + "\n\n" + result
            self.set_text(self.terminal, self.command_output)
            self.tabs.select(self.terminal_tab)
            self.status.set("Command finished. Its output stays local unless you include it.")
            exit_summary = result.split("\n", 1)[0]
            action = "Ran {}. {}.".format(Path(argv[0]).name, exit_summary)
            self.conversations.append(thread, ("Local action", action))
            self.show_thread()
            if self.task_run and exit_summary != "Exit code 0":
                self.task_run.paused = True
                self.status.set("Check the output. Use Context to share it, then select Continue task.")
            self.continue_task(action)

        self.work("Running approved command…", lambda: commands.run(
            argv, folder, stop=stop, on_output=events.put, timeout=None,
        ), complete)

    def skip_requested_files(self):
        names = ", ".join(self.suggested)
        self.suggested = []
        self.status.set("Skipped the requested files.")
        self.update_controls()
        self.continue_task("User declined to share " + names)

    def skip_command(self):
        name = self.suggested_command[0]
        self.suggested_command = self.suggested_plugin = None
        self.status.set("Skipped " + name)
        self.update_controls()
        self.continue_task("User declined to run " + name)

    def refresh_review(self):
        items = tuple(self.edits) + tuple(self.moves)
        self.edit_picker["values"] = items
        if items:
            self.edit_picker.current(0)
        else:
            self.edit_picker.set("")
        self.show_diff()

    def show_diff(self, event=None):
        name = self.edit_picker.get()
        moving = name in self.moves
        self.apply.configure(text="Move file" if moving else "Apply edit")
        self.skip_edit.configure(text="Skip move" if moving else "Skip edit")
        self.diff.configure(state="normal")
        self.diff.delete("1.0", "end")
        if moving:
            self.diff.insert("1.0", self.describe_move(self.moves[name]))
        elif name in self.edits:
            difference = project.diff_text(name, self.snapshots[name].text, self.edits[name])
            if self.snapshots[name].raw is None:
                self.diff.insert("end", "Create {}\n\n".format(name))
            for line in difference.splitlines(keepends=True):
                tag = "added" if line.startswith("+") else "removed" if line.startswith("-") else ""
                self.diff.insert("end", line, tag)
        self.diff.configure(state="disabled")

    def apply_selected(self):
        if self.tabs.select() != str(self.review):
            return
        name = self.edit_picker.get()
        if name in self.moves:
            self.apply_file_moves({name: self.moves[name]})
            return
        try:
            self.journal.apply_edit(
                self.active_thread(), self.plan_id, self.project_folder, name, self.snapshots[name], self.edits[name],
            )
        except (ValueError, OSError, sqlite3.Error, RuntimeError) as error:
            self.status.set(str(error))
            return
        self.edits.pop(name)
        self.undo_rows = self.journal.latest_undo(self.active_thread())
        self.refresh_review()
        self.tabs.select(self.review)
        self.status.set("Saved " + name)
        self.update_controls()
        try:
            self.conversations.append(self.active_thread(), ("Local action", "Saved " + name))
            self.show_thread()
        except sqlite3.Error:
            self.status.set("Saved " + name + ". Could not update conversation history.")
        self.continue_task("Saved " + name)

    def skip_selected_edit(self):
        name = self.edit_picker.get()
        if name in self.moves:
            self.moves.pop(name)
            self.refresh_review()
            self.status.set("Skipped move for " + name)
            self.update_controls()
            self.continue_task("Skipped move for " + name)
            return
        self.edits.pop(name)
        self.refresh_review()
        self.status.set("Skipped the proposed edit to " + name)
        self.update_controls()
        self.continue_task("Skipped the proposed edit to " + name)

    def undo_save(self):
        changes = {name: (identifier, record) for identifier, name, record in self.undo_rows}
        if not messagebox.askyesno(
            "Undo project changes", "Restore the previous state of {} file(s)?".format(len(changes)),
            parent=self.window,
        ):
            return
        root, thread = self.project_folder, self.active_thread()

        def run():
            return self.run_moves(changes, lambda item: self.journal.undo(thread, root, *item))

        def complete(result):
            restored, failures = result
            self.files = [path for path in self.files if path.is_file()]
            self.undo_rows = self.journal.latest_undo(thread)
            changed = self.report_moves("Restored", restored, failures)
            if restored and self.task_run:
                self.task_run.actions.append(changed)
            self.save_project()

        self.work("Restoring files on this PC…", run, complete)

    def describe_move(self, move):
        root = self.project_folder
        return "From  {}\nTo    {}".format(
            move.source.relative_to(root).as_posix(), move.target.relative_to(root).as_posix(),
        )

    def review_all_moves(self):
        dialog = tk.Toplevel(self.window)
        dialog.title("Review file moves")
        dialog.transient(self.window)
        dialog.geometry("660x450")
        dialog.minsize(420, 280)
        panel = ttk.Frame(dialog, padding=12)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="Review the source and destination of each move.").pack(anchor="w")
        preview = self.text_view(panel, height=10)
        preview.pack(fill="both", expand=True, pady=8)
        moves = dict(self.moves)
        root, thread = self.project_folder, self.active_thread()
        self.set_text(preview, "\n\n".join(self.describe_move(move) for move in moves.values()))

        def approve():
            dialog.destroy()
            if self.project_folder == root and self.active_thread() == thread and self.moves == moves and not self.busy:
                self.apply_file_moves(moves)
            else:
                self.status.set("The move plan changed. Open Review to see the current plan.")

        ttk.Button(panel, text="Move {} files".format(len(moves)), command=approve,
                   style="Accent.TButton").pack(side="right")
        ttk.Button(panel, text="Cancel", command=dialog.destroy).pack(side="right", padx=6)
        dialog.bind("<Escape>", lambda event: dialog.destroy())
        self.theme.refresh_widgets(dialog)
        dialog.grab_set()

    def apply_file_moves(self, moves):
        root, thread, plan, batch = self.project_folder, self.active_thread(), self.plan_id, uuid4().hex

        def run():
            items = {name: (name, move) for name, move in moves.items()}
            return self.run_moves(items, lambda item: self.journal.apply_move(thread, plan, batch, root, *item))

        def complete(result):
            completed, failures = result
            if completed:
                self.undo_rows = self.journal.latest_undo(thread)
                for name in completed:
                    self.moves.pop(name)
                self.refresh_review()
            changed = self.report_moves("Moved", completed, failures)
            if completed:
                self.continue_task(changed)

        self.work("Moving approved files on this PC…", run, complete)

    @staticmethod
    def run_moves(items, operation):
        completed, failures = {}, []
        for name, item in items.items():
            try:
                completed[name] = operation(item)
            except (OSError, ValueError, sqlite3.Error, RuntimeError) as error:
                failures.append("{} • {}".format(name, error))
        return completed, failures

    def report_moves(self, verb, completed, failures):
        message = "{} {} file(s).".format(verb, len(completed))
        if completed:
            names = ", ".join(list(completed)[:5])
            message += " " + names + (" and {} more.".format(len(completed) - 5) if len(completed) > 5 else ".")
            try:
                self.conversations.append(self.active_thread(), ("Local action", message))
                self.show_thread()
            except sqlite3.Error:
                message += " Conversation history could not be saved."
        if failures:
            self.status.set("{} {} failed. {}".format(message, len(failures), failures[0]))
            messagebox.showwarning("Some moves could not finish", "\n".join(failures[:8]), parent=self.window)
        else:
            self.status.set(message)
        self.update_controls()
        return message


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
