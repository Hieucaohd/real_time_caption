"""Conversation-scoped bilingual translation with independently configured engines."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from . import markdown_html, translation
from .translation_batch import SentenceBatcher, batch_options
from .translation_store import TranslationStore
from .translation_worker import TranslationWorker
from .google_capture import GoogleCapture

FIELDS = {
    "azure": [("translation_azure_key", "API key", True), ("translation_azure_region", "Region (if required)", False)],
    "google": [("translation_google_key", "API key (Basic v2)", True)],
    "google_web": [],
    "chrome": [],
    "ollama": [("ollama_base_url", "Base URL", False), ("ollama_model", "Model ID", False)],
    "gemini": [("translation_gemini_key", "API key", True), ("translation_gemini_model", "Model ID", False)],
    "vinai": [],
}
NOTES = {
    "chrome": "On-device Chrome Translator API. Open the web app in Chrome 9222 and initialize the language pair in its Settings first. Live preview translates unfinished speech; finalized translations are saved normally.",
    "ollama": "Ollama LAN translates short sections using the selected language pair and recent translations for context. Live preview translates unfinished speech.",
    "azure": "Cloud: sends transcript text to Microsoft. Configure a Translator resource/key and region. Quota depends on your plan.",
    "google": "Cloud: sends text to Google Cloud Translation Basic v2. Enable the API in the project that owns this key. Billing/quota depends on the project.",
    "google_web": "No API key. Sends live speech without waiting for finalized sentences. Each Start/Continue translates only new speech; old transcript is not resent. Appends source in Chrome 9222 and mirrors Google's current translation, including rewrites, in the app and SQLite. At 5,000 characters another tab continues. After saving the translation, old app-managed Translate tabs close; completed translations remain in the app. Batch size/wait are ignored. Text is sent to Google.",
    "gemini": "Cloud: sends text to Gemini API, not the Chrome tab. Free-tier data may be used to improve Google's products. Check your API quota.",
    "vinai": "Offline: English → Vietnamese only. CPU is the safe default. CUDA shares GPU resources with Whisper. Model: VinAI Translate (AGPL-3.0). Download is explicit, never automatic.",
}


class TranslationPanel(ttk.Frame):
    def __init__(self, master, settings, store, get_session_file, get_conversation_id):
        super().__init__(master)
        self.settings = settings
        self._get_session_file = get_session_file
        self._get_conversation_id = get_conversation_id
        self.store = TranslationStore(store.db_path)
        self.store.recover()
        self.worker = TranslationWorker(self.store)
        self._google_dirty = threading.Event()
        self.worker.on_google_update = lambda cid, config: self._google_dirty.set()
        self.batcher = SentenceBatcher(self.after, self.after_cancel, self._submit_batch, self._batch_error)
        self._results = queue.Queue()
        self._lines = {}
        self._revision = 0
        self._preview_after = None
        self._preview_snapshot = None
        self._closed = False
        self._utility_busy = False
        self._fields = {name: tk.StringVar(value=getattr(settings, name)) for fields in FIELDS.values() for name, _, _ in fields}
        engine = settings.translation_engine if settings.translation_engine in translation.ENGINES else "azure"
        self.engine_var = tk.StringVar(value=translation.ENGINES[engine])
        self.source_var = tk.StringVar(value=settings.translation_source)
        self.target_var = tk.StringVar(value=settings.translation_target)
        self.device_var = tk.StringVar(value=settings.translation_device)
        self.enabled_var = tk.BooleanVar(value=settings.translation_enabled)
        self.partial_var = tk.BooleanVar(value=settings.translation_partial)
        self.batch_size_var = tk.StringVar(value=str(settings.translation_batch_size))
        self.batch_timeout_var = tk.StringVar(value=str(settings.translation_batch_timeout))
        self.follow_var = tk.BooleanVar(value=settings.translation_auto_scroll)

        bar = ttk.Frame(self, padding=(4, 5))
        bar.pack(fill="x")
        ttk.Label(bar, text="Engine").pack(side="left", padx=(0, 4))
        engine_box = ttk.Combobox(bar, textvariable=self.engine_var, values=list(translation.ENGINES.values()), state="readonly", width=24)
        engine_box.pack(side="left")
        engine_box.bind("<<ComboboxSelected>>", lambda _e: self._engine_changed())
        ttk.Button(bar, text="Settings", command=self.toggle_settings).pack(side="left", padx=5)
        ttk.Checkbutton(bar, text="Auto translate", variable=self.enabled_var, command=self._toggle_enabled).pack(side="left", padx=4)
        options = ttk.Frame(self, padding=(4, 0))
        options.pack(fill="x")
        self.partial_button = ttk.Checkbutton(options, text="Live preview (Chrome / Ollama)", variable=self.partial_var, command=self._options_changed)
        self.partial_button.pack(side="left")
        ttk.Checkbutton(options, text="Follow latest", variable=self.follow_var).pack(side="left", padx=8)
        self.status = tk.StringVar(value="Translation is off. Configure an engine, then enable Auto translate.")
        self.status_label = ttk.Label(self, textvariable=self.status, wraplength=650, foreground="#666666", padding=4)
        self.status_label.pack(fill="x")

        self.config_frame = ttk.LabelFrame(self, text="Translation settings", padding=8)
        batch = ttk.Frame(self.config_frame)
        batch.pack(fill="x", pady=(0, 4))
        ttk.Label(batch, text="Lines per batch").pack(side="left", padx=(0, 4))
        ttk.Spinbox(batch, textvariable=self.batch_size_var, from_=1, to=50, width=5).pack(side="left", padx=(0, 12))
        ttk.Label(batch, text="Max wait (seconds)").pack(side="left", padx=(0, 4))
        ttk.Spinbox(batch, textvariable=self.batch_timeout_var, from_=0.1, to=300, increment=0.5, width=7).pack(side="left")
        ttk.Label(self.config_frame, text="Auto: send when enough finalized lines arrive, or timeout from the first line. Save settings to remember these values. Provisional speech uses separate requests.", wraplength=650, foreground="#666666").pack(fill="x", pady=(0, 5))
        langs = ttk.Frame(self.config_frame)
        langs.pack(fill="x")
        for label, var in (("From", self.source_var), ("To", self.target_var)):
            ttk.Label(langs, text=label).pack(side="left", padx=(0, 4))
            box = ttk.Combobox(langs, textvariable=var, values=list(translation.LANGUAGES), width=6, state="readonly")
            box.pack(side="left", padx=(0, 12))
            box.bind("<<ComboboxSelected>>", lambda _e: self._options_changed())
        self._config_pages = {}
        for key, fields in FIELDS.items():
            page = ttk.Frame(self.config_frame)
            self._config_pages[key] = page
            for name, label, secret in fields:
                row = ttk.Frame(page)
                row.pack(fill="x", pady=2)
                ttk.Label(row, text=label, width=22).pack(side="left")
                ttk.Entry(row, textvariable=self._fields[name], show="*" if secret else "").pack(side="left", fill="x", expand=True)
            if key == "gemini":
                ttk.Label(page, text="Prompt ({source}, {target}, {text})").pack(anchor="w")
                self.prompt = tk.Text(page, height=3, wrap="word", font=("Segoe UI", 10))
                self.prompt.insert("1.0", settings.translation_gemini_prompt)
                self.prompt.pack(fill="x")
            if key == "ollama":
                ttk.Label(page, text="Prompt ({source}, {target})").pack(anchor="w")
                self.ollama_prompt = tk.Text(page, height=3, wrap="word", font=("Segoe UI", 10))
                self.ollama_prompt.insert("1.0", settings.translation_ollama_prompt)
                self.ollama_prompt.pack(fill="x")
            if key == "vinai":
                row = ttk.Frame(page)
                row.pack(fill="x", pady=3)
                ttk.Label(row, text="Run on").pack(side="left", padx=(0, 8))
                ttk.Combobox(row, textvariable=self.device_var, values=["cpu", "cuda", "auto"], state="readonly", width=8).pack(side="left")
                self.download_btn = ttk.Button(row, text="Download model…", command=self.download_model)
                self.download_btn.pack(side="left", padx=8)
            ttk.Label(page, text=NOTES[key], wraplength=650, foreground="#666666").pack(fill="x", pady=4)
        controls = ttk.Frame(self.config_frame)
        controls.pack(side="bottom", fill="x", pady=(6, 0))
        self.test_btn = ttk.Button(controls, text="Test connection / model", command=self.test_connection)
        self.test_btn.pack(side="left")
        ttk.Button(controls, text="Save settings", command=self.save_settings).pack(side="left", padx=8)
        ttk.Label(controls, text="Keys are stored locally in settings.json", foreground="#777777").pack(side="left")

        actions = ttk.Frame(self, padding=4)
        self.actions_frame = actions
        actions.pack(fill="x")
        ttk.Button(actions, text="Translate selected / Retry", command=self.translate_selected).pack(side="left")
        ttk.Button(actions, text="Translate missing…", command=self.translate_missing).pack(side="left", padx=6)
        ttk.Button(actions, text="Stop", command=self.stop_translation).pack(side="left")
        body = ttk.Panedwindow(self, orient="vertical")
        body.pack(fill="both", expand=True)
        list_frame = ttk.Frame(body)
        self.tree = ttk.Treeview(list_frame, columns=("stamp", "status"), selectmode="browse", height=7)
        self.tree.heading("#0", text="Transcript line")
        self.tree.heading("stamp", text="Time")
        self.tree.heading("status", text="Last translation")
        self.tree.column("#0", width=380)
        self.tree.column("stamp", width=150, stretch=False)
        self.tree.column("status", width=155, stretch=False)
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._show_selected())
        body.add(list_frame, weight=1)
        self.view = markdown_html.make_view(body)
        body.add(self.view, weight=2)
        self.preview_label = ttk.Label(self, text="", wraplength=650, foreground="#777777", padding=4)
        self.preview_label.pack(fill="x")
        self._engine_changed()
        self.after(100, self._drain)

    def engine(self):
        return next((key for key, label in translation.ENGINES.items() if label == self.engine_var.get()), "azure")

    def persist_settings(self):
        try:
            count, timeout = self.batch_options()
        except translation.TranslationError:
            pass  # Do not overwrite valid saved numbers with an unfinished entry.
        else:
            self.settings.translation_batch_size = count
            self.settings.translation_batch_timeout = timeout
        self.settings.translation_engine = self.engine()
        self.settings.translation_source, self.settings.translation_target = self.source_var.get(), self.target_var.get()
        self.settings.translation_enabled, self.settings.translation_partial = self.enabled_var.get(), self.partial_var.get()
        self.settings.translation_auto_scroll = self.follow_var.get()
        self.settings.translation_device = self.device_var.get()
        self.settings.translation_gemini_prompt = self.prompt.get("1.0", "end-1c")
        self.settings.translation_ollama_prompt = self.ollama_prompt.get("1.0", "end-1c")
        for name, variable in self._fields.items():
            setattr(self.settings, name, variable.get().strip())

    def config(self):
        self.batch_options()
        self.persist_settings()
        config = translation.Config.from_settings(self.settings)
        config.validate()
        if config.engine == "vinai":
            translation.check_offline_ready()
        return config

    def save_settings(self):
        try:
            self.batch_options()
        except translation.TranslationError as exc:
            messagebox.showinfo("Translation", str(exc), parent=self)
            return
        if not self.flush_pending():
            return
        self.persist_settings()
        self.settings.save()
        self.status.set("Translation settings saved locally.")

    def toggle_settings(self):
        if self.config_frame.winfo_manager():
            self.config_frame.pack_forget()
        else:
            self.config_frame.pack(fill="x", before=self.actions_frame)

    def _engine_changed(self):
        self.partial_button.configure(state='normal' if self.engine() in translation.LIVE_PREVIEW_ENGINES else 'disabled')
        self.flush_pending()
        self.invalidate_preview()
        for page in self._config_pages.values():
            page.pack_forget()
        self._config_pages[self.engine()].pack(fill="x")
        try:
            self.config()
        except translation.TranslationError as exc:
            self.enabled_var.set(False)
            self.status.set(str(exc))
        else:
            self.status.set(f"Selected {self.engine_var.get()}. Existing queued requests keep their original engine.")
        self.persist_settings()

    def _options_changed(self):
        self.flush_pending()
        self.invalidate_preview()
        self.persist_settings()
        if self.enabled_var.get():
            try:
                self.config()
            except translation.TranslationError as exc:
                self.enabled_var.set(False)
                self.settings.translation_enabled = False
                self.status.set(str(exc))

    def _toggle_enabled(self):
        if self.enabled_var.get():
            try:
                self.config()
                self.worker.resume()
            except translation.TranslationError as exc:
                self.enabled_var.set(False)
                messagebox.showinfo("Translation", str(exc), parent=self)
        else:
            self.stop_translation()
        self.persist_settings()

    def invalidate_preview(self):
        self._revision += 1
        self._preview_snapshot = None
        if self._preview_after is not None:
            self.after_cancel(self._preview_after)
            self._preview_after = None
        self.worker.cancel_preview()
        self.preview_label.configure(text="")

    def on_partial(self, transcript, text):
        session = getattr(transcript, '_google_capture', None)
        if session:
            session.partial = text
            self._queue_google(session)
        if not text.strip() or not self.enabled_var.get() or not self.partial_var.get() or self.engine() not in translation.LIVE_PREVIEW_ENGINES:
            self.invalidate_preview()
            return
        if transcript.conversation_id != self._get_conversation_id():
            return
        revision = self._revision
        combined = " ".join(part for part in (transcript.pending_text, text.strip()) if part)
        self._preview_snapshot = (transcript.conversation_id, combined)
        if self._preview_after is not None:
            return

        def submit():
            self._preview_after = None
            if revision != self._revision or self._closed or not self._preview_snapshot:
                return
            try:
                cid, latest = self._preview_snapshot
                self.worker.preview(cid, latest, self.config(), revision)
            except translation.TranslationError as exc:
                self.status.set(str(exc))

        self._preview_after = self.after(300, submit)

    def begin_google(self, transcript):
        self.store.sync_transcript(transcript)
        lines = self.store.lines(transcript.conversation_id)
        session = GoogleCapture(transcript.conversation_id, lines[-1]['origin'] if lines else '')
        transcript._google_capture = self._google_current = session
        if self.enabled_var.get() and self.engine() == 'google_web':
            self.worker.resume()

    def google_final(self, transcript, text):
        session = getattr(transcript, '_google_capture', None)
        if session:
            session.final(text)
            self._queue_google(session)

    def _queue_google(self, session):
        if self.enabled_var.get() and self.engine() == 'google_web' and not getattr(self, '_google_after', None):
            self._google_after = self.after(300, lambda: self._send_google(session))

    def _send_google(self, session, force=False):
        if getattr(self, '_google_after', None):
            self.after_cancel(self._google_after)
            self._google_after = None
        if self._closed or self.engine() != 'google_web' or not (force or self.enabled_var.get()):
            return False
        try:
            return self.worker.sync_google(session.conversation_id, self.config(), force=force,
                text=session.snapshot(), session_key=session.key, source_anchor=session.anchor)
        except translation.TranslationError as exc:
            self.status.set(str(exc))
            return False

    def finish_google(self, transcript):
        session = getattr(transcript, '_google_capture', None)
        if session:
            self._send_google(session)

    def on_lines(self, conversation_id, captured):
        if not captured:
            return
        self.invalidate_preview()
        for origin, stamp, text in captured:
            try:
                line = self.store.line(conversation_id, origin, stamp, text)
                if conversation_id == self._get_conversation_id():
                    self._put_line(line)
                if self.enabled_var.get() and not self._closed:
                    config = self.config()
                    if config.engine == 'google_web':
                        continue
                    if config.engine == 'ollama':
                        self._submit_batch([line], config)
                        continue
                    count, timeout = self.batch_options()
                    self.batcher.add(line, config, count, timeout)
                    if self.batcher.lines:
                        self.status.set(f"Collecting {len(self.batcher.lines)}/{count} lines; max wait {timeout:g}s from first line.")
            except Exception as exc:
                self._batch_error(exc)

    def batch_options(self):
        return batch_options(self.batch_size_var.get(), self.batch_timeout_var.get())

    def _batch_error(self, exc):
        self.batcher.clear()
        self.enabled_var.set(False)
        self.settings.translation_enabled = False
        self.status.set(str(exc) if isinstance(exc, translation.TranslationError) else "Could not index/queue the translation. Original transcript remains saved; use Translate missing to retry.")

    def _submit_batch(self, lines, config):
        accepted = self.worker.submit_batch(lines, config)
        for line in lines:
            if line["conversation_id"] == self._get_conversation_id():
                self._put_line(line)
        if accepted:
            self.status.set(f"Queued a batch of {len(lines)} line(s).")

    def flush_pending(self, conversation_id=None):
        if conversation_id is not None and self.batcher.lines and self.batcher.boundary[0] != conversation_id:
            return True
        try:
            self.batcher.flush()
        except Exception as exc:
            self._batch_error(exc)
            return False
        return True

    def load_conversation(self):
        self.flush_pending()
        self.invalidate_preview()
        self._lines = {}
        self.tree.delete(*self.tree.get_children())
        transcript = self._get_session_file()
        if transcript:
            try:
                self.store.sync_transcript(transcript)
                for line in self.store.lines(transcript.conversation_id):
                    self._put_line(line, state=line.get("last_state") or "Not translated", follow=False, show=False)
                if self._lines:
                    last = next(reversed(self._lines))
                    self.tree.selection_set(last)
                    self.tree.see(last)
                    self._show_selected()
            except Exception:
                self.status.set("Could not load translation history. Original transcript is unchanged.")
        if not self._lines:
            markdown_html.show(self.view, "<p>New transcript lines and their translations will appear here.</p>")

    def _put_line(self, line, *, state=None, follow=True, show=True):
        key = str(line["id"])
        new = not self.tree.exists(key)
        self._lines[key] = line
        if state is None:
            history = self.store.history(line["id"])
            state = f"{history[-1]['engine']}: {history[-1]['status']}" if history else "Not translated"
        values = {"text": line["source_text"][:110], "values": (line["stamp"], state)}
        if new:
            self.tree.insert("", "end", iid=key, **values)
        else:
            self.tree.item(key, **values)
        if new and follow and self.follow_var.get():
            self.tree.selection_set(key)
            self.tree.see(key)
        if show and key in self.tree.selection():
            self._show_selected()

    def _show_selected(self):
        selected = self.tree.selection()
        line = self._lines.get(selected[0]) if selected else None
        e = markdown_html.plain_to_html
        if self.engine() == 'google_web':
            reading = self.store.reading(self._get_conversation_id(), self.config())
            if reading.get('paragraph_sync'):
                body = '<p><b>Google Translate — synchronized transcript</b></p>'
                body += f"<p>{e(reading['synced_source'])}</p><hr>"
                body += f"<p>{e(' '.join(segment['text'] for segment in reading['segments']))}</p>"
                markdown_html.show(self.view, body, scroll_to_end=self.follow_var.get())
                return
        if not line:
            return
        body = f"<div class='meta'>{e(line['stamp'])}</div><p><b>Original</b></p><p>{e(line['source_text'])}</p>"
        for item in self.store.history(line["id"]):
            meta = f"{translation.ENGINES.get(item['engine'], item['engine'])} · {item['source_lang']} → {item['target_lang']} · {item['model']} · {item['created_at']} · {item['status']}"
            body += f"<hr><div class='meta'>{e(meta)}</div>"
            if item.get("batch_size", 1) > 1:
                body += f"<p><b>Shared translation of {item['batch_size']} lines</b></p><p>{e(item['batch_source'])}</p>"
            body += f"<p>{e(item['translated_text'] or item['error'] or 'Waiting…')}</p>"
        markdown_html.show(self.view, body, scroll_to_end=True)

    def translate_selected(self):
        selection = self.tree.selection()
        line = self._lines.get(selection[0]) if selection else None
        if not line:
            return
        try:
            accepted = self.worker.submit(line, self.config(), force=True)
            self.status.set("Translation queued." if accepted else "This line is already queued or translating.")
            self._put_line(line)
        except translation.TranslationError as exc:
            messagebox.showinfo("Translation", str(exc), parent=self)

    def translate_missing(self):
        try:
            config = self.config()
        except translation.TranslationError as exc:
            messagebox.showinfo("Translation", str(exc), parent=self)
            return
        session = getattr(self, '_google_current', None)
        if config.engine == 'google_web' and session and session.conversation_id == self._get_conversation_id():
            self.worker.resume()
            self._send_google(session, force=True)
            self.status.set('Synchronizing new speech from the current capture session…')
            return
        lines = self.store.missing(self._get_conversation_id(), config)
        if not lines:
            self.status.set("No missing translations for this engine/model/language/prompt.")
            return
        if not messagebox.askyesno("Translate missing", f"Translate {len(lines)} line(s) with {self.engine_var.get()}?\nCloud requests consume your quota and may be billed. No provider fallback.", parent=self):
            return
        self.batcher.clear()  # Missing already includes any not-yet-submitted buffered lines.
        self.worker.resume()
        count = 0
        try:
            if config.engine == 'google_web':
                self.worker.sync_google(self._get_conversation_id(), config, force=True)
                self.status.set('Synchronizing the full transcript with Google Translate…')
                return
            size = 1 if config.engine == 'ollama' else self.batch_options()[0]
            for start in range(0, len(lines), size):
                group = lines[start:start + size]
                if self.worker.submit_batch(group, config):
                    count += len(group)
        except translation.TranslationError as exc:
            self.status.set(f"Queued {count} lines. {exc}")
        else:
            self.status.set(f"Queued {count} lines.")

    def stop_translation(self):
        self.enabled_var.set(False)
        self.batcher.clear()
        self.invalidate_preview()
        self.worker.cancel_all()
        self.persist_settings()
        self.status.set("Stopped translation. An in-flight cloud request may already have been received; original text is preserved.")

    def _utility(self, job, message):
        if self._utility_busy:
            return
        self._utility_busy = True
        self.test_btn.configure(state="disabled")
        self.download_btn.configure(state="disabled")
        self.status.set(message)

        def worker():
            try:
                result = job()
            except Exception as exc:
                result = str(exc) if isinstance(exc, translation.TranslationError) else "Operation failed. Check dependencies, network or the model download, then retry."
            self._results.put(result)

        threading.Thread(target=worker, name="translation-check", daemon=True).start()

    def test_connection(self):
        try:
            config = self.config()
        except translation.TranslationError as exc:
            messagebox.showinfo("Translation", str(exc), parent=self)
            return
        text = "This is a translation test." if config.source == "en" else ("Đây là câu kiểm tra dịch." if config.source == "vi" else "Hello")
        self._utility(lambda: "Test result: " + self.worker.translator.translate(text, config), "Testing selected engine with a short sample sentence…")

    def download_model(self):
        if not messagebox.askyesno("Download VinAI model", "Download the VinAI English → Vietnamese model from Hugging Face?\nThis is a large download (several GB may be required). Optional libraries must be installed first.\nLicense: AGPL-3.0. No conversation text is uploaded.", parent=self):
            return
        self._utility(lambda: (translation.download_offline(), "Model downloaded. Press Test connection / model to check it.")[1], "Downloading VinAI model… this may take several minutes.")

    def _drain(self):
        if self._closed:
            return
        if self._google_dirty.is_set():
            self._google_dirty.clear()
            self._show_selected()
        for _ in range(30):
            try:
                result = self._results.get_nowait()
            except queue.Empty:
                break
            self._utility_busy = False
            self.test_btn.configure(state="normal")
            self.download_btn.configure(state="normal")
            self.status.set(result)
        for _ in range(30):
            try:
                task, status, value = self.worker.results.get_nowait()
            except queue.Empty:
                break
            if status == "error" and task.config.engine == 'ollama':
                self.status.set(value)
            elif status == "error":
                self.batcher.clear()
                self.enabled_var.set(False)
                self.invalidate_preview()
                self.settings.translation_enabled = False
                self.status.set(f"Translation paused — {value}")
            if task.preview:
                if task.revision == self._revision and task.line["conversation_id"] == self._get_conversation_id():
                    self.preview_label.configure(text=f"Provisional ({task.config.engine}): {task.line['source_text']}\n{value}")
            elif task.line["conversation_id"] == self._get_conversation_id():
                try:
                    for line in task.members:
                        if task.sync:
                            if 'id' in line:
                                self._put_line(line, state=f'google_web: {status}', follow=False, show=False)
                        else:
                            self._put_line(line)
                    if task.sync:
                        self._show_selected()
                except Exception:
                    self.enabled_var.set(False)
                    self.settings.translation_enabled = False
                    self.invalidate_preview()
                    self.batcher.clear()
                    self.worker.cancel_all()
                    self.status.set("Could not refresh translation history. Check SQLite access; original transcript remains saved.")
                    continue
                if status != "error":
                    self.status.set(f"{task.config.engine}: {status}" + (f" — {value}" if status != "done" else ""))
        self.after(100, self._drain)

    def close(self):
        if getattr(self, '_google_after', None):
            self.after_cancel(self._google_after)
            self._google_after = None
        self.batcher.clear()
        self.invalidate_preview()
        self._closed = True
        self.worker.close()
