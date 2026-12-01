"""TCP communication for the kitchen/pizzeria prototype."""

from __future__ import annotations

import json
import socket
import threading
from dataclasses import dataclass, field
from typing import BinaryIO, Callable, Optional


MAX_MESSAGE_SIZE = 4096
VALID_ROLES = {"kitchen", "pizzeria"}
VALID_STATES = {"idle", "requested", "ready"}
SEASON_TABLE_LIMITS = {"winter": 20, "summer": 40}


def _encode_message(message: dict[str, object]) -> bytes:
    return (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")


def _read_message(stream: BinaryIO) -> Optional[dict[str, object]]:
    line = stream.readline(MAX_MESSAGE_SIZE + 1)
    if not line:
        return None
    if len(line) > MAX_MESSAGE_SIZE or not line.endswith(b"\n"):
        raise ValueError("Nachricht ist zu groß oder nicht vollständig.")
    message = json.loads(line.decode("utf-8"))
    if not isinstance(message, dict):
        raise ValueError("Ungültiges Nachrichtenformat.")
    return message


@dataclass(eq=False)
class _ClientConnection:
    connection: socket.socket
    stream: BinaryIO
    channel_id: str
    role: str
    send_lock: threading.Lock = field(default_factory=threading.Lock)


class SocketServer:
    """Relays table state between clients in the same communication ID."""

    def __init__(
        self,
        on_status: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._on_status = on_status or (lambda _message: None)
        self._stop_event = threading.Event()
        self._lock = threading.RLock()
        self._listener: Optional[socket.socket] = None
        self._accept_thread: Optional[threading.Thread] = None
        self._clients: set[_ClientConnection] = set()
        self._rooms: dict[str, dict[str, str]] = {}
        self._room_layouts: dict[str, dict[str, object]] = {}

    def start(self, port: int, host: str = "0.0.0.0") -> None:
        if self._listener is not None:
            raise RuntimeError("Der Server läuft bereits.")

        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((host, port))
            listener.listen()
            listener.settimeout(0.5)
        except OSError:
            listener.close()
            raise

        self._stop_event.clear()
        self._listener = listener
        self._accept_thread = threading.Thread(
            target=self._accept_clients,
            name="kitchen-socket-server",
            daemon=True,
        )
        self._accept_thread.start()
        self._on_status("Server läuft auf Port {}.".format(port))

    def stop(self) -> None:
        self._stop_event.set()
        listener = self._listener
        self._listener = None
        if listener is not None:
            listener.close()

        with self._lock:
            clients = list(self._clients)
        for client in clients:
            self._close_client(client)

        thread = self._accept_thread
        self._accept_thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1)

    def _accept_clients(self) -> None:
        listener = self._listener
        if listener is None:
            return

        while not self._stop_event.is_set():
            try:
                connection, _address = listener.accept()
            except socket.timeout:
                continue
            except OSError as exc:
                if not self._stop_event.is_set():
                    self._on_status("Serverfehler: {}".format(exc))
                return

            threading.Thread(
                target=self._handle_client,
                args=(connection,),
                name="kitchen-client",
                daemon=True,
            ).start()

    def _handle_client(self, connection: socket.socket) -> None:
        stream = connection.makefile("rb")
        client: Optional[_ClientConnection] = None
        try:
            connection.settimeout(15)
            hello = _read_message(stream)
            if hello is None or hello.get("type") != "hello":
                raise ValueError("Verbindungsaufbau fehlgeschlagen.")

            channel_id = hello.get("channel")
            role = hello.get("role")
            if not isinstance(channel_id, str) or not 1 <= len(channel_id) <= 64:
                raise ValueError("Die Kommunikations-ID muss 1 bis 64 Zeichen lang sein.")
            if role not in VALID_ROLES:
                raise ValueError("Ungültige Rolle.")

            connection.settimeout(None)
            client = _ClientConnection(connection, stream, channel_id, role)
            with self._lock:
                self._clients.add(client)
                self._rooms.setdefault(channel_id, {"Tisch 1": "idle"})
                self._room_layouts.setdefault(
                    channel_id,
                    {"season": "winter", "table_count": 1},
                )
            self._send_snapshot(client)
            self._on_status("Gerät mit ID '{}' verbunden.".format(channel_id))

            while not self._stop_event.is_set():
                message = _read_message(stream)
                if message is None:
                    break
                self._process_message(client, message)
        except (OSError, UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
            if client is not None and not self._stop_event.is_set():
                self._send_to(client, {"type": "error", "message": str(exc)})
        finally:
            if client is not None:
                self._close_client(client)
            else:
                try:
                    stream.close()
                finally:
                    connection.close()

    def _process_message(
        self,
        client: _ClientConnection,
        message: dict[str, object],
    ) -> None:
        message_type = message.get("type")
        if message_type == "set_layout":
            season = message.get("season")
            table_count = message.get("table_count")
            if (
                not isinstance(season, str)
                or season not in SEASON_TABLE_LIMITS
                or not isinstance(table_count, int)
                or isinstance(table_count, bool)
                or not 1 <= table_count <= SEASON_TABLE_LIMITS[season]
            ):
                self._send_to(
                    client,
                    {
                        "type": "error",
                        "message": "Ungültige Saison oder Tischanzahl.",
                    },
                )
                return

            with self._lock:
                previous_tables = self._rooms.setdefault(
                    client.channel_id, {"Tisch 1": "idle"}
                )
                self._rooms[client.channel_id] = {
                    "Tisch {}".format(number): previous_tables.get(
                        "Tisch {}".format(number), "idle"
                    )
                    for number in range(1, table_count + 1)
                }
                self._room_layouts[client.channel_id] = {
                    "season": season,
                    "table_count": table_count,
                }
            self._broadcast_snapshot(client.channel_id)
            return

        if message_type == "add_table":
            table = message.get("table")
            if not isinstance(table, str) or not 1 <= len(table.strip()) <= 40:
                self._send_to(
                    client,
                    {"type": "error", "message": "Der Tischname muss 1 bis 40 Zeichen lang sein."},
                )
                return
            table = table.strip()
            with self._lock:
                self._rooms.setdefault(client.channel_id, {"Tisch 1": "idle"})
                self._rooms[client.channel_id].setdefault(table, "idle")
            self._broadcast_snapshot(client.channel_id)
            return

        if message_type != "action":
            self._send_to(
                client,
                {"type": "error", "message": "Unbekannter Nachrichtentyp."},
            )
            return

        table = message.get("table")
        action = message.get("action")
        if not isinstance(table, str) or not isinstance(action, str):
            self._send_to(client, {"type": "error", "message": "Ungültiger Tisch."})
            return

        transitions = {
            ("kitchen", "idle", "request"): "requested",
            ("pizzeria", "requested", "confirm"): "ready",
            ("kitchen", "ready", "reset"): "idle",
        }
        with self._lock:
            tables = self._rooms.get(client.channel_id, {})
            current_state = tables.get(table)
            next_state = transitions.get((client.role, current_state, action))
            if next_state is not None:
                tables[table] = next_state

        if next_state is None:
            self._send_to(
                client,
                {
                    "type": "error",
                    "message": "Diese Aktion ist für Rolle und Tischstatus nicht möglich.",
                },
            )
            return
        self._broadcast_snapshot(client.channel_id)

    def _snapshot(self, channel_id: str) -> dict[str, object]:
        with self._lock:
            tables = dict(self._rooms.get(channel_id, {"Tisch 1": "idle"}))
            layout = dict(
                self._room_layouts.get(
                    channel_id,
                    {"season": "winter", "table_count": 1},
                )
            )
        return {
            "type": "snapshot",
            "tables": tables,
            "season": layout["season"],
            "table_count": layout["table_count"],
        }

    def _send_snapshot(self, client: _ClientConnection) -> None:
        self._send_to(client, self._snapshot(client.channel_id))

    def _broadcast_snapshot(self, channel_id: str) -> None:
        message = self._snapshot(channel_id)
        with self._lock:
            clients = [
                client for client in self._clients
                if client.channel_id == channel_id
            ]
        for client in clients:
            if not self._send_to(client, message):
                self._close_client(client)

    @staticmethod
    def _send_to(client: _ClientConnection, message: dict[str, object]) -> bool:
        try:
            with client.send_lock:
                client.connection.sendall(_encode_message(message))
            return True
        except OSError:
            return False

    def _close_client(self, client: _ClientConnection) -> None:
        with self._lock:
            self._clients.discard(client)
        try:
            client.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            client.stream.close()
        except OSError:
            pass
        client.connection.close()


class SocketCommunicator:
    """Asynchronous socket client used by the Tkinter interface."""

    def __init__(
        self,
        on_snapshot: Callable[[dict[str, str]], None],
        on_connection: Callable[[bool, str], None],
        on_error: Callable[[str], None],
        on_layout: Optional[Callable[[str, int], None]] = None,
    ) -> None:
        self._on_snapshot = on_snapshot
        self._on_connection = on_connection
        self._on_error = on_error
        self._on_layout = on_layout
        self._stop_event = threading.Event()
        self._send_lock = threading.Lock()
        self._socket_lock = threading.Lock()
        self._socket: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None

    def connect(self, host: str, port: int, channel_id: str, role: str) -> None:
        if not host.strip():
            raise ValueError("Bitte eine Server-Adresse eingeben.")
        if not 1 <= len(channel_id) <= 64:
            raise ValueError("Die Kommunikations-ID muss 1 bis 64 Zeichen lang sein.")
        if role not in VALID_ROLES:
            raise ValueError("Bitte Küche oder Pizzeria auswählen.")
        if self._thread is not None and self._thread.is_alive():
            raise RuntimeError("Es besteht bereits ein Verbindungsversuch.")

        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            args=(host.strip(), port, channel_id, role),
            name="kitchen-socket-client",
            daemon=True,
        )
        self._thread.start()

    def add_table(self, table: str) -> None:
        if not 1 <= len(table.strip()) <= 40:
            raise ValueError("Der Tischname muss 1 bis 40 Zeichen lang sein.")
        self._send({"type": "add_table", "table": table.strip()})

    def send_action(self, table: str, action: str) -> None:
        self._send({"type": "action", "table": table, "action": action})

    def set_layout(self, season: str, table_count: int) -> None:
        if season not in SEASON_TABLE_LIMITS:
            raise ValueError("Unbekannte Saison.")
        if (
            not isinstance(table_count, int)
            or isinstance(table_count, bool)
            or not 1 <= table_count <= SEASON_TABLE_LIMITS[season]
        ):
            raise ValueError("Ungültige Tischanzahl für diese Saison.")
        self._send(
            {
                "type": "set_layout",
                "season": season,
                "table_count": table_count,
            }
        )

    def close(self) -> None:
        self._stop_event.set()
        with self._socket_lock:
            connection = self._socket
            self._socket = None
        if connection is not None:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            connection.close()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1)
        self._thread = None

    def _send(self, message: dict[str, object]) -> None:
        with self._send_lock:
            with self._socket_lock:
                connection = self._socket
            if connection is None or self._stop_event.is_set():
                raise RuntimeError("Es besteht keine aktive Serververbindung.")
            try:
                connection.sendall(_encode_message(message))
            except OSError as exc:
                raise RuntimeError("Senden fehlgeschlagen: {}".format(exc)) from exc

    def _run(self, host: str, port: int, channel_id: str, role: str) -> None:
        connection: Optional[socket.socket] = None
        try:
            connection = socket.create_connection((host, port), timeout=5)
            connection.settimeout(None)
            with self._socket_lock:
                if self._stop_event.is_set():
                    connection.close()
                    return
                self._socket = connection

            with self._send_lock:
                connection.sendall(
                    _encode_message(
                        {"type": "hello", "channel": channel_id, "role": role}
                    )
                )
            self._on_connection(True, "Verbunden mit {}:{}.".format(host, port))

            stream = connection.makefile("rb")
            try:
                while not self._stop_event.is_set():
                    message = _read_message(stream)
                    if message is None:
                        break
                    if message.get("type") == "snapshot":
                        tables = message.get("tables")
                        if isinstance(tables, dict) and all(
                            isinstance(table, str)
                            and isinstance(state, str)
                            and state in VALID_STATES
                            for table, state in tables.items()
                        ):
                            self._on_snapshot(tables)
                            season = message.get("season")
                            table_count = message.get("table_count")
                            if (
                                isinstance(season, str)
                                and season in SEASON_TABLE_LIMITS
                                and isinstance(table_count, int)
                                and not isinstance(table_count, bool)
                                and 1 <= table_count <= SEASON_TABLE_LIMITS[season]
                            ):
                                if self._on_layout is not None:
                                    self._on_layout(season, table_count)
                            elif "season" in message or "table_count" in message:
                                self._on_error(
                                    "Der Server hat ungültige Layoutdaten gesendet."
                                )
                        else:
                            self._on_error("Der Server hat ungültige Tischdaten gesendet.")
                    elif message.get("type") == "error":
                        error = message.get("message")
                        self._on_error(str(error))
            finally:
                stream.close()
        except (OSError, UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
            if not self._stop_event.is_set():
                self._on_connection(False, "Verbindung fehlgeschlagen: {}".format(exc))
        finally:
            with self._socket_lock:
                if self._socket is connection:
                    self._socket = None
            if connection is not None:
                connection.close()
            if self._stop_event.is_set():
                self._on_connection(False, "Verbindung getrennt.")
            elif connection is not None:
                self._on_connection(False, "Die Verbindung zum Server wurde beendet.")