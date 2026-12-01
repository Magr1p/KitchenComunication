"""Qt-Oberfläche für die Kommunikation zwischen Küche und Pizzeria.

Dieses Modul verwaltet:
- das Laden und Speichern der Benutzer-Einstellungen,
- die Dialoge für Netzwerk- und allgemeine Einstellungen,
- die Qt-Benutzeroberfläche mit den Tischkarten,
- die Verbindung und Wiederverbindung zum Socket-Kommunikationsmodul.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QAction, QCloseEvent, QFont, QResizeEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from Communicator import SEASON_TABLE_LIMITS, SocketCommunicator, SocketServer


# Die Einstellungen liegen außerhalb des Projektordners, damit sie lokal erhalten
# bleiben. 3000 ms Verzögerung verhindert zu schnelle Verbindungsversuche.
SETTINGS_PATH = Path.home() / ".kitchen_communication.json"
RECONNECT_DELAY_MS = 3000
TABLE_CARD_WIDTH = 250


def _natural_sort_key(value: str) -> tuple[tuple[int, int | str], ...]:
    """Liefert einen Sortierschlüssel, der Zahlen natürlich sortiert.

    Damit erscheint "Tisch 2" vor "Tisch 10". Ohne diese Funktion würde die
    lexikografische Sortierung "Tisch 10" vor "Tisch 2" anzeigen.
    """
    return tuple(
        (1, int(part)) if part.isdigit() else (0, part.casefold())
        for part in re.split(r"(\d+)", value)
    )


@dataclass(frozen=True)
class GeneralPreset:
    """Unveränderliche Kombination aus Saison, Tischanzahl und Schriftgröße."""

    season: str
    table_count: int
    font_size: str


def _default_presets() -> dict[str, GeneralPreset]:
    return {
        "Winter": GeneralPreset("winter", 20, "medium"),
        "Sommer": GeneralPreset("summer", 40, "medium"),
    }


@dataclass(frozen=True)
class AppSettings:
    """Alle Einstellungen einer App-Konfiguration.

    Die Klasse ist unveränderlich (frozen). Änderungen werden deshalb immer
    durch dataclasses.replace() als neues Einstellungsobjekt erstellt.
    """

    mode: str
    role: str
    host: str
    port: int
    channel_id: str
    season: str
    table_count: int
    font_size: str
    presets: dict[str, GeneralPreset] = field(default_factory=_default_presets)


def _read_settings(path: Path = SETTINGS_PATH) -> Optional[AppSettings]:
    """Liest und validiert die gespeicherte Konfiguration aus einer JSON-Datei."""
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
    season = data.get("season", "winter")
    table_count = data.get("table_count", 1)
    font_size = data.get("font_size", "medium")
    raw_presets = data.get("presets")
    presets: dict[str, GeneralPreset]
    if raw_presets is None:
        presets = _default_presets()
    elif isinstance(raw_presets, dict):
        presets = {}
        for name, value in raw_presets.items():
            if (
                not isinstance(name, str)
                or not 1 <= len(name.strip()) <= 32
                or not isinstance(value, dict)
            ):
                raise ValueError("Ein gespeichertes Preset ist ungültig.")
            preset_season = value.get("season")
            preset_count = value.get("table_count")
            preset_font = value.get("font_size")
            if (
                not isinstance(preset_season, str)
                or preset_season not in SEASON_TABLE_LIMITS
                or not isinstance(preset_count, int)
                or isinstance(preset_count, bool)
                or not 1 <= preset_count <= SEASON_TABLE_LIMITS[preset_season]
                or not isinstance(preset_font, str)
                or preset_font not in ("small", "medium", "large")
            ):
                raise ValueError("Ein gespeichertes Preset ist ungültig.")
            presets[name.strip()] = GeneralPreset(
                preset_season,
                preset_count,
                preset_font,
            )
        if not presets:
            raise ValueError("Es muss mindestens ein Preset gespeichert sein.")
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
        or not isinstance(season, str)
        or season not in SEASON_TABLE_LIMITS
        or not isinstance(table_count, int)
        or isinstance(table_count, bool)
        or not 1 <= table_count <= SEASON_TABLE_LIMITS[season]
        or not isinstance(font_size, str)
        or font_size not in ("small", "medium", "large")
    ):
        raise ValueError("Die gespeicherten Einstellungen sind unvollständig oder ungültig.")
    return AppSettings(
        mode,
        role,
        host.strip(),
        port,
        channel_id.strip(),
        season,
        table_count,
        font_size,
        presets,
    )


def _write_settings(settings: AppSettings, path: Path = SETTINGS_PATH) -> None:
    """Schreibt alle aktuellen Einstellungen und Presets als JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "mode": settings.mode,
        "role": settings.role,
        "host": settings.host,
        "port": settings.port,
        "channel_id": settings.channel_id,
        "season": settings.season,
        "table_count": settings.table_count,
        "font_size": settings.font_size,
        "presets": {
            name: {
                "season": preset.season,
                "table_count": preset.table_count,
                "font_size": preset.font_size,
            }
            for name, preset in settings.presets.items()
        },
    }
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


class NetworkSettingsDialog(QDialog):
    """Dialog für Server-/Client-Modus, Rolle, Kommunikations-ID und Port.

    Dieser Dialog entscheidet nicht selbst über die Netzwerkverbindung. Er
    sammelt und validiert die Eingaben und legt das Ergebnis in self.settings ab.
    """

    def __init__(
        self,
        parent: QWidget,
        current: Optional[AppSettings],
        first_setup: bool = False,
    ) -> None:
        super().__init__(parent)
        self.settings: Optional[AppSettings] = None
        self._first_setup = first_setup
        self._base_settings = current or AppSettings(
            "server",
            "kitchen",
            "",
            8765,
            "pizza-demo",
        )
        self.setWindowTitle("Ersteinrichtung" if first_setup else "Einstellungen")
        self.setMinimumWidth(480)

        self.mode_server = QRadioButton("Server – dieses Gerät startet den Server")
        self.mode_client = QRadioButton("Client – dieses Gerät verbindet sich zum Server")
        if current is not None:
            self.mode_server.setChecked(current.mode == "server")
            self.mode_client.setChecked(current.mode == "client")

        self.role_box = QComboBox()
        self.role_box.addItems(("Küche", "Pizzeria"))
        if current is not None and current.role == "pizzeria":
            self.role_box.setCurrentText("Pizzeria")

        self.channel_edit = QLineEdit(
            current.channel_id if current is not None else "pizza-demo"
        )
        self.port_edit = QLineEdit(
            str(current.port) if current is not None else "8765"
        )
        self.host_edit = QLineEdit(current.host if current is not None else "")
        self.host_edit.setPlaceholderText("z. B. 192.168.1.25")
        self.host_label = QLabel("Server-IP-Adresse")

        layout = QVBoxLayout(self)
        intro = QLabel(
            "Richte dieses Gerät einmalig ein. Es verbindet sich danach automatisch."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        mode_box = QGroupBox("Verbindung dieses Geräts")
        mode_layout = QVBoxLayout(mode_box)
        mode_layout.addWidget(self.mode_server)
        mode_layout.addWidget(self.mode_client)
        layout.addWidget(mode_box)

        form = QFormLayout()
        form.addRow("Betriebsrolle", self.role_box)
        form.addRow("Kommunikations-ID", self.channel_edit)
        form.addRow("Port", self.port_edit)
        form.addRow(self.host_label, self.host_edit)
        layout.addLayout(form)

        self.mode_hint = QLabel()
        self.mode_hint.setWordWrap(True)
        layout.addWidget(self.mode_hint)

        role_hint = QLabel(
            "Küche/Pizzeria ist unabhängig davon, ob dieses Gerät Server oder Client ist."
        )
        role_hint.setWordWrap(True)
        layout.addWidget(role_hint)

        buttons = QDialogButtonBox()
        save_button = QPushButton("Speichern und starten")
        buttons.addButton(save_button, QDialogButtonBox.ButtonRole.AcceptRole)
        if not first_setup:
            cancel_button = QPushButton("Abbrechen")
            buttons.addButton(cancel_button, QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.mode_server.toggled.connect(self._update_mode)
        self.mode_client.toggled.connect(self._update_mode)
        self._update_mode()

    def _update_mode(self) -> None:
        # Bei einem Client wird zusätzlich die Server-IP benötigt. Ein Server
        # verwendet intern 127.0.0.1 und muss keine eigene Zieladresse eingeben.
        is_client = self.mode_client.isChecked()
        self.host_label.setVisible(is_client)
        self.host_edit.setVisible(is_client)
        if is_client:
            self.mode_hint.setText(
                "Gib die lokale IP des Server-Geräts ein. Die Verbindung startet "
                "automatisch und wird bei Bedarf wiederholt."
            )
        elif self.mode_server.isChecked():
            self.mode_hint.setText(
                "Ein Server benötigt keine Server-Adresse. Er verbindet sich selbst "
                "über 127.0.0.1; der Client verwendet diese Geräte-IP und denselben Port."
            )
        else:
            self.mode_hint.setText("Bitte Server oder Client auswählen.")

    def _save(self) -> None:
        if not self.mode_server.isChecked() and not self.mode_client.isChecked():
            QMessageBox.warning(self, "Einrichtung", "Bitte Server oder Client auswählen.")
            return

        mode = "server" if self.mode_server.isChecked() else "client"
        role = "kitchen" if self.role_box.currentText() == "Küche" else "pizzeria"
        host = self.host_edit.text().strip()
        channel_id = self.channel_edit.text().strip()
        if mode == "client" and not host:
            QMessageBox.warning(
                self, "Einrichtung", "Bitte die IP-Adresse des Server-Geräts eingeben."
            )
            return
        if not 1 <= len(channel_id) <= 64:
            QMessageBox.warning(
                self,
                "Einrichtung",
                "Die Kommunikations-ID muss 1 bis 64 Zeichen lang sein.",
            )
            return
        try:
            port = int(self.port_edit.text())
        except ValueError:
            QMessageBox.warning(self, "Einrichtung", "Der Port muss eine Zahl sein.")
            return
        if not 1 <= port <= 65535:
            QMessageBox.warning(
                self, "Einrichtung", "Der Port muss zwischen 1 und 65535 liegen."
            )
            return

        self.settings = replace(
            self._base_settings,
            mode=mode,
            role=role,
            host=host,
            port=port,
            channel_id=channel_id,
        )
        self.accept()

    def reject(self) -> None:
        if not self._first_setup:
            super().reject()


class GeneralSettingsDialog(QDialog):
    """Dialog für Saison, Tischanzahl, Schriftgröße und benannte Presets."""

    def __init__(self, parent: QWidget, current: AppSettings) -> None:
        super().__init__(parent)
        self.settings: Optional[AppSettings] = None
        self._current = current
        self._presets = dict(current.presets)
        self.setWindowTitle("Allgemeine Einstellungen")
        self.setMinimumWidth(440)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.preset_box = QComboBox()
        self.preset_box.addItem("Aktuelle Einstellungen", None)
        for name in sorted(self._presets, key=str.casefold):
            self.preset_box.addItem(name, name)
        selected_preset = next(
            (
                name
                for name, preset in self._presets.items()
                if preset.season == current.season
                and preset.table_count == current.table_count
                and preset.font_size == current.font_size
            ),
            None,
        )
        if selected_preset is not None:
            self.preset_box.setCurrentIndex(
                self.preset_box.findData(selected_preset)
            )
        form.addRow("Preset", self.preset_box)

        self.season_box = QComboBox()
        self.season_box.addItem("Winter (max. 20 Tische)", "winter")
        self.season_box.addItem("Sommer (max. 40 Tische)", "summer")
        self.season_box.setCurrentIndex(
            self.season_box.findData(current.season)
        )
        form.addRow("Saison", self.season_box)

        self.table_count_spin = QSpinBox()
        self.table_count_spin.setRange(
            1, SEASON_TABLE_LIMITS[current.season]
        )
        self.table_count_spin.setValue(current.table_count)
        form.addRow("Anzahl der Tische", self.table_count_spin)

        self.font_size_box = QComboBox()
        self.font_size_box.addItem("Klein", "small")
        self.font_size_box.addItem("Mittel", "medium")
        self.font_size_box.addItem("Groß", "large")
        self.font_size_box.setCurrentIndex(
            self.font_size_box.findData(current.font_size)
        )
        form.addRow("Schriftgröße", self.font_size_box)
        layout.addLayout(form)

        preset_buttons = QHBoxLayout()
        self.save_preset_button = QPushButton("Preset speichern")
        self.new_preset_button = QPushButton("Neues Preset ...")
        preset_buttons.addWidget(self.save_preset_button)
        preset_buttons.addWidget(self.new_preset_button)
        layout.addLayout(preset_buttons)

        self.status_label = QLabel(
            "Presets können danach oben im Menü „Presets“ gestartet werden."
        )
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(
            "Speichern und starten"
        )
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.preset_box.currentIndexChanged.connect(self._load_selected_preset)
        self.season_box.currentIndexChanged.connect(self._update_table_limit)
        self.save_preset_button.clicked.connect(self._save_selected_preset)
        self.new_preset_button.clicked.connect(self._create_preset)

    def _current_preset(self) -> GeneralPreset:
        season = "summer" if self.season_box.currentIndex() == 1 else "winter"
        return GeneralPreset(
            season,
            self.table_count_spin.value(),
            str(self.font_size_box.currentData()),
        )

    def _load_selected_preset(self) -> None:
        name = self.preset_box.currentData()
        if not isinstance(name, str):
            return
        preset = self._presets.get(name)
        if preset is None:
            return
        self.season_box.setCurrentIndex(
            self.season_box.findData(preset.season)
        )
        self.table_count_spin.setValue(preset.table_count)
        self.font_size_box.setCurrentIndex(
            self.font_size_box.findData(preset.font_size)
        )

    def _update_table_limit(self) -> None:
        season = "summer" if self.season_box.currentIndex() == 1 else "winter"
        self.table_count_spin.setMaximum(SEASON_TABLE_LIMITS[season])

    def _save_selected_preset(self) -> None:
        name = self.preset_box.currentData()
        if not isinstance(name, str):
            self.status_label.setText(
                "Wähle zuerst ein vorhandenes Preset oder lege ein neues an."
            )
            return
        self._presets[name] = self._current_preset()
        self.status_label.setText(
            "Preset „{}“ wird beim Speichern übernommen.".format(name)
        )

    def _create_preset(self) -> None:
        name, accepted = QInputDialog.getText(
            self,
            "Neues Preset",
            "Name des Presets:",
        )
        if not accepted:
            return
        name = name.strip()
        if not 1 <= len(name) <= 32:
            QMessageBox.warning(
                self,
                "Preset",
                "Der Name muss zwischen 1 und 32 Zeichen lang sein.",
            )
            return
        if any(existing.casefold() == name.casefold() for existing in self._presets):
            QMessageBox.warning(
                self,
                "Preset",
                "Ein Preset mit diesem Namen existiert bereits.",
            )
            return

        self._presets[name] = self._current_preset()
        self.preset_box.addItem(name, name)
        self.preset_box.setCurrentIndex(self.preset_box.findData(name))
        self.status_label.setText(
            "Preset „{}“ angelegt. Zum Aktivieren auf „Speichern und starten“ klicken.".format(
                name
            )
        )

    def _save(self) -> None:
        preset = self._current_preset()
        self.settings = replace(
            self._current,
            season=preset.season,
            table_count=preset.table_count,
            font_size=preset.font_size,
            presets=dict(self._presets),
        )
        self.accept()


class KitchenCommunicationWindow(QMainWindow):
    """Hauptfenster der Anwendung.

    Die Signal-Slots hier sind für Qt-Thread-Sicherheit wichtig: Die
    Netzwerk-Threads dürfen die Oberfläche nicht direkt verändern. Stattdessen
    senden sie ein Qt-Signal, das in der Haupt-GUI-Thread verarbeitet wird.
    """

    snapshot_received = Signal(int, object)
    layout_received = Signal(int, str, int)
    connection_received = Signal(int, bool, str)
    error_received = Signal(int, str)
    server_status_received = Signal(int, str)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Pizzatalk – Küche und Pizzeria")
        self.resize(900, 650)
        self.setMinimumSize(300, 100)
        # self.showFullScreen()

        self._settings: Optional[AppSettings] = None
        self._communicator: Optional[SocketCommunicator] = None
        self._server: Optional[SocketServer] = None
        self._connected = False
        self._generation = 0
        self._pending_layout_update = False
        self._tables: dict[str, str] = {}
        self._table_cards: list[QGroupBox] = []

        self.snapshot_received.connect(self._handle_snapshot)
        self.layout_received.connect(self._handle_layout)
        self.connection_received.connect(self._handle_connection)
        self.error_received.connect(self._handle_error)
        self.server_status_received.connect(self._handle_server_status)

        self.retry_timer = QTimer(self)
        self.retry_timer.setSingleShot(True)
        self.retry_timer.setInterval(RECONNECT_DELAY_MS)
        self.retry_timer.timeout.connect(self._retry_connection)

        self._build_ui()
        QTimer.singleShot(0, self._load_or_setup)

    def _build_ui(self) -> None:
        settings_menu = self.menuBar().addMenu("Einstellungen")
        self.general_settings_action = QAction("Allgemein", self)
        self.general_settings_action.triggered.connect(
            self._open_general_settings
        )
        settings_menu.addAction(self.general_settings_action)
        self.network_settings_action = QAction("Netzwerk", self)
        self.network_settings_action.triggered.connect(
            self._open_network_settings
        )
        settings_menu.addAction(self.network_settings_action)
        self.presets_menu = self.menuBar().addMenu("Presets")
        self._update_menu_actions()

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(16, 14, 16, 14)


        self.status_label = QLabel("Bitte Verbindung einrichten.")
        self.status_label.setWordWrap(True)

        self.table_area = QScrollArea()
        self.table_area.setWidgetResizable(True)
        self.table_widget = QWidget()
        self.table_grid = QGridLayout(self.table_widget)
        self.table_grid.setAlignment(
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
        )
        self.table_grid.setHorizontalSpacing(8)
        self.table_area.setWidget(self.table_widget)
        layout.addWidget(self.table_area, 1)

        self._render_tables()

    def _load_or_setup(self) -> None:
        try:
            settings = _read_settings()
        except ValueError as exc:
            QMessageBox.warning(
                self,
                "Einstellungen",
                "{}\nBitte richte die Verbindung erneut ein.".format(exc),
            )
            settings = None

        if settings is None:
            self._open_network_settings(first_setup=True)
        else:
            self._apply_settings(settings)

    def _open_general_settings(self) -> None:
        if self._settings is None:
            return
        dialog = GeneralSettingsDialog(self, self._settings)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.settings is None:
            return
        previous = self._settings
        layout_changed = (
            previous.season != dialog.settings.season
            or previous.table_count != dialog.settings.table_count
        )
        try:
            _write_settings(dialog.settings)
        except OSError as exc:
            QMessageBox.critical(
                self,
                "Einstellungen konnten nicht gespeichert werden",
                str(exc),
            )
            return
        self._apply_settings(
            dialog.settings,
            layout_changed=layout_changed,
        )

    def _open_network_settings(self, first_setup: bool = False) -> None:
        dialog = NetworkSettingsDialog(self, self._settings, first_setup)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.settings is None:
            return
        previous = self._settings
        connection_changed = (
            previous is None
            or previous.mode != dialog.settings.mode
            or previous.role != dialog.settings.role
            or previous.host != dialog.settings.host
            or previous.port != dialog.settings.port
            or previous.channel_id != dialog.settings.channel_id
        )
        try:
            _write_settings(dialog.settings)
        except OSError as exc:
            QMessageBox.critical(
                self,
                "Einstellungen konnten nicht gespeichert werden",
                str(exc),
            )
            return
        self._apply_settings(
            dialog.settings,
            restart_connection=connection_changed,
        )

    def _activate_preset(self, name: str) -> None:
        if self._settings is None:
            return
        preset = self._settings.presets.get(name)
        if preset is None:
            return
        settings = replace(
            self._settings,
            season=preset.season,
            table_count=preset.table_count,
            font_size=preset.font_size,
        )
        try:
            _write_settings(settings)
        except OSError as exc:
            QMessageBox.critical(
                self,
                "Preset konnte nicht gespeichert werden",
                str(exc),
            )
            return
        self._apply_settings(
            settings,
            layout_changed=(
                settings.season != self._settings.season
                or settings.table_count != self._settings.table_count
            ),
        )

    def _update_menu_actions(self) -> None:
        configured = self._settings is not None
        self.general_settings_action.setEnabled(configured)
        self.presets_menu.setEnabled(configured)
        self.presets_menu.clear()
        if self._settings is None:
            return
        for name, preset in sorted(
            self._settings.presets.items(),
            key=lambda item: item[0].casefold(),
        ):
            action = QAction(
                "{} ({} Tische)".format(name, preset.table_count),
                self,
            )
            def activate_preset(
                checked: bool = False,
                preset_name: str = name,
            ) -> None:
                del checked
                self._activate_preset(preset_name)

            action.triggered.connect(activate_preset)
            self.presets_menu.addAction(action)

    def _apply_settings(
        self,
        settings: AppSettings,
        layout_changed: bool = False,
        restart_connection: bool = False,
    ) -> None:
        """Übernimmt Einstellungen und startet bei Bedarf die Netzwerkverbindung neu.

        layout_changed wird nur verwendet, wenn sich Saison oder Tischanzahl
        ändern, aber die Netzwerkverbindung unverändert bleibt. In diesem Fall
        wird das neue Layout an den Server gesendet.
        """
        previous = self._settings
        if previous is None:
            restart_connection = True
        if (
            previous is not None
            and previous.channel_id != settings.channel_id
        ):
            self._tables = {}
        self._settings = settings
        self._apply_font_size()
        self._update_menu_actions()

        if not restart_connection:
            if layout_changed:
                self._pending_layout_update = True
                self._send_pending_layout()
            return

        self._stop_communication()
        self._settings = settings
        self._pending_layout_update = (
            settings.mode == "server" or layout_changed
        )
        if settings.mode == "server":
            generation = self._generation
            server = SocketServer(
                on_status=lambda text, current=generation: self.server_status_received.emit(
                    current, text
                )
            )
            try:
                server.start(settings.port)
            except OSError as exc:
                self.status_label.setText(
                    "Serverstart auf Port {} fehlgeschlagen: {}".format(
                        settings.port, exc
                    )
                )
                QMessageBox.critical(
                    self,
                    "Server konnte nicht starten",
                    "Port {} konnte nicht geöffnet werden.\n\n{}".format(
                        settings.port, exc
                    ),
                )
                return
            self._server = server
            self.status_label.setText(
                "Server läuft. Dieses Gerät verbindet sich automatisch."
            )
            self._connect("127.0.0.1")
        else:
            self.status_label.setText("Verbinde mit dem gespeicherten Server ...")
            self._connect(settings.host)


    def _apply_font_size(self) -> None:
        if self._settings is None:
            return
        point_sizes = {"small": 9, "medium": 11, "large": 14}
        font = QFont(self.font())
        font.setPointSize(point_sizes[self._settings.font_size])
        self.setFont(font)
        self.centralWidget().setFont(font)

    def _connect(self, host: str) -> None:
        """Startet einen neuen Communicator und registriert dessen Rückruf-Signale."""
        settings = self._settings
        if settings is None:
            return

        # Die Generationsnummer trennt Ereignisse der alten Verbindung von
        # Ereignissen einer neu gestarteten Verbindung.
        generation = self._generation
        communicator = SocketCommunicator(
            on_snapshot=lambda tables: self.snapshot_received.emit(
                generation, tables
            ),
            on_connection=lambda connected, text: self.connection_received.emit(
                generation, connected, text
            ),
            on_error=lambda text: self.error_received.emit(generation, text),
            on_layout=lambda season, count: self.layout_received.emit(
                generation, season, count
            ),
        )
        self._communicator = communicator
        self._connected = False
        self._render_tables()
        try:
            communicator.connect(
                host, settings.port, settings.channel_id, settings.role
            )
        except (OSError, ValueError, RuntimeError) as exc:
            self._communicator = None
            self.status_label.setText(
                "Verbindungsversuch fehlgeschlagen: {}".format(exc)
            )
            self._schedule_reconnect()

    def _handle_snapshot(self, generation: int, tables: object) -> None:
        if generation != self._generation or not isinstance(tables, dict):
            return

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
                QApplication.beep()
            elif role == "kitchen" and previous == "requested" and state == "ready":
                QApplication.beep()
        self._tables = valid_tables
        self._render_tables()

    def _handle_layout(
        self,
        generation: int,
        season: str,
        table_count: int,
    ) -> None:
        if (
            generation != self._generation
            or self._settings is None
            or season not in SEASON_TABLE_LIMITS
            or not 1 <= table_count <= SEASON_TABLE_LIMITS[season]
        ):
            return
        if (
            self._settings.season == season
            and self._settings.table_count == table_count
        ):
            return

        self._settings = AppSettings(
            self._settings.mode,
            self._settings.role,
            self._settings.host,
            self._settings.port,
            self._settings.channel_id,
            season,
            table_count,
            self._settings.font_size,
            self._settings.presets,
        )
        try:
            _write_settings(self._settings)
        except OSError as exc:
            self.status_label.setText(
                "Tischlayout übernommen, aber Speichern fehlgeschlagen: {}".format(
                    exc
                )
            )

    def _send_pending_layout(self) -> None:
        if (
            not self._pending_layout_update
            or not self._connected
            or self._communicator is None
            or self._settings is None
        ):
            return
        try:
            self._communicator.set_layout(
                self._settings.season,
                self._settings.table_count,
            )
        except (ValueError, RuntimeError) as exc:
            self.status_label.setText(
                "Tischlayout konnte nicht gesendet werden: {}".format(exc)
            )
            return
        self._pending_layout_update = False

    def _handle_connection(
        self,
        generation: int,
        connected: bool,
        message: str,
    ) -> None:
        if generation != self._generation:
            return

        self._connected = connected
        self.status_label.setText(message)
        if connected:
            self.retry_timer.stop()
            self._send_pending_layout()
        else:
            self._communicator = None
            self._schedule_reconnect()
        self._render_tables()

    def _handle_error(self, generation: int, message: str) -> None:
        if generation == self._generation:
            self.status_label.setText(message)

    def _handle_server_status(self, generation: int, message: str) -> None:
        if generation == self._generation:
            self.status_label.setText(message)

    def _schedule_reconnect(self) -> None:
        if self._settings is not None and not self.retry_timer.isActive():
            self.retry_timer.start()

    def _retry_connection(self) -> None:
        if self._settings is None or self._communicator is not None:
            return
        host = (
            "127.0.0.1"
            if self._settings.mode == "server"
            else self._settings.host
        )
        self.status_label.setText("Verbindung wird erneut versucht ...")
        self._connect(host)

    def _stop_communication(self) -> None:
        self._generation += 1
        self.retry_timer.stop()
        communicator = self._communicator
        self._communicator = None
        self._connected = False
        self._pending_layout_update = False
        if communicator is not None:
            communicator.close()
        server = self._server
        self._server = None
        if server is not None:
            server.stop()

    def _perform_action(self, table: str, action: str) -> None:
        if self._communicator is None:
            return
        try:
            self._communicator.send_action(table, action)
        except RuntimeError as exc:
            self.status_label.setText(str(exc))

    def _render_tables(self) -> None:
        while self.table_grid.count():
            item = self.table_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._table_cards.clear()

        if not self._tables:
            placeholder = QLabel(
                "Nach der Verbindung werden die gemeinsamen Tische hier angezeigt."
            )
            placeholder.setWordWrap(True)
            self.table_grid.addWidget(placeholder, 0, 0)
            return

        role = self._settings.role if self._settings is not None else "kitchen"
        colors = {
            "idle": ("#dddddd", "#222222", "Bereit"),
            "requested": ("#d94a4a", "#ffffff", "Pizza angefordert"),
            "ready": ("#5da66a", "#ffffff", "Pizza fertig"),
        }
        for table, state in sorted(
            self._tables.items(), key=lambda item: _natural_sort_key(item[0])
        ):
            background, foreground, state_label = colors[state]
            card = QGroupBox(table)
            card.setFixedWidth(TABLE_CARD_WIDTH)
            card_layout = QVBoxLayout(card)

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

            button = QPushButton(button_label)
            button.setMinimumHeight(72)
            button.setMaximumWidth(250)
            button.setEnabled(bool(action) and self._connected)
            button.setStyleSheet(
                "QPushButton { background-color: %s; color: %s; "
                "border: 0; border-radius: 6px; "
                "font-weight: 600; padding: 8px; } "
                "QPushButton:disabled { background-color: %s; color: %s; }"
                % (background, foreground, background, foreground)
            )
            if action is not None:
                def perform_action(
                    checked: bool = False,
                    table_name: str = table,
                    table_action: str = action,
                ) -> None:
                    del checked
                    self._perform_action(table_name, table_action)

                button.clicked.connect(perform_action)
            card_layout.addWidget(button)
            self._table_cards.append(card)

        self._reflow_table_cards()

    def _reflow_table_cards(self) -> None:
        if not self._table_cards:
            return
        margins = self.table_grid.contentsMargins()
        available_width = (
            self.table_area.viewport().width() - margins.left() - margins.right()
        )
        spacing = self.table_grid.horizontalSpacing()
        columns = max(
            1,
            min(
                len(self._table_cards),
                (available_width + spacing) // (TABLE_CARD_WIDTH + spacing),
            ),
        )
        for index, card in enumerate(self._table_cards):
            self.table_grid.removeWidget(card)
            self.table_grid.addWidget(card, index // columns, index % columns)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_table_cards"):
            QTimer.singleShot(0, self._reflow_table_cards)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._stop_communication()
        event.accept()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Pizzatalk")
    window = KitchenCommunicationWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
