"""Tkinter user interface for the kitchen/pizzeria prototype."""

from __future__ import annotations

import json
import queue
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Callable, Optional

from Communicator import SocketCommunicator, SocketServer


SETTINGS_PATH = Path.home() / ".kitchen_communication.json"
RECONNECT_DELAY_MS = 3000


@dataclass(frozen=True)
class AppSettings:
    mode: str
    role: str
    host: str
    port: int
    channel_id: str


def _read_settings(path: Path = SETTINGS_PATH) -> Optional[AppSettings]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("Einstellungen konnten nicht gelesen werden: {}".format(exc)) from exc

    if not isinstance(data, dict):
        raise ValueError("Die gespeicherten Einstellungen sind ungültig.")

    mode = data.get("mode")
    role = data.get("role")
    host = data.get("host", "")
    port = data.get("port")
    channel_id = data.get("channel_id")
    if (
        mode not in ("server", "client")
        or role not in ("kitchen", "pizzeria")
        or not isinstance(host, str)
        or not isinstance(port, int)
        or isinstance(port, bool)
        or not 1 <= port <= 65535
        or not isinstance(channel_id, str)
        or not 1 <= len(channel_id.strip()) <= 64
        or (mode == "client" and not host.strip())
    ):
        raise ValueError("Die gespeicherten Einstellungen sind unvollständig oder ungültig.")
    return AppSettings(mode, role, host.strip(), port, channel_id.strip())


def _write_settings(settings: AppSettings, path: Path = SETTINGS_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "mode": settings.mode,
        "role": settings.role,
        "host": settings.host,
        "port": settings.port,
        "channel_id": settings.channel_id,
    }
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


class SettingsDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Tk,
        current: Optional[AppSettings],
        on_save: Callable[[AppSettings], None],
    ) -> None:
        super().__init__(parent)
        self._on_save = on_save
        self._first_setup = current is None
        self.title("Ersteinrichtung" if self._first_setup else "Einstellungen")
        self.resizable(False, False)
        self.transient(parent)

        self.mode_var = tk.StringVar(value=current.mode if current else "")
        self.role_var = tk.StringVar(
            value=(
                "Küche"
                if current is None or current.role == "kitchen"
                else "Pizzeria"
            )
        )
        self.host_var = tk.StringVar(value=current.host if current else "")
        self.port_var = tk.StringVar(value=str(current.port) if current else "8765")
        self.channel_var = tk.StringVar(
            value=current.channel_id if current else "pizza-demo"
        )

        body = ttk.Frame(self, padding=16)
        body.grid(row=0, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)

        ttk.Label(
            body,
            text="Richte dieses Gerät einmalig ein. Es verbindet sich danach automatisch.",
            wraplength=480,
        ).grid(row=0, column=0, sticky="w", pady=(0, 12))

        mode_frame = ttk.LabelFrame(body, text="Verbindung dieses Geräts", padding=8)
        mode_frame.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        ttk.Radiobutton(
            mode_frame,
            text="Server – dieses Gerät startet den Server",
            variable=self.mode_var,
            value="server",
            command=self._update_mode,
        ).grid(row=0, column=0, sticky="w", pady=2)
        ttk.Radiobutton(
            mode_frame,
            text="Client – dieses Gerät verbindet sich zum Server",
            variable=self.mode_var,
            value="client",
            command=self._update_mode,
        ).grid(row=1, column=0, sticky="w", pady=2)

        details = ttk.Frame(body)
        details.grid(row=2, column=0, sticky="ew")
        details.columnconfigure(1, weight=1)

        ttk.Label(details, text="Betriebsrolle").grid(
            row=0, column=0, sticky="w", padx=(0, 10), pady=5
        )
        self.role_box = ttk.Combobox(
            details,
            textvariable=self.role_var,
            values=("Küche", "Pizzeria"),
            state="readonly",
            width=18,
        )
        self.role_box.grid(row=0, column=1, sticky="w", pady=5)

        ttk.Label(details, text="Kommunikations-ID").grid(
            row=1, column=0, sticky="w", padx=(0, 10), pady=5
        )
        ttk.Entry(details, textvariable=self.channel_var, width=32).grid(
            row=1, column=1, sticky="ew", pady=5
        )

        ttk.Label(details, text="Port").grid(
            row=2, column=0, sticky="w", padx=(0, 10), pady=5
        )
        ttk.Entry(details, textvariable=self.port_var, width=12).grid(
            row=2, column=1, sticky="w", pady=5
        )

        self.host_label = ttk.Label(details, text="Server-IP-Adresse")
        self.host_label.grid(row=3, column=0, sticky="w", padx=(0, 10), pady=5)
        self.host_entry = ttk.Entry(details, textvariable=self.host_var, width=32)
        self.host_entry.grid(row=3, column=1, sticky="ew", pady=5)

        self.mode_hint_var = tk.StringVar()
        ttk.Label(
            body,
            textvariable=self.mode_hint_var,
            wraplength=480,
        ).grid(row=3, column=0, sticky="w", pady=(8, 12))
        ttk.Label(
            body,
            text="Küche/Pizzeria ist unabhängig davon, ob dieses Gerät Server oder Client ist.",
            wraplength=480,
        ).grid(row=4, column=0, sticky="w", pady=(0, 12))

        buttons = ttk.Frame(body)
        buttons.grid(row=5, column=0, sticky="e")
        if not self._first_setup:
            ttk.Button(buttons, text="Abbrechen", command=self.destroy).pack(
                side="right", padx=(8, 0)
            )
        ttk.Button(
            buttons,
            text="Speichern und starten",
            command=self._save,
        ).pack(side="right")

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._update_mode()
        self.grab_set()
        self.focus_set()

    def _update_mode(self) -> None:
        is_client = self.mode_var.get() == "client"
        if is_client:
            self.host_label.grid()
            self.host_entry.grid()
        else:
            self.host_label.grid_remove()
            self.host_entry.grid_remove()
        if is_client:
            self.mode_hint_var.set(
                "Gib die lokale IP des Server-Geräts ein. Die Verbindung startet "
                "automatisch und wird bei Bedarf wiederholt."
            )
        elif self.mode_var.get() == "server":
            self.mode_hint_var.set(
                "Ein Server benötigt keine Server-Adresse. Er verbindet sich selbst "
                "über 127.0.0.1; der Client verwendet diese Geräte-IP und denselben Port."
            )
        else:
            self.mode_hint_var.set("Bitte Server oder Client auswählen.")

    def _save(self) -> None:
        mode = self.mode_var.get()
        role = "kitchen" if self.role_var.get() == "Küche" else "pizzeria"
        host = self.host_var.get().strip()
        channel_id = self.channel_var.get().strip()

        if mode not in ("server", "client"):
            messagebox.showerror("Einrichtung", "Bitte Server oder Client auswählen.", parent=self)
            return
        if mode == "client" and not host:
            messagebox.showerror(
                "Einrichtung",
                "Bitte die IP-Adresse des Server-Geräts eingeben.",
                parent=self,
            )
            return
        if not 1 <= len(channel_id) <= 64:
            messagebox.showerror(
                "Einrichtung",
                "Die Kommunikations-ID muss 1 bis 64 Zeichen lang sein.",
                parent=self,
            )
            return
        try:
            port = int(self.port_var.get())
        except ValueError:
            messagebox.showerror("Einrichtung", "Der Port muss eine Zahl sein.", parent=self)
            return
        if not 1 <= port <= 65535:
            messagebox.showerror(
                "Einrichtung",
                "Der Port muss zwischen 1 und 65535 liegen.",
                parent=self,
            )
            return

        settings = AppSettings(mode, role, host, port, channel_id)
        try:
            self._on_save(settings)
        except OSError as exc:
            messagebox.showerror(
                "Einstellungen konnten nicht gespeichert werden",
                str(exc),
                parent=self,
            )
            return
        self.destroy()

    def _on_close(self) -> None:
        if not self._first_setup:
            self.destroy()


class KitchenCommunicationApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Küche ↔ Pizzeria")
        self.root.geometry("820x620")
        self.root.minsize(620, 420)

        self.status_var = tk.StringVar(value="Bitte Verbindung einrichten.")
        self.setup_var = tk.StringVar(value="Noch nicht eingerichtet")
        self._events: queue.Queue[tuple[int, str, object]] = queue.Queue()
        self._communicator: Optional[SocketCommunicator] = None
        self._server: Optional[SocketServer] = None
        self._settings: Optional[AppSettings] = None
        self._connected = False
        self._generation = 0
        self._retry_after_id: Optional[str] = None
        self._tables: dict[str, str] = {}
        self._table_name_var = tk.StringVar(value="Tisch 2")

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self.root.after(100, self._process_events)
        self.root.after(0, self._load_or_setup)

    def _build_ui(self) -> None:
        container = ttk.Frame(self.root, padding=12)
        container.pack(fill="both", expand=True)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(1, weight=1)

        header = ttk.Frame(container)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        header.columnconfigure(0, weight=1)
        ttk.Label(header, textvariable=self.setup_var).grid(
            row=0, column=0, sticky="w"
        )
        ttk.Button(
            header, text="Einstellungen", command=self._open_settings
        ).grid(row=0, column=1, sticky="e")
        ttk.Label(header, textvariable=self.status_var).grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(6, 0)
        )

        table_frame = ttk.LabelFrame(container, text="Tische", padding=8)
        table_frame.grid(row=1, column=0, sticky="nsew")
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)

        self.table_canvas = tk.Canvas(table_frame, highlightthickness=0)
        scrollbar = ttk.Scrollbar(
            table_frame, orient="vertical", command=self.table_canvas.yview
        )
        self.table_canvas.configure(yscrollcommand=scrollbar.set)
        self.table_canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.table_list = ttk.Frame(self.table_canvas)
        self._table_window = self.table_canvas.create_window(
            (0, 0), window=self.table_list, anchor="nw"
        )
        self.table_list.bind("<Configure>", self._update_scroll_region)
        self.table_canvas.bind("<Configure>", self._resize_table_list)

        table_controls = ttk.Frame(table_frame, padding=(0, 8, 0, 0))
        table_controls.grid(row=1, column=0, columnspan=2, sticky="ew")
        ttk.Label(table_controls, text="Neuer Tischname").pack(side="left")
        ttk.Entry(
            table_controls, textvariable=self._table_name_var, width=20
        ).pack(side="left", padx=8)
        self.add_table_button = ttk.Button(
            table_controls,
            text="Tisch hinzufügen",
            command=self._add_table,
            state="disabled",
        )
        self.add_table_button.pack(side="left")

        self._render_tables()

    def _load_or_setup(self) -> None:
        try:
            settings = _read_settings()
        except ValueError as exc:
            messagebox.showwarning(
                "Einstellungen",
                "{}\nBitte richte die Verbindung erneut ein.".format(exc),
                parent=self.root,
            )
            settings = None

        if settings is None:
            self._open_settings(first_setup=True)
        else:
            self._apply_settings(settings)

    def _open_settings(self, first_setup: bool = False) -> None:
        SettingsDialog(
            self.root,
            None if first_setup else self._settings,
            self._save_and_apply_settings,
        )

    def _save_and_apply_settings(self, settings: AppSettings) -> None:
        _write_settings(settings)
        self._apply_settings(settings)

    def _apply_settings(self, settings: AppSettings) -> None:
        self._stop_communication()
        self._settings = settings
        mode_label = "Server" if settings.mode == "server" else "Client"
        role_label = "Küche" if settings.role == "kitchen" else "Pizzeria"
        self.setup_var.set(
            "{} · {} · ID: {} · Port: {}".format(
                role_label, mode_label, settings.channel_id, settings.port
            )
        )

        if settings.mode == "server":
            server = SocketServer(
                on_status=lambda text: self._post_event("status", text)
            )
            try:
                server.start(settings.port)
            except OSError as exc:
                self.status_var.set("Serverstart fehlgeschlagen: {}".format(exc))
                messagebox.showerror(
                    "Server konnte nicht starten",
                    "Port {} konnte nicht geöffnet werden.\n\n{}".format(
                        settings.port, exc
                    ),
                    parent=self.root,
                )
                self._render_tables()
                return
            self._server = server
            self.status_var.set(
                "Server läuft. Dieses Gerät verbindet sich automatisch."
            )
            self._connect("127.0.0.1")
        else:
            self.status_var.set("Verbinde mit dem gespeicherten Server ...")
            self._connect(settings.host)

    def _connect(self, host: str) -> None:
        settings = self._settings
        if settings is None:
            return

        generation = self._generation
        communicator = SocketCommunicator(
            on_snapshot=lambda tables: self._post_event(
                "snapshot", tables, generation
            ),
            on_connection=lambda connected, text: self._post_event(
                "connection", (connected, text), generation
            ),
            on_error=lambda text: self._post_event("error", text, generation),
        )
        self._communicator = communicator
        self._connected = False
        self._render_tables()
        try:
            communicator.connect(host, settings.port, settings.channel_id, settings.role)
        except (OSError, ValueError, RuntimeError) as exc:
            self._communicator = None
            self.status_var.set("Verbindungsversuch fehlgeschlagen: {}".format(exc))
            self._schedule_reconnect()

    def _post_event(
        self,
        event: str,
        payload: object,
        generation: Optional[int] = None,
    ) -> None:
        self._events.put(
            (self._generation if generation is None else generation, event, payload)
        )

    def _process_events(self) -> None:
        while True:
            try:
                generation, event, payload = self._events.get_nowait()
            except queue.Empty:
                break
            if generation != self._generation:
                continue

            if event == "snapshot" and isinstance(payload, dict):
                self._apply_snapshot(payload)
            elif event == "connection" and isinstance(payload, tuple):
                connected, text = payload
                self.status_var.set(str(text))
                self._connected = bool(connected)
                if connected:
                    self._cancel_reconnect()
                else:
                    self._communicator = None
                    self._schedule_reconnect()
                self.add_table_button.configure(
                    state="normal" if self._connected else "disabled"
                )
                self._render_tables()
            elif event == "status":
                self.status_var.set(str(payload))
            elif event == "error":
                self.status_var.set(str(payload))

        self.root.after(100, self._process_events)

    def _schedule_reconnect(self) -> None:
        if self._settings is None or self._retry_after_id is not None:
            return
        self._retry_after_id = self.root.after(
            RECONNECT_DELAY_MS, self._retry_connection
        )

    def _retry_connection(self) -> None:
        self._retry_after_id = None
        if self._settings is None or self._communicator is not None:
            return
        host = "127.0.0.1" if self._settings.mode == "server" else self._settings.host
        self.status_var.set("Verbindung wird erneut versucht ...")
        self._connect(host)

    def _cancel_reconnect(self) -> None:
        if self._retry_after_id is not None:
            self.root.after_cancel(self._retry_after_id)
            self._retry_after_id = None

    def _stop_communication(self) -> None:
        self._generation += 1
        self._cancel_reconnect()
        communicator = self._communicator
        self._communicator = None
        self._connected = False
        if communicator is not None:
            communicator.close()
        server = self._server
        self._server = None
        if server is not None:
            server.stop()
        self.add_table_button.configure(state="disabled")

    def _add_table(self) -> None:
        if self._communicator is None or not self._connected:
            return
        try:
            table = self._table_name_var.get().strip()
            self._communicator.add_table(table)
            self._table_name_var.set("")
        except (ValueError, RuntimeError) as exc:
            self.status_var.set(str(exc))

    def _perform_action(self, table: str, action: str) -> None:
        if self._communicator is None:
            return
        try:
            self._communicator.send_action(table, action)
        except RuntimeError as exc:
            self.status_var.set(str(exc))

    def _apply_snapshot(self, tables: dict[str, object]) -> None:
        valid_tables: dict[str, str] = {}
        for table, state in tables.items():
            if (
                isinstance(table, str)
                and isinstance(state, str)
                and state in ("idle", "requested", "ready")
            ):
                valid_tables[table] = state
        role = self._settings.role if self._settings is not None else "kitchen"
        for table, state in valid_tables.items():
            previous = self._tables.get(table)
            if role == "pizzeria" and previous == "idle" and state == "requested":
                self.root.bell()
            elif role == "kitchen" and previous == "requested" and state == "ready":
                self.root.bell()
        self._tables = valid_tables
        self._render_tables()

    def _render_tables(self) -> None:
        for child in self.table_list.winfo_children():
            child.destroy()

        if not self._tables:
            ttk.Label(
                self.table_list,
                text="Nach der Verbindung werden die gemeinsamen Tische hier angezeigt.",
                padding=12,
            ).grid(row=0, column=0, sticky="w")
            return

        role = self._settings.role if self._settings is not None else "kitchen"
        colors = {
            "idle": ("#dddddd", "#222222", "Bereit"),
            "requested": ("#d94a4a", "white", "Pizza angefordert"),
            "ready": ("#5da66a", "white", "Pizza fertig"),
        }
        for index, (table, state) in enumerate(
            sorted(self._tables.items(), key=lambda item: item[0].casefold())
        ):
            background, foreground, state_label = colors[state]
            frame = ttk.LabelFrame(self.table_list, text=table, padding=8)
            frame.grid(
                row=index // 3,
                column=index % 3,
                sticky="nsew",
                padx=5,
                pady=5,
            )
            self.table_list.columnconfigure(index % 3, weight=1)

            action: Optional[str] = None
            button_label = state_label
            if role == "kitchen" and state == "idle":
                action = "request"
                button_label = "Pizza anfordern"
            elif role == "pizzeria" and state == "requested":
                action = "confirm"
                button_label = "Pizza ist fertig"
            elif role == "kitchen" and state == "ready":
                action = "reset"
                button_label = "Zurücksetzen"

            button = tk.Button(
                frame,
                text=button_label,
                background=background,
                foreground=foreground,
                activebackground=background,
                relief="flat",
                width=22,
                height=3,
                state="normal" if action and self._connected else "disabled",
                command=(
                    lambda table_name=table, table_action=action: self._perform_action(
                        table_name, table_action
                    )
                )
                if action
                else None,
            )
            button.pack(fill="x")

    def _update_scroll_region(self, event: tk.Event[tk.Misc]) -> None:
        if event.widget is self.table_list:
            self.table_canvas.configure(scrollregion=self.table_canvas.bbox("all"))

    def _resize_table_list(self, event: tk.Event[tk.Misc]) -> None:
        self.table_canvas.itemconfigure(self._table_window, width=event.width)

    def _close(self) -> None:
        self._stop_communication()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    KitchenCommunicationApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
