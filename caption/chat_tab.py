"""Conversation-scoped ChatGPT panel with SQLite-backed local history."""

from __future__ import annotations

import logging
import os
import queue
import threading
import tkinter as tk
import uuid
import webbrowser
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable

from PIL import Image, ImageGrab, ImageOps, ImageTk

from . import chatgpt, export_ui, markdown_html, prompt_versions, screenshot
from .chat_files import snapshot_files
from .conversations import ConversationStore, ConversationTranscript
from .prompt_editor import PromptEditor
from .settings import Settings
from .stream_preview import StreamPreview

log = logging.getLogger(__name__)
RunChatGPT = Callable[[Callable, Callable[[str], None], Callable[[str], None]], bool]


@dataclass
class ChatRequest:
    message: str
    image: Path | None
    conversation_id: str
    job: Callable | None = None
    failed: bool = False
    active: bool = False
    files: tuple[Path, ...] = ()


class ChatPanel(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        get_session_file: Callable[[], ConversationTranscript | None],
        get_conversation_id: Callable[[], str | None],
        store: ConversationStore,
        settings: Settings,
        run_chatgpt: RunChatGPT,
        capture_screen: Callable[[], Path],
        screenshot_enabled: bool,
        on_screenshot_toggled: Callable[[bool], None],
        on_save_settings: Callable[[], None] | None = None,
        on_stop_chatgpt: Callable[[], None] | None = None,
    ):
        super().__init__(master)
        self._get_session_file = get_session_file
        self._get_conversation_id = get_conversation_id
        self._store = store
        self.settings = settings
        self._run_chatgpt = run_chatgpt
        self._capture_screen = capture_screen
        self._on_save_settings = on_save_settings or self._save_settings_here
        self._on_stop_chatgpt = on_stop_chatgpt or (lambda: None)
        self._new_conversation = False
        self._busy = False
        self._messages: list[tuple[str, str, str, str | None]] = []
        self._export_answers: dict[str, str] = {}
        self._requests: dict[str, ChatRequest] = {}
        self._active_request_id: str | None = None
        self._render_scheduled = False
        self._pending_conversation_id: str | None = None
        self._active_job: Callable | None = None
        self._chrome_tabs: dict[str, chatgpt.ChromeChatGPTTab] = {}
        self._tab_results: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self._scanning_tabs = False
        self._selected_image: Image.Image | None = None
        self._image_preview: ImageTk.PhotoImage | None = None
        self._selected_files: tuple[Path, ...] = ()
        self._file_importing = False
        self._file_generation = 0

        tab_bar = ttk.Frame(self, padding=(0, 4))
        tab_bar.pack(fill="x")
        ttk.Label(tab_bar, text="ChatGPT Chrome tab").pack(side="left", padx=(4, 6))
        self.chrome_tab_var = tk.StringVar()
        self.chrome_tab_box = ttk.Combobox(
            tab_bar, textvariable=self.chrome_tab_var, state="readonly", width=48
        )
        self.chrome_tab_box.pack(side="left", fill="x", expand=True)
        self.chrome_tab_box.bind("<<ComboboxSelected>>", lambda _e: self._chrome_tab_selected())
        self.refresh_tabs_btn = ttk.Button(tab_bar, text="↻ Refresh tabs", command=self.refresh_chrome_tabs)
        self.refresh_tabs_btn.pack(side="left", padx=6)
        self.chrome_tab_status = tk.StringVar(value="Scanning Chrome tabs…")
        ttk.Label(tab_bar, textvariable=self.chrome_tab_status, foreground="#777777").pack(side="left", padx=4)

        bar = ttk.Frame(self, padding=(0, 4))
        bar.pack(fill="x")
        ttk.Button(bar, text="New ChatGPT thread", command=self.new_conversation).pack(side="left", padx=4)
        ttk.Label(bar, text="Power").pack(side="left", padx=(10, 4))
        level = self.settings.chat_chatgpt_power
        level = level if -1 <= level < len(chatgpt.POWER_LEVELS) else -1
        self.power_var = tk.StringVar(value=self._power_choices()[level + 1])
        self.power_box = ttk.Combobox(
            bar, textvariable=self.power_var, values=self._power_choices(), state="readonly", width=15
        )
        self.power_box.pack(side="left", padx=(0, 8))
        self.power_box.bind("<<ComboboxSelected>>", lambda _e: self._save_power())
        ttk.Label(bar, text="Send last").pack(side="left", padx=(4, 3))
        self.max_lines_var = tk.StringVar(value=str(self.settings.chat_max_lines))
        ttk.Spinbox(
            bar, from_=0, to=100_000, increment=50, width=7, textvariable=self.max_lines_var
        ).pack(side="left")
        ttk.Label(bar, text="lines (0 = all)").pack(side="left", padx=(3, 8))

        context_bar = ttk.Frame(self, padding=(0, 1))
        context_bar.pack(fill="x")
        self.attach_var = tk.BooleanVar(value=self.settings.chat_attach_transcript)
        ttk.Checkbutton(
            context_bar,
            text="Attach transcript",
            variable=self.attach_var,
            command=self.refresh_state,
        ).pack(side="left", padx=8)
        self.history_var = tk.BooleanVar(value=self.settings.chat_attach_history)
        ttk.Checkbutton(
            context_bar,
            text="Attach saved chat history",
            variable=self.history_var,
            command=self._history_toggled,
        ).pack(side="left", padx=8)
        self.screenshot_var = tk.BooleanVar(value=screenshot_enabled)
        ttk.Checkbutton(
            context_bar,
            text="Attach a screenshot of the apps behind",
            variable=self.screenshot_var,
            command=lambda: on_screenshot_toggled(self.screenshot_var.get()),
        ).pack(side="left", padx=8)
        self.hint_var = tk.StringVar()
        ttk.Label(context_bar, textvariable=self.hint_var, foreground="#777777").pack(side="left", padx=4)

        prompt_bar = ttk.Frame(self, padding=(4, 4, 0, 2))
        prompt_bar.pack(fill="x")
        ttk.Label(prompt_bar, text="Chat prompt").pack(side="left", padx=(4, 6))
        self.prompt_var = tk.StringVar(
            value=prompt_versions.resolve(self.settings.chat_prompt, prompt_versions.CHAT_DIR) or ""
        )
        self.prompt_box = ttk.Combobox(
            prompt_bar,
            textvariable=self.prompt_var,
            values=prompt_versions.list_versions(prompt_versions.CHAT_DIR),
            state="readonly",
            width=28,
            postcommand=self._refresh_prompt_versions,
        )
        self.prompt_box.pack(side="left", padx=(0, 6))
        self.prompt_box.bind("<<ComboboxSelected>>", lambda _e: self._save_prompt())
        ttk.Button(prompt_bar, text="Edit / new version…", command=self._edit_prompt).pack(side="left")
        ttk.Button(prompt_bar, text="📁", width=3, command=self._open_prompt_folder).pack(side="left", padx=5)

        history_actions = ttk.Frame(self, padding=(4, 2))
        history_actions.pack(fill="x")
        ttk.Button(history_actions, text="Save settings", command=self._on_save_settings).pack(side="left", padx=4)
        ttk.Button(history_actions, text="↓ Bottom", command=lambda: self._scroll_history(1.0)).pack(
            side="right", padx=2
        )
        ttk.Button(history_actions, text="↑ Top", command=lambda: self._scroll_history(0.0)).pack(
            side="right", padx=2
        )

        ttk.Label(self, text="Enter to send · Shift+Enter for a new line", foreground="#999999").pack(
            side="bottom", anchor="w"
        )
        entry_row = ttk.Frame(self, padding=(0, 6, 0, 0))
        entry_row.pack(side="bottom", fill="x")
        self.entry = tk.Text(entry_row, height=3, wrap="word", font=("Segoe UI", 11), padx=6, pady=4)
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", self._on_return)
        self.send_btn = ttk.Button(entry_row, text="Send ➤", command=self.send)
        self.send_btn.pack(side="left", padx=(6, 0), fill="y")
        image_row = ttk.Frame(self, padding=(4, 2))
        image_row.pack(side="bottom", fill="x")
        self.upload_image_btn = ttk.Button(image_row, text="Upload image…", command=self._choose_image)
        self.upload_image_btn.pack(side="left", padx=2)
        self.paste_image_btn = ttk.Button(image_row, text="Paste image", command=self._paste_image)
        self.paste_image_btn.pack(side="left", padx=2)
        self.remove_image_btn = ttk.Button(image_row, text="Remove image", command=self._clear_image, state="disabled")
        self.remove_image_btn.pack(side="left", padx=2)
        self.image_label = ttk.Label(image_row, wraplength=170)
        self.image_label.pack(side="left", padx=4)
        file_row = ttk.Frame(self, padding=(4, 2))
        file_row.pack(side="bottom", fill="x")
        file_actions = ttk.Frame(file_row)
        file_actions.pack(fill="x")
        self.upload_files_btn = ttk.Button(file_actions, text="Attach files…", command=self._choose_files)
        self.upload_files_btn.pack(side="left", padx=2)
        self.remove_file_btn = ttk.Button(file_actions, text="Remove selected", command=self._remove_file, state="disabled")
        self.remove_file_btn.pack(side="left", padx=2)
        self.clear_files_btn = ttk.Button(file_actions, text="Clear files", command=self._clear_files, state="disabled")
        self.clear_files_btn.pack(side="left", padx=2)
        self.files_status = tk.StringVar(value="No files attached")
        ttk.Label(file_actions, textvariable=self.files_status, foreground="#777777").pack(side="left", padx=4)
        self.files_frame = ttk.Frame(file_row)
        self.files_list = tk.Listbox(self.files_frame, height=3, exportselection=False)
        self.files_list.pack(side="left", fill="x", expand=True)
        files_scroll = ttk.Scrollbar(self.files_frame, orient="vertical", command=self.files_list.yview)
        files_scroll.pack(side="right", fill="y")
        self.files_list.configure(yscrollcommand=files_scroll.set)
        self.entry.bind("<Control-v>", self._on_paste)
        self.entry.bind("<Control-V>", self._on_paste)
        self.history = markdown_html.make_view(self, self._on_history_link)
        self.history.pack(fill="both", expand=True)
        self.refresh_state()
        self.after(100, self.refresh_chrome_tabs)
        self.after(150, self._drain_tab_results)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.chrome_tab_box.configure(state="disabled" if busy or self._scanning_tabs else "readonly")
        self.refresh_tabs_btn.configure(state="disabled" if busy or self._scanning_tabs else "normal")
        self.upload_image_btn.configure(state="disabled" if busy else "normal")
        self.paste_image_btn.configure(state="disabled" if busy else "normal")
        self.remove_image_btn.configure(state="normal" if self._selected_image and not busy else "disabled")
        self._refresh_files()
        self.refresh_state()
        self._schedule_render()

    def refresh_chrome_tabs(self) -> None:
        if self._busy or self._scanning_tabs:
            return
        self._scanning_tabs = True
        self.chrome_tab_box.configure(state="disabled")
        self.refresh_tabs_btn.configure(state="disabled")
        self.chrome_tab_status.set("Scanning…")

        def scan() -> Callable[[], None]:
            try:
                tabs = chatgpt.list_chrome_chatgpt_tabs()
            except chatgpt.ChatGPTError as exc:
                return lambda: self._show_chrome_tab_error(str(exc))
            return lambda: self._show_chrome_tabs(tabs)

        threading.Thread(
            target=lambda: self._tab_results.put(scan()), name="chatgpt-tab-scan", daemon=True
        ).start()

    def _drain_tab_results(self) -> None:
        try:
            while True:
                self._tab_results.get_nowait()()
        except queue.Empty:
            pass
        self.after(150, self._drain_tab_results)

    def _show_chrome_tabs(self, tabs: list[chatgpt.ChromeChatGPTTab]) -> None:
        self._scanning_tabs = False
        self._chrome_tabs = {tab.label: tab for tab in tabs}
        self.chrome_tab_box.configure(values=list(self._chrome_tabs))
        wanted = next((tab.label for tab in tabs if tab.key == self.settings.chatgpt_selected_tab), None)
        if wanted is None:
            wanted = next((tab.label for tab in tabs if tab.focused), None)
        if wanted is None and tabs:
            wanted = tabs[0].label
        self.chrome_tab_var.set(wanted or "")
        self.settings.chatgpt_selected_tab = self._selected_chrome_tab_key() or ""
        self.chrome_tab_status.set(f"{len(tabs)} tab(s)" if tabs else "No ChatGPT tabs found")
        self.chrome_tab_box.configure(state="disabled" if self._busy or not tabs else "readonly")
        self.refresh_tabs_btn.configure(state="disabled" if self._busy else "normal")

    def _show_chrome_tab_error(self, error: str) -> None:
        self._scanning_tabs = False
        self.chrome_tab_status.set(error.splitlines()[0])
        self.chrome_tab_box.configure(state="disabled" if self._busy else "readonly")
        self.refresh_tabs_btn.configure(state="disabled" if self._busy else "normal")

    def _chrome_tab_selected(self) -> None:
        self.settings.chatgpt_selected_tab = self._selected_chrome_tab_key() or ""

    def _selected_chrome_tab_key(self) -> str | None:
        selected = self._chrome_tabs.get(self.chrome_tab_var.get())
        return selected.key if selected else None

    def refresh_state(self) -> None:
        if self._get_conversation_id() is None:
            self.hint_var.set("Select or create a conversation first")
        elif not self.attach_var.get() and not self.history_var.get():
            self.hint_var.set("No text context will be attached")
        else:
            suffix = " · next message starts a new thread" if self._new_conversation else ""
            context = []
            if self.attach_var.get():
                context.append("transcript")
            if self.history_var.get():
                context.append("saved history")
            self.hint_var.set(" + ".join(context).capitalize() + " will be attached" + suffix)
        disabled = self._busy or self._file_importing or self._get_conversation_id() is None
        self.send_btn.configure(state="disabled" if disabled else "normal")

    @staticmethod
    def _power_choices() -> list[str]:
        return ["Keep ChatGPT's", *chatgpt.POWER_LEVELS]

    def _save_power(self) -> None:
        self.settings.chat_chatgpt_power = self._power_choices().index(self.power_var.get()) - 1

    def _power(self) -> int | None:
        self._save_power()
        level = self.settings.chat_chatgpt_power
        return level if 0 <= level < len(chatgpt.POWER_LEVELS) else None

    def _max_lines(self) -> int:
        try:
            value = max(0, int(self.max_lines_var.get().strip()))
        except ValueError:
            value = self.settings.chat_max_lines
        self.settings.chat_max_lines = value
        self.max_lines_var.set(str(value))
        return value

    def _history_toggled(self) -> None:
        self.settings.chat_attach_history = self.history_var.get()
        self.refresh_state()

    def _refresh_prompt_versions(self) -> None:
        versions = prompt_versions.list_versions(prompt_versions.CHAT_DIR)
        self.prompt_box.configure(values=versions)
        chosen = prompt_versions.resolve(self.prompt_var.get(), prompt_versions.CHAT_DIR)
        self.prompt_var.set(chosen or "")
        self.settings.chat_prompt = chosen or ""

    def _save_prompt(self) -> None:
        self.settings.chat_prompt = self.prompt_var.get()

    def _edit_prompt(self) -> None:
        base = prompt_versions.resolve(self.prompt_var.get(), prompt_versions.CHAT_DIR)
        if not base:
            messagebox.showerror("Chat prompt", f"No chat prompt found in {prompt_versions.CHAT_DIR}.")
            return

        def saved(name: str) -> None:
            self._refresh_prompt_versions()
            self.prompt_var.set(name)
            self.settings.chat_prompt = name

        PromptEditor(
            self.winfo_toplevel(),
            base,
            saved,
            prompt_dir=prompt_versions.CHAT_DIR,
            prompt_name="Chat prompt",
            placeholders=prompt_versions.CHAT_PLACEHOLDERS,
            required_placeholder="{message}",
        )

    @staticmethod
    def _open_prompt_folder() -> None:
        prompt_versions.CHAT_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(prompt_versions.CHAT_DIR)  # type: ignore[attr-defined]

    def persist_settings(self) -> None:
        self._max_lines()
        self._save_power()
        self.settings.chat_attach_history = self.history_var.get()
        self.settings.chat_attach_transcript = self.attach_var.get()
        self.settings.chatgpt_selected_tab = self._selected_chrome_tab_key() or ""
        self._save_prompt()

    def _save_settings_here(self) -> None:
        self.persist_settings()
        self.settings.save()

    def _scroll_history(self, fraction: float) -> None:
        markdown_html.scroll_to(self.history, fraction)

    def load_conversation(self, preserve_draft: bool = False) -> None:
        if not preserve_draft:
            self._clear_image()
            self._clear_files()
        self._messages.clear()
        self._export_answers = {}
        if not preserve_draft:
            self._requests.clear()
        self._active_request_id = None
        conversation_id = self._get_conversation_id()
        if conversation_id:
            conversation = self._store.get(conversation_id)
            for message in self._store.messages(conversation_id):
                if message.kind == 'vocab':
                    continue
                image = None
                body = (
                    markdown_html.to_html(message.content)
                    if message.role == "bot"
                    else markdown_html.plain_to_html(message.content)
                )
                if message.attachment and conversation:
                    image = Path(message.attachment)
                    if not image.is_absolute():
                        image = conversation.folder / image
                    if image.exists():
                        body += f"<div class='shot'><img src='{screenshot.thumbnail_data_uri(image)}'></div>"
                    else:
                        image = None
                action_id = None
                files = tuple(
                    Path(path) if Path(path).is_absolute() else conversation.folder / path
                    for path in message.files
                ) if conversation else ()
                body += self._files_html(files)
                if message.role == "user" and message.kind == "chat":
                    action_id = f"chat-{message.id}"
                    self._requests.setdefault(action_id, ChatRequest(message.content, image, conversation_id, files=files))
                elif message.role == "bot" and not message.header.startswith("Error"):
                    action_id = f"answer-{message.id}"
                    self._export_answers[action_id] = message.content
                self._messages.append((message.role, message.header, body, action_id))
        self._render()
        self.refresh_state()

    def _on_return(self, event: tk.Event):
        if event.state & 0x0001:
            return None
        self.send()
        return "break"

    def _select_image(self, image: Image.Image, name: str) -> None:
        # Load an independent snapshot so deleting/changing the source cannot
        # change this draft's attachment. Normalize orientation for phone photos.
        selected = ImageOps.exif_transpose(image).convert("RGBA")
        thumbnail = selected.copy()
        thumbnail.thumbnail((80, 60))
        preview = ImageTk.PhotoImage(thumbnail, master=self)
        self._selected_image = selected
        self._image_preview = preview
        self.image_label.configure(image=preview, text=f"{name} · replaces auto screenshot", compound="left")
        self.remove_image_btn.configure(state="normal")

    def _choose_image(self) -> None:
        if self._busy:
            return
        filename = filedialog.askopenfilename(
            parent=self,
            title="Choose an image to send to ChatGPT",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.webp *.gif *.bmp *.tif *.tiff"), ("All files", "*.*")],
        )
        if not filename:
            return
        try:
            with Image.open(filename) as image:
                self._select_image(image, Path(filename).name)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            messagebox.showerror("Upload image", f"Could not open the image:\n{exc}")

    def _paste_image(self, quiet: bool = False) -> bool:
        if self._busy:
            return False
        try:
            image = ImageGrab.grabclipboard()
            if isinstance(image, list):
                for filename in image:
                    try:
                        with Image.open(filename) as source:
                            self._select_image(source, Path(filename).name)
                        return True
                    except (OSError, ValueError):
                        continue
            elif isinstance(image, Image.Image):
                self._select_image(image, "Clipboard image")
                return True
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            if not quiet:
                messagebox.showerror("Paste image", f"Could not paste the image:\n{exc}")
            return False
        if not quiet:
            messagebox.showinfo("Paste image", "Copy an image first, then press Paste image.")
        return False

    def _on_paste(self, _event=None):
        # Preserve Tk's normal text paste when the clipboard contains no image.
        return "break" if self._paste_image(quiet=True) else None

    def _clear_image(self) -> None:
        self._selected_image = None
        self._image_preview = None
        self.image_label.configure(image="", text="")
        self.remove_image_btn.configure(state="disabled")

    def _save_selected_image(self, conversation_id: str) -> Path:
        conversation = self._store.get(conversation_id)
        if conversation is None or self._selected_image is None:
            raise ValueError("Select a conversation and an image before sending.")
        folder = conversation.screenshots_dir
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"upload_{uuid.uuid4().hex}.png"
        self._selected_image.save(path, "PNG")
        return path

    def _refresh_files(self) -> None:
        self.files_list.delete(0, "end")
        for path in self._selected_files:
            self.files_list.insert("end", path.name)
        if self._selected_files:
            self.files_frame.pack(fill="x", pady=(3, 0))
        else:
            self.files_frame.pack_forget()
        disabled = self._busy or self._file_importing
        self.upload_files_btn.configure(state="disabled" if disabled else "normal")
        state = "normal" if self._selected_files and not disabled else "disabled"
        self.remove_file_btn.configure(state=state)
        self.clear_files_btn.configure(state=state)
        self.files_status.set("Importing files…" if self._file_importing else
                              f"{len(self._selected_files)} file(s) attached" if self._selected_files else "No files attached")

    def _choose_files(self) -> None:
        if self._busy or self._file_importing:
            return
        cid = self._get_conversation_id()
        conversation = self._store.get(cid) if cid else None
        if conversation is None:
            messagebox.showinfo("Attach files", "Select or create a conversation first.", parent=self)
            return
        filenames = filedialog.askopenfilenames(
            parent=self, title="Choose files to send to ChatGPT",
            filetypes=[("Documents", "*.pdf *.docx *.doc *.txt *.md *.csv *.xlsx *.xls *.pptx"),
                       ("All files", "*.*")],
        )
        if not filenames:
            return
        self._file_importing = True
        generation = self._file_generation
        filenames = tuple(filenames)
        existing = tuple(path.name for path in self._selected_files)
        self._refresh_files()
        self.refresh_state()

        def import_files():
            try:
                files = snapshot_files(conversation.folder, filenames, existing)
                error = ""
            except Exception as exc:
                files = ()
                error = str(exc) if isinstance(exc, OSError) else "Could not copy the selected files."
            self._tab_results.put(lambda: self._files_imported(cid, generation, files, error))

        threading.Thread(target=import_files, name="chat-file-import", daemon=True).start()

    def _files_imported(self, cid, generation, files, error):
        if generation != self._file_generation or cid != self._get_conversation_id():
            return
        self._file_importing = False
        self._selected_files += tuple(files)
        self._refresh_files()
        self.refresh_state()
        if error:
            messagebox.showerror("Attach files", f"Could not import files:\n{error}", parent=self)

    def _clear_files(self) -> None:
        self._file_generation += 1
        self._file_importing = False
        self._selected_files = ()
        self._refresh_files()
        self.refresh_state()

    def _remove_file(self) -> None:
        if self._busy or self._file_importing:
            return
        selected = set(self.files_list.curselection())
        self._selected_files = tuple(path for index, path in enumerate(self._selected_files) if index not in selected)
        self._refresh_files()

    @staticmethod
    def _files_html(files) -> str:
        if not files:
            return ""
        names = ", ".join(path.name + (" (missing)" if not path.is_file() else "") for path in files)
        return f"<div class='meta'>Files: {markdown_html.plain_to_html(names)}</div>"

    def send(self) -> None:
        message = self.entry.get("1.0", "end").strip()
        if self._busy or self._file_importing:
            return
        if not message:
            if self._selected_files:
                message = "Hãy phân tích nội dung các file đính kèm này."
            elif self._selected_image is None:
                return
            else:
                message = "Hãy giải thích nội dung ảnh này."
        if self._send_message(message):
            self.entry.delete("1.0", "end")
            self._clear_image()
            self._clear_files()

    def _send_message(self, message: str, reused_image: Path | None = None, reuse_image: bool = False,
                      reused_files: tuple[Path, ...] | None = None) -> bool:
        """Send a new user turn, rebuilding transcript/history from the current settings."""
        conversation_id = self._get_conversation_id()
        if conversation_id is None:
            messagebox.showinfo("Chat", "Select or create a conversation first.")
            return False
        selected_tab = self._selected_chrome_tab_key()
        if selected_tab is None:
            messagebox.showinfo("Chat", "Choose a ChatGPT Chrome tab, or press Refresh tabs first.")
            return False
        files = tuple(self._selected_files if reused_files is None else reused_files)
        missing = [path.name for path in files if not path.is_file()]
        if missing:
            messagebox.showerror("Attach files", "Attached files are missing: " + ", ".join(missing))
            return False
        version = prompt_versions.resolve(self.prompt_var.get(), prompt_versions.CHAT_DIR)
        if not version:
            messagebox.showerror("Chat", f"No chat prompt found in {prompt_versions.CHAT_DIR}.")
            return False
        self.prompt_var.set(version)
        self.settings.chat_prompt = version
        template_path = prompt_versions.path_for(version, prompt_versions.CHAT_DIR)
        tfile = self._get_session_file() if self.attach_var.get() else None
        if self.attach_var.get():
            if tfile is None or not tfile.has_text:
                messagebox.showinfo("Chat", "This conversation has no saved captions yet.")
                return False
            try:
                transcript = tfile.snapshot(self._max_lines())
                prompt = chatgpt.build_prompt(
                    transcript, tfile.source, tfile.started, template_path, message
                )
            except (OSError, chatgpt.ChatGPTError) as exc:
                messagebox.showerror("Chat", str(exc))
                return False
        else:
            transcript = None
            try:
                prompt = chatgpt.build_prompt(None, "", None, template_path, message)
            except chatgpt.ChatGPTError as exc:
                messagebox.showerror("Chat", str(exc))
                return False
        history = self._store.chat_context_snapshot(conversation_id) if self.history_var.get() else None

        shot = reused_image if reuse_image else None
        if not reuse_image and self._selected_image is not None:
            try:
                shot = self._save_selected_image(conversation_id)
            except (OSError, ValueError) as exc:
                messagebox.showerror("Upload image", f"Could not save the image:\n{exc}")
                return False
        elif not reuse_image and self.screenshot_var.get():
            try:
                shot = self._capture_screen()
            except Exception as exc:  # noqa: BLE001
                log.exception("Screenshot failed")
                messagebox.showerror("Chat", f"Could not take the screenshot:\n{exc}")
                return False

        attachments = [p for p in (transcript, history, shot) if p] + list(files)
        new_chat, power = self._new_conversation, self._power()

        def job(status: Callable[[str], None], cancel_event) -> str:
            self._response_tab_title = ''
            self._response_source = {}
            preview = StreamPreview(self._tab_results, self._on_partial)
            try:
                return chatgpt.ask(
                    prompt,
                    attachments,
                    status,
                    new_chat=new_chat,
                    tab_name=f"{chatgpt.APP_TAB}-{conversation_id}",
                    power=power,
                    cancel_event=cancel_event,
                    selected_tab=selected_tab,
                    on_partial=preview.push,
                    on_response_tab=lambda title: setattr(self, '_response_tab_title', title),
                    on_response_source=self._response_source.update,
                )
            finally:
                preview.close()

        self._pending_conversation_id = conversation_id
        self._active_job = job
        if not self._run_chatgpt(job, self._on_answer, self._on_error):
            self._pending_conversation_id = None
            self._active_job = None
            return False
        attached = f" · attached: {', '.join(p.name for p in attachments)}" if attachments else ""
        action_id = self._add_message(
            "user",
            f"You · {datetime.now():%H:%M:%S}{attached}",
            message,
            image=shot,
            files=files,
            conversation_id=conversation_id,
            render=False,
        )
        assert action_id is not None
        self._requests[action_id] = ChatRequest(
            message, shot, conversation_id, job=job, active=True, files=files
        )
        self._active_request_id = action_id
        self._set_pending("ChatGPT is thinking…")
        return True

    def _on_partial(self, text: str) -> None:
        if self._pending_conversation_id != self._get_conversation_id():
            return
        self._messages = [m for m in self._messages if m[0] not in ("pending", "stream")]
        self._messages.append(("stream", "ChatGPT · answering…", markdown_html.plain_to_html(text), None))
        self._schedule_render()

    def _on_answer(self, answer: str) -> None:
        self._new_conversation = False
        request = self._requests.get(self._active_request_id or "")
        if request:
            request.active = False
            request.failed = False
        self._active_job = None
        self._set_pending(None)
        self._add_message(
            "bot",
            f"ChatGPT · {datetime.now():%H:%M:%S}",
            answer,
            markdown=True,
            conversation_id=self._pending_conversation_id,
            response_tab_title=getattr(self, '_response_tab_title', ''),
            response_source=getattr(self, '_response_source', {}),
        )
        self._active_request_id = None
        self._pending_conversation_id = None

    def _on_error(self, error: str) -> None:
        request = self._requests.get(self._active_request_id or "")
        if request:
            request.active = False
            request.failed = True
            request.job = self._active_job
        self._active_job = None
        self._set_pending(None)
        self._add_message(
            "bot",
            f"Error · {datetime.now():%H:%M:%S}",
            error,
            conversation_id=self._pending_conversation_id,
        )
        self._active_request_id = None
        self._pending_conversation_id = None
        if error != chatgpt.CANCELLED_MESSAGE:
            messagebox.showerror("Chat with ChatGPT", error)

    def retry(self, request_id: str) -> None:
        if self._busy:
            return
        request = self._requests.get(request_id)
        if request is None:
            return
        if request.failed and request.job:
            self._pending_conversation_id = request.conversation_id
            self._active_job = request.job
            request.active = True
            self._active_request_id = request_id
            if not self._run_chatgpt(request.job, self._on_answer, self._on_error):
                request.active = False
                self._active_request_id = None
                self._active_job = None
                return
            self._set_pending("Retrying with ChatGPT…")
            return

        # A successful turn is sent as a new turn. Message, screenshot and files are
        # reused, while transcript/history are rebuilt from the current settings.
        self._send_message(request.message, request.image, reuse_image=True, reused_files=request.files)

    def _on_history_link(self, url: str) -> None:
        if url.startswith("rtc-answer-export:"):
            key = url.removeprefix("rtc-answer-export:")
            self.after_idle(lambda key=key: self._export_response(key))
        elif url.startswith("rtc-chat-retry:"):
            request_id = url.removeprefix("rtc-chat-retry:")
            self.after_idle(lambda request_id=request_id: self.retry(request_id))
        elif url.startswith("rtc-chat-stop:"):
            request_id = url.removeprefix("rtc-chat-stop:")
            if request_id == self._active_request_id:
                self.after_idle(self._on_stop_chatgpt)
        else:
            webbrowser.open(url)

    def _export_response(self, key: str) -> None:
        content = self._export_answers.get(key)
        if content is not None:
            export_ui.choose_export(self, content, f"chatgpt-{key}")

    def new_conversation(self) -> None:
        if not self._busy:
            self._new_conversation = True
            self.refresh_state()

    @property
    def wants_new_conversation(self) -> bool:
        return self._new_conversation

    def add_summary_exchange(self, file_name: str | None, answer: str, started_new_chat: bool) -> None:
        self._new_conversation = False
        self._add_message(
            "user",
            f"You · {datetime.now():%H:%M:%S}" + (f" · 📎 {file_name}" if file_name else ""),
            "🧾 Summarize this conversation" if file_name else "🧾 Summarize the current ChatGPT conversation",
            kind="summary",
        )
        self._add_message(
            "bot",
            f"ChatGPT · {datetime.now():%H:%M:%S}",
            answer,
            markdown=True,
            kind="summary",
        )

    def _add_message(
        self,
        role: str,
        header: str,
        body: str,
        markdown: bool = False,
        image: Path | None = None,
        conversation_id: str | None = None,
        kind: str = "chat",
        render: bool = True,
        files: tuple[Path, ...] = (),
        response_tab_title: str = '',
        response_source: dict | None = None,
    ) -> str | None:
        conversation_id = conversation_id or self._get_conversation_id()
        stored_id = None
        if conversation_id:
            stored_id = self._store.add_message(
                conversation_id, role, header, body, kind=kind, attachment=image, files=files,
                response_tab_title=response_tab_title,
                **(response_source or {}),
            )
        if conversation_id != self._get_conversation_id():
            return None
        body_html = markdown_html.to_html(body) if markdown else markdown_html.plain_to_html(body)
        if image is not None:
            body_html += f"<div class='shot'><img src='{screenshot.thumbnail_data_uri(image)}'></div>"
        body_html += self._files_html(files)
        action_id = f"chat-{stored_id}" if role == "user" and kind == "chat" and stored_id else None
        if role == "bot" and markdown:
            action_id = f"answer-{stored_id or uuid.uuid4().hex}"
            if not hasattr(self, "_export_answers"):
                self._export_answers = {}
            self._export_answers[action_id] = body
        self._messages.append((role, header, body_html, action_id))
        if render:
            self._render()
        return action_id

    def _set_pending(self, value: str | None) -> None:
        self._messages = [message for message in self._messages if message[0] not in ("pending", "stream")]
        if value:
            self._messages.append(("pending", "", markdown_html.plain_to_html(value), None))
        self._render()

    def _render(self) -> None:
        parts = []
        for role, header, body, action_id in self._messages:
            if role == "pending":
                parts.append(f"<div class='pending'>{body}</div>")
            else:
                if role == "stream":
                    role = "bot"
                meta = "meta meta-right" if role == "user" else "meta"
                parts.append(f"<div class='{meta}'>{markdown_html.plain_to_html(header)}</div>")
                actions = ""
                if action_id:
                    actions = self._request_actions(action_id) if role == "user" else export_ui.actions(action_id)
                parts.append(f"<div class='{role}'>{body}{actions}</div>")
        markdown_html.show(self.history, "".join(parts), scroll_to_end=True)

    def _schedule_render(self) -> None:
        """Coalesce state renders and never reload Tkhtml inside its own event callback."""
        if self._render_scheduled:
            return
        self._render_scheduled = True

        def render() -> None:
            self._render_scheduled = False
            if self.winfo_exists():
                self._render()

        self.after_idle(render)

    def _request_actions(self, request_id: str) -> str:
        request = self._requests.get(request_id)
        retry = (
            f"<a href='rtc-chat-retry:{request_id}'>↻ Retry</a>"
            if request and not self._busy
            else "<span class='disabled'>↻ Retry</span>"
        )
        stop = (
            f"<a href='rtc-chat-stop:{request_id}'>■ Stop</a>"
            if request and request.active and self._busy
            else "<span class='disabled'>■ Stop</span>"
        )
        return f"<div class='message-actions'>{retry}{stop}</div>"
