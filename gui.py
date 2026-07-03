#!/usr/bin/env python3
"""
PDFRedactor – Desktop GUI
Wraps pdf_redactor.py so users can redact PDFs without using the command line.
"""

import argparse
import io
import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import pdf_redactor as redactor


# ---------------------------------------------------------------------------
# Redirect stdout/stderr into a queue so the GUI can display progress
# ---------------------------------------------------------------------------

class _QueueWriter(io.TextIOBase):
    def __init__(self, q: queue.Queue):
        self._q = q

    def write(self, text: str) -> int:
        if text:
            self._q.put(text)
        return len(text)

    def flush(self):
        pass


# ---------------------------------------------------------------------------
# Main application window
# ---------------------------------------------------------------------------

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("PDFRedactor")
        self.resizable(False, False)
        self._log_queue: queue.Queue = queue.Queue()
        self._masks: list[str] = []
        self._build_ui()
        self._poll_log()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self):
        pad = {"padx": 10, "pady": 4}

        # ── File selection ──────────────────────────────────────────────
        file_frame = ttk.LabelFrame(self, text="Files")
        file_frame.grid(row=0, column=0, sticky="ew", **pad)
        file_frame.columnconfigure(1, weight=1)

        ttk.Label(file_frame, text="Input PDF:").grid(row=0, column=0, sticky="w", **pad)
        self._input_var = tk.StringVar()
        ttk.Entry(file_frame, textvariable=self._input_var, width=52).grid(row=0, column=1, **pad)
        ttk.Button(file_frame, text="Browse…", command=self._browse_input).grid(row=0, column=2, **pad)

        ttk.Label(file_frame, text="Output PDF:").grid(row=1, column=0, sticky="w", **pad)
        self._output_var = tk.StringVar()
        ttk.Entry(file_frame, textvariable=self._output_var, width=52).grid(row=1, column=1, **pad)
        ttk.Button(file_frame, text="Browse…", command=self._browse_output).grid(row=1, column=2, **pad)
        ttk.Label(file_frame, text="(leave blank to save as input_redacted.pdf)", foreground="grey").grid(
            row=2, column=1, sticky="w", padx=10
        )

        # ── Auto-detect options ─────────────────────────────────────────
        opts_frame = ttk.LabelFrame(self, text="Auto-detect & redact")
        opts_frame.grid(row=1, column=0, sticky="ew", **pad)

        self._email_var = tk.BooleanVar()
        self._phone_var = tk.BooleanVar()
        self._link_var = tk.BooleanVar()
        self._date_var = tk.BooleanVar()
        self._timestamp_var = tk.BooleanVar()
        self._iban_var = tk.BooleanVar()
        self._bic_var = tk.BooleanVar()

        checks = [
            ("Email addresses", self._email_var),
            ("Phone numbers",   self._phone_var),
            ("Links / URLs",    self._link_var),
            ("Dates",           self._date_var),
            ("Timestamps",      self._timestamp_var),
            ("IBANs",           self._iban_var),
            ("BICs",            self._bic_var),
        ]
        for i, (label, var) in enumerate(checks):
            col, row = divmod(i, 4)
            ttk.Checkbutton(opts_frame, text=label, variable=var).grid(
                row=row, column=col, sticky="w", padx=14, pady=2
            )

        # ── Custom words / names ────────────────────────────────────────
        mask_frame = ttk.LabelFrame(self, text="Custom words / names to black out  (-m)")
        mask_frame.grid(row=2, column=0, sticky="ew", **pad)
        mask_frame.columnconfigure(0, weight=1)

        entry_row = ttk.Frame(mask_frame)
        entry_row.grid(row=0, column=0, sticky="ew", padx=6, pady=4)
        entry_row.columnconfigure(0, weight=1)

        self._mask_entry = ttk.Entry(entry_row, width=40)
        self._mask_entry.grid(row=0, column=0, sticky="ew")
        self._mask_entry.bind("<Return>", lambda _: self._add_mask())
        ttk.Button(entry_row, text="Add", command=self._add_mask).grid(row=0, column=1, padx=(6, 0))

        list_row = ttk.Frame(mask_frame)
        list_row.grid(row=1, column=0, sticky="ew", padx=6, pady=(0, 6))
        list_row.columnconfigure(0, weight=1)

        self._mask_listbox = tk.Listbox(list_row, height=4, selectmode=tk.SINGLE)
        self._mask_listbox.grid(row=0, column=0, sticky="ew")
        ttk.Button(list_row, text="Remove selected", command=self._remove_mask).grid(
            row=0, column=1, padx=(6, 0), sticky="n"
        )

        # ── Run ─────────────────────────────────────────────────────────
        run_frame = ttk.Frame(self)
        run_frame.grid(row=3, column=0, sticky="ew", **pad)
        run_frame.columnconfigure(0, weight=1)

        self._run_btn = ttk.Button(run_frame, text="Redact PDF", command=self._run)
        self._run_btn.grid(row=0, column=0, pady=4)

        # ── Log output ──────────────────────────────────────────────────
        log_frame = ttk.LabelFrame(self, text="Progress")
        log_frame.grid(row=4, column=0, sticky="nsew", **pad)
        log_frame.columnconfigure(0, weight=1)

        self._log = tk.Text(log_frame, height=10, state="disabled", wrap="word",
                            font=("Courier", 9))
        scrollbar = ttk.Scrollbar(log_frame, command=self._log.yview)
        self._log.configure(yscrollcommand=scrollbar.set)
        self._log.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")

    # ------------------------------------------------------------------
    # File pickers
    # ------------------------------------------------------------------

    def _browse_input(self):
        path = filedialog.askopenfilename(
            title="Select PDF to redact",
            filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")],
        )
        if path:
            self._input_var.set(path)
            # suggest a default output path
            if not self._output_var.get():
                stem, ext = os.path.splitext(path)
                self._output_var.set(f"{stem}_redacted{ext}")

    def _browse_output(self):
        path = filedialog.asksaveasfilename(
            title="Save redacted PDF as",
            defaultextension=".pdf",
            filetypes=[("PDF files", "*.pdf")],
        )
        if path:
            self._output_var.set(path)

    # ------------------------------------------------------------------
    # Mask list management
    # ------------------------------------------------------------------

    def _add_mask(self):
        value = self._mask_entry.get().strip()
        if not value:
            return
        if value not in self._masks:
            self._masks.append(value)
            self._mask_listbox.insert(tk.END, value)
        self._mask_entry.delete(0, tk.END)

    def _remove_mask(self):
        sel = self._mask_listbox.curselection()
        if not sel:
            return
        idx = sel[0]
        self._mask_listbox.delete(idx)
        self._masks.pop(idx)

    # ------------------------------------------------------------------
    # Redaction
    # ------------------------------------------------------------------

    def _run(self):
        input_path = self._input_var.get().strip()
        if not input_path:
            messagebox.showerror("No input file", "Please select a PDF file to redact.")
            return
        if not os.path.isfile(input_path):
            messagebox.showerror("File not found", f"Cannot find:\n{input_path}")
            return

        output_path = self._output_var.get().strip() or None

        # Build an args namespace matching what pdf_redactor expects
        args = argparse.Namespace(
            input=input_path,
            output=output_path,
            email=self._email_var.get(),
            link=self._link_var.get(),
            phonenumber=self._phone_var.get(),
            preview=False,
            geographic_code=None,
            mask=self._masks if self._masks else None,
            text=None,
            color="black",
            text_color="white",
            date=self._date_var.get(),
            timestamp=self._timestamp_var.get(),
            iban=self._iban_var.get(),
            bic=self._bic_var.get(),
            barcode=False,
            qrcode=False,
            color_hex=None,
            text_color_hex=None,
            passes=1,
        )

        self._run_btn.configure(state="disabled")
        self._log_append("── Starting redaction ──\n")

        threading.Thread(target=self._redact_thread, args=(args,), daemon=True).start()

    def _redact_thread(self, args):
        old_stdout, old_stderr = sys.stdout, sys.stderr
        writer = _QueueWriter(self._log_queue)
        sys.stdout = writer
        sys.stderr = writer
        try:
            input_is_dir = redactor.validate_input_path(args.input)
            redactor.validate_output_flag(args, input_is_dir)

            pdf_document = redactor.load_pdf(args.input)
            text_pages = redactor.extract_text_pages(pdf_document)
            pdf_document = redactor.run_redaction(args.input, pdf_document, text_pages, args)
            output_path = redactor.resolve_single_file_output_path(args.input, args.output)
            redactor.save_redactions(pdf_document, output_path)

            self._log_queue.put(f"\n✓ Done! Saved to:\n  {output_path}\n")
            self.after(0, lambda: messagebox.showinfo("Done", f"Redacted PDF saved to:\n{output_path}"))
        except Exception as exc:
            self._log_queue.put(f"\n✗ Error: {exc}\n")
            self.after(0, lambda: messagebox.showerror("Error", str(exc)))
        finally:
            sys.stdout = old_stdout
            sys.stderr = old_stderr
            self.after(0, lambda: self._run_btn.configure(state="normal"))

    # ------------------------------------------------------------------
    # Log polling
    # ------------------------------------------------------------------

    def _log_append(self, text: str):
        self._log.configure(state="normal")
        self._log.insert(tk.END, text)
        self._log.see(tk.END)
        self._log.configure(state="disabled")

    def _poll_log(self):
        try:
            while True:
                self._log_append(self._log_queue.get_nowait())
        except queue.Empty:
            pass
        self.after(100, self._poll_log)


# ---------------------------------------------------------------------------

if __name__ == "__main__":
    app = App()
    app.mainloop()
