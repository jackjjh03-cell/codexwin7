"""Light and dark palettes for the desktop widgets."""

import tkinter as tk
from tkinter import ttk


LIGHT = dict(
    bg="#ffffff", side="#eef2fa", text="#263148", muted="#566078", border="#dbe2ef",
    hover="#edf2ff", disabled="#f1f3f9", selection="#dbe5ff", selected_text="#203f94",
    accent="#304fbb", accent_hover="#243e9b", link="#304fbb", focus="#5276cf",
    mark="#ffe6a0", mark_text="#302500", add="#e5f5ee", add_text="#176039",
    remove="#fbeef0", remove_text="#9c2338",
)
DARK = dict(
    bg="#212121", side="#171717", text="#f1f1f1", muted="#b5b5b5", border="#4a4a4a",
    hover="#303030", disabled="#292929", selection="#39465c", selected_text="#f2f5ff",
    accent="#375bb1", accent_hover="#456bc5", link="#a7bfff", focus="#7b9be7",
    mark="#635015", mark_text="#fff1b8", add="#173a2d", add_text="#a2e7c2",
    remove="#45272b", remove_text="#ffb7be",
)


class Theme:
    def __init__(self, root, family):
        self.root = root
        self.family = family
        self.style = ttk.Style(root)
        self.style.theme_use("clam")

    def apply(self, dark):
        self.colors = c = DARK if dark else LIGHT
        style = self.style
        style.configure(".", background=c["bg"], foreground=c["text"], fieldbackground=c["bg"],
                        bordercolor=c["border"], lightcolor=c["bg"], darkcolor=c["bg"],
                        arrowcolor=c["text"], selectbackground=c["selection"],
                        selectforeground=c["selected_text"], font=(self.family, 10))
        style.map(".", foreground=[("disabled", c["muted"])])
        for name in ("TButton", "TMenubutton"):
            style.configure(name, padding=(10, 6))
            style.map(name, background=[("disabled", c["disabled"]), ("active", c["hover"])])
        style.configure("Accent.TButton", background=c["accent"], foreground="white",
                        bordercolor=c["accent"], lightcolor=c["accent"], darkcolor=c["accent"])
        style.map("Accent.TButton", background=[("disabled", c["disabled"]), ("active", c["accent_hover"])])
        for name in ("Sidebar.TFrame", "Sidebar.TLabel", "Brand.TLabel"):
            style.configure(name, background=c["side"])
        for name, size in (("Brand", 12), ("Side", 10), ("Title", 14), ("Welcome", 21)):
            style.configure(name + ".TLabel", font=(self.family, size, "bold"))
        style.configure("Muted.TLabel", foreground=c["muted"])
        style.configure("Workspace.TNotebook", borderwidth=0, tabmargins=0, bordercolor=c["bg"])
        style.layout("Workspace.TNotebook.Tab", [])
        for name in ("TEntry", "TCombobox"):
            style.configure(name, insertcolor=c["text"])
            style.map(name, fieldbackground=[("disabled", c["disabled"]), ("readonly", c["bg"])],
                      bordercolor=[("focus", c["focus"])])
        style.configure("Treeview", background=c["side"], fieldbackground=c["side"], rowheight=31, borderwidth=0)
        style.map("Treeview", background=[("selected", c["selection"])],
                  foreground=[("selected", c["selected_text"])])
        style.configure("Treeview.Heading", background=c["hover"])
        style.map("Treeview.Heading", background=[("active", c["selection"])])
        style.configure("TCheckbutton", indicatorbackground=c["bg"], indicatorforeground=c["text"])
        style.map("TCheckbutton", background=[("disabled", c["bg"]), ("active", c["hover"])],
                  indicatorbackground=[("selected", c["selection"])])
        style.configure("TScrollbar", background=c["border"], troughcolor=c["bg"], arrowsize=13)
        style.map("TScrollbar", background=[("active", c["muted"])])
        for option, color in (("background", "bg"), ("foreground", "text"),
                              ("selectBackground", "selection"), ("selectForeground", "selected_text")):
            self.root.option_add("*TCombobox*Listbox." + option, c[color])
        self.refresh_widgets(self.root)

    def refresh_widgets(self, widget):
        c = self.colors
        if isinstance(widget, ttk.Combobox):
            # Tk creates this Listbox lazily and retains it between openings.
            popup_list = str(widget) + ".popdown.f.l"
            if widget.tk.call("winfo", "exists", popup_list):
                widget.tk.call(popup_list, "configure", "-background", c["bg"], "-foreground", c["text"],
                               "-selectbackground", c["selection"], "-selectforeground", c["selected_text"])
        elif isinstance(widget, (tk.Tk, tk.Toplevel, tk.Frame)):
            widget.configure(background=c["bg"])
        elif isinstance(widget, (tk.Text, tk.Listbox)):
            widget.configure(background=c["bg"], foreground=c["text"], highlightbackground=c["border"],
                             highlightcolor=c["focus"], selectbackground=c["selection"],
                             selectforeground=c["selected_text"])
            if isinstance(widget, tk.Text):
                widget.configure(insertbackground=c["text"])
        elif isinstance(widget, tk.Scrollbar) and not isinstance(widget, ttk.Scrollbar):
            widget.configure(background=c["border"], activebackground=c["muted"], troughcolor=c["bg"],
                             highlightbackground=c["bg"])
        elif isinstance(widget, tk.Menu):
            widget.configure(background=c["bg"], foreground=c["text"], activebackground=c["selection"],
                             activeforeground=c["selected_text"], disabledforeground=c["muted"],
                             selectcolor=c["text"])
        for child in widget.winfo_children():
            self.refresh_widgets(child)

    def style_overlays(self, transcript, diff):
        c = self.colors
        transcript.tag_configure("speaker", foreground=c["link"])
        transcript.tag_configure("source_link", foreground=c["link"], underline=True)
        transcript.tag_configure("activity", foreground=c["muted"])
        transcript.tag_configure("user", background=c["hover"])
        transcript.tag_configure("search_hit", background=c["mark"], foreground=c["mark_text"])
        diff.tag_configure("added", foreground=c["add_text"], background=c["add"])
        diff.tag_configure("removed", foreground=c["remove_text"], background=c["remove"])
