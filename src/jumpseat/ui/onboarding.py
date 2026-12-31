"""First-run Onboarding window and Settings re-entry flow."""
from __future__ import annotations

import os
import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtGui import QFont, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import settings
from ..voice.download import SpeechDownload
from . import native, theme
from .cloud_form import CloudModelForm, semantic_colors
from .doctor import CheckFailure, run_checks
from .local_form import LocalModelForm
from .permissions_tab import PermissionsList, failure_text
from .setup_actions import SetupActions
from .speech_form import SpeechSelector

WIDTH = 640


class _CheckSignals(QObject):
    finished = Signal(int, object)


class _ChoiceCard(QPushButton):
    """Selectable radio-card for Cloud vs Local on Screen 1."""

    def __init__(
        self,
        title: str,
        badge: str,
        description: str,
        meta_items: tuple[str, ...],
        *,
        accent_badge: bool = False,
    ) -> None:
        super().__init__()
        self._accent_badge = accent_badge
        self.setCheckable(True)
        self.setObjectName("choiceCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(title)
        self.setMinimumHeight(148)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 15, 16, 14)
        layout.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.title_label = QLabel(title)
        self.title_label.setFont(theme.font(14, QFont.Weight.DemiBold))
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.badge_label = QLabel(badge)
        self.badge_label.setFont(theme.font(10.5, QFont.Weight.DemiBold))
        self.badge_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.radio_dot = QLabel("")
        self.radio_dot.setObjectName("radioDot")
        self.radio_dot.setFixedSize(16, 16)
        self.radio_dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        top.addWidget(self.title_label)
        top.addWidget(self.badge_label)
        top.addStretch(1)
        top.addWidget(self.radio_dot)
        layout.addLayout(top)

        self.desc_label = QLabel(description)
        self.desc_label.setTextFormat(Qt.TextFormat.PlainText)
        self.desc_label.setWordWrap(True)
        self.desc_label.setFont(theme.font(12))
        self.desc_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.desc_label, 1)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 4, 0, 0)
        meta_row.setSpacing(12)
        self.meta_labels: list[QLabel] = []
        for item in meta_items:
            lbl = QLabel(item)
            lbl.setFont(theme.font(11.5))
            lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            meta_row.addWidget(lbl)
            self.meta_labels.append(lbl)
        meta_row.addStretch(1)
        layout.addLayout(meta_row)
        self._theme = theme.current()
        self.toggled.connect(lambda _: self.sync_radio(self._theme))

    def sync_radio(self, t: theme.Theme) -> None:
        self._theme = t
        if self.isChecked():
            self.radio_dot.setStyleSheet(
                f"border: 1.5px solid {theme.css(t.accent)}; border-radius: 8px;"
                f" background: {theme.css(t.accent)};"
            )
        else:
            self.radio_dot.setStyleSheet(
                f"border: 1.5px solid {theme.css(t.border)}; border-radius: 8px;"
                f" background: transparent;"
            )

    def restyle(self, t: theme.Theme) -> None:
        self._theme = t
        c = semantic_colors(t)
        self.title_label.setStyleSheet(f"color: {theme.css(t.text)}; background: transparent;")
        self.desc_label.setStyleSheet(f"color: {theme.css(t.muted)}; background: transparent;")
        if self._accent_badge:
            self.badge_label.setStyleSheet(
                f"color: {theme.css(t.accent)}; background: {c['accent_soft']};"
                f" border-radius: 6px; padding: 2px 7px;"
            )
        else:
            self.badge_label.setStyleSheet(
                f"color: {theme.css(t.muted)}; background: {theme.css(t.raised)};"
                f" border-radius: 6px; padding: 2px 7px;"
            )
        for lbl in self.meta_labels:
            lbl.setStyleSheet(f"color: {theme.css(t.muted)}; background: transparent;")
        self.sync_radio(t)


class OnboardingWindow(QMainWindow):
    """Guide the user through Model, Setup, Speech, and Permissions."""

    completed = Signal(object)  # emits saved settings.Settings
    cancelled = Signal()        # emits when closed before Finish setup

    def __init__(
        self,
        actions: SetupActions,
        *,
        first_run: bool = True,
        on_finished: Callable[[settings.Settings], None] | None = None,
        on_cancelled: Callable[[], None] | None = None,
        on_speech_download: Callable[[SpeechDownload], None] | None = None,
        app_speech_download: Callable[[], SpeechDownload | None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.actions = actions
        self.first_run = first_run
        self._on_finished = on_finished
        self._on_cancelled = on_cancelled
        self._on_speech_download = on_speech_download
        self._app_speech_download = app_speech_download
        self._theme = theme.current()
        self._step = 1
        self._visited_speech = False
        self._finished = False
        self._cancelled_emitted = False
        self._suppress_cancel = False
        self._checking = False
        self._check_seq = 0
        self._has_checked_permissions = False
        self._test_running = False
        self._test_ok = True
        self._test_message = ""
        self._check_signals = _CheckSignals()
        self._check_signals.finished.connect(self._on_checks_finished)

        self.setWindowTitle("Jumpseat Setup")
        self.setWindowIcon(theme.app_icon())
        self.setMinimumWidth(WIDTH)
        self.resize(WIDTH, 560)

        self._build()
        self._build_shortcuts()
        QGuiApplication.styleHints().colorSchemeChanged.connect(self.restyle)
        self.restyle()
        self._load_existing()
        self.go_to_step(1)

    def _build(self) -> None:
        root = QWidget(self)
        root.setObjectName("onboardingRoot")
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Top stepper bar
        self.stepper = QFrame()
        self.stepper.setObjectName("stepperBar")
        step_layout = QHBoxLayout(self.stepper)
        step_layout.setContentsMargins(20, 12, 20, 10)
        step_layout.setSpacing(8)
        step_layout.addStretch(1)
        self.step_buttons: dict[int, QPushButton] = {}
        self._step_seps: list[QFrame] = []
        for idx, label in enumerate(("Model", "Setup", "Speech", "Permissions"), 1):
            if idx > 1:
                sep = QFrame()
                sep.setObjectName("stepSep")
                sep.setFixedSize(18, 1)
                step_layout.addWidget(sep)
                self._step_seps.append(sep)
            btn = QPushButton(f"{idx}  {label}")
            btn.setObjectName("stepBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, n=idx: self.go_to_step(n))
            self.step_buttons[idx] = btn
            step_layout.addWidget(btn)
        step_layout.addStretch(1)
        outer.addWidget(self.stepper)

        # Pages stack
        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)

        self.stack.addWidget(self._build_step_one())
        self.stack.addWidget(self._build_step_two())
        self.stack.addWidget(self._build_step_three())
        self.stack.addWidget(self._build_step_four())

        # Footer bar
        self.footer = QFrame()
        self.footer.setObjectName("footerBar")
        footer_layout = QHBoxLayout(self.footer)
        footer_layout.setContentsMargins(26, 12, 26, 13)
        footer_layout.setSpacing(10)

        self.footer_meta = QLabel()
        self.footer_meta.setFont(theme.font(11.5))
        self.back_button = QPushButton("Back")
        self.back_button.setObjectName("quietBtn")
        self.back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_button.clicked.connect(self._go_back)
        self.next_button = QPushButton("Continue")
        self.next_button.setObjectName("accentBtn")
        self.next_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_button.clicked.connect(self._go_next)

        footer_layout.addWidget(self.footer_meta)
        footer_layout.addStretch(1)
        footer_layout.addWidget(self.back_button)
        footer_layout.addWidget(self.next_button)
        outer.addWidget(self.footer)

        self.setCentralWidget(root)

    def _build_step_one(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 18, 28, 18)
        layout.setSpacing(16)

        external = bool(os.environ.get("JUMPSEAT_SERVER_URL"))
        head = _heading(
            "Where should Jumpseat think?",
            "Choose where to send your Requests. You can change this anytime in Settings."
            if external else
            "Choose whether your Requests are handled by a cloud service or entirely on this Mac. "
            "You can change this anytime in Settings.",
        )
        self._step1_title, self._step1_sub = head[1], head[2]
        layout.addLayout(head[0])

        cards_row = QHBoxLayout()
        cards_row.setSpacing(12)
        self.mode_cloud_card = _ChoiceCard(
            "Cloud model",
            "Recommended",
            "Fast and accurate on any Mac. Sends your Request, the text of the Current window, "
            "and sometimes a screenshot to the service you pick.",
            ("Instant start", "Keychain storage"),
            accent_badge=True,
        )
        self.cloud_disclosure = self.mode_cloud_card.desc_label
        self.mode_local_card = _ChoiceCard(
            "Local model",
            "External server" if external else "On this Mac",
            ("Your Requests and Current window data go to the server set by JUMPSEAT_SERVER_URL."
             if external else
             "Processes Requests on this Mac. Needs ~5 GB of disk space and 16 GB+ memory. "
             "Works offline after a one-time download."),
            ("Server override",) if external
            else ("On-device processing", "One-time download"),
        )
        self.local_disclosure = self.mode_local_card.desc_label
        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_group.addButton(self.mode_cloud_card, 0)
        self._mode_group.addButton(self.mode_local_card, 1)
        self.mode_cloud_card.setChecked(True)
        self._mode_group.idClicked.connect(lambda _: self._on_use_changed())
        cards_row.addWidget(self.mode_cloud_card, 1)
        cards_row.addWidget(self.mode_local_card, 1)
        layout.addLayout(cards_row)

        self.blocked_note_card = QFrame()
        self.blocked_note_card.setObjectName("quietCard")
        note_layout = QHBoxLayout(self.blocked_note_card)
        note_layout.setContentsMargins(13, 10, 13, 10)
        self.blocked_note = QLabel(
            "Either way, passwords, permission pop-ups, security settings, and Terminal stay "
            "Blocked. Jumpseat won’t take Actions inside them in any Approval mode."
        )
        self.blocked_note.setTextFormat(Qt.TextFormat.PlainText)
        self.blocked_note.setWordWrap(True)
        self.blocked_note.setFont(theme.font(12))
        note_layout.addWidget(self.blocked_note)
        layout.addWidget(self.blocked_note_card)

        layout.addStretch(1)
        return page

    def _build_step_two(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 16, 28, 14)
        layout.setSpacing(12)

        self.step2_stack = QStackedWidget()

        # Cloud setup page (strictly 4 named services; no Custom URL in Onboarding)
        cloud_page = QWidget()
        c_layout = QVBoxLayout(cloud_page)
        c_layout.setContentsMargins(0, 0, 0, 0)
        c_layout.setSpacing(12)
        c_head = _heading(
            "Choose a cloud service",
            "Keys and sign-in tokens are kept in macOS Keychain, never in plain text settings.",
        )
        self._step2c_title, self._step2c_sub = c_head[1], c_head[2]
        c_layout.addLayout(c_head[0])

        self.cloud_form = CloudModelForm(self.actions, allow_custom=False, show_advanced=False)
        self.cloud_form.changed.connect(self._sync_footer)
        self.cloud_form.key_changed.connect(self._sync_footer)
        self.cloud_form.test_state_changed.connect(self._on_test_state)
        c_layout.addWidget(self.cloud_form)

        self.test_bar = QFrame()
        self.test_bar.setObjectName("quietCard")
        test_layout = QHBoxLayout(self.test_bar)
        test_layout.setContentsMargins(13, 9, 13, 9)
        test_layout.setSpacing(10)
        self.test_status = QLabel("Makes one tiny check with nothing from the screen.")
        self.test_status.setTextFormat(Qt.TextFormat.PlainText)
        self.test_status.setWordWrap(True)
        self.test_status.setFont(theme.font(11.5))
        self.test_button = QPushButton("Test connection")
        self.test_button.setObjectName("secondaryBtn")
        self.test_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_button.clicked.connect(lambda: self.cloud_form.test_connection())
        test_layout.addWidget(self.test_status, 1)
        test_layout.addWidget(self.test_button)
        c_layout.addWidget(self.test_bar)
        c_layout.addStretch(1)

        # Local setup page (Holo 3.1 4B / 9B + readiness + cancellable download)
        local_page = QWidget()
        l_layout = QVBoxLayout(local_page)
        l_layout.setContentsMargins(0, 0, 0, 0)
        l_layout.setSpacing(12)
        l_head = _heading(
            "Set up local model",
            "JUMPSEAT_SERVER_URL overrides the server on this Mac."
            if os.environ.get("JUMPSEAT_SERVER_URL") else
            "Runs on this Mac after a one-time download (~4–7 GB disk space). "
            "No account or API key needed.",
        )
        self._step2l_title, self._step2l_sub = l_head[1], l_head[2]
        l_layout.addLayout(l_head[0])

        self.local_form = LocalModelForm(self.actions)
        self.local_form.changed.connect(self._sync_footer)
        self.local_form.download_state_changed.connect(lambda _: self._sync_footer())
        l_layout.addWidget(self.local_form)
        l_layout.addStretch(1)

        self.step2_stack.addWidget(cloud_page)
        self.step2_stack.addWidget(local_page)
        layout.addWidget(self.step2_stack, 1)
        return page

    def _build_step_three(self) -> QWidget:
        self.speech_form = SpeechSelector(
            self.actions, require_cloud_test=True, app_download=self._app_speech_download,
        )
        self.speech_form.changed.connect(self._sync_footer)
        self.speech_form.cloud_test_changed.connect(self._sync_footer)
        self.cloud_form.key_changed.connect(self.speech_form.gemini_key_changed)
        self.speech_form.key_changed.connect(self._speech_key_changed)
        return self.speech_form

    def _build_step_four(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 18, 28, 16)
        layout.setSpacing(14)

        head = _heading(
            "Permissions",
            "macOS asks you to turn these on in System Settings. You can change them later anytime.",
        )
        self._step4_title, self._step4_sub = head[1], head[2]
        layout.addLayout(head[0])

        self.permissions_list = PermissionsList(on_open_pane=self._open_system_settings)
        layout.addWidget(self.permissions_list)

        recheck_row = QHBoxLayout()
        recheck_row.setSpacing(10)
        self.recheck_button = QPushButton("Re-check")
        self.recheck_button.setObjectName("secondaryBtn")
        self.recheck_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.recheck_button.clicked.connect(self.recheck_permissions)
        self.permissions_status = QLabel("")
        self.permissions_status.setTextFormat(Qt.TextFormat.PlainText)
        self.permissions_status.setFont(theme.font(11.5))
        self.permissions_status.setWordWrap(True)
        recheck_row.addWidget(self.recheck_button)
        recheck_row.addWidget(self.permissions_status, 1)
        layout.addLayout(recheck_row)

        self.usage_hint_card = QFrame()
        self.usage_hint_card.setObjectName("quietCard")
        hint_layout = QHBoxLayout(self.usage_hint_card)
        hint_layout.setContentsMargins(13, 10, 13, 10)
        self.usage_hint = QLabel("Hold right Option to talk, or tap it twice to type.")
        self.usage_hint.setTextFormat(Qt.TextFormat.PlainText)
        self.usage_hint.setWordWrap(True)
        self.usage_hint.setFont(theme.font(12))
        hint_layout.addWidget(self.usage_hint)
        layout.addWidget(self.usage_hint_card)

        self.save_error = QLabel("")
        self.save_error.setTextFormat(Qt.TextFormat.PlainText)
        self.save_error.setWordWrap(True)
        self.save_error.setFont(theme.font(11.5))
        self.save_error.hide()
        layout.addWidget(self.save_error)

        layout.addStretch(1)
        return page

    def _build_shortcuts(self) -> None:
        close_shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Close), self)
        close_shortcut.activated.connect(self.close)
        esc_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        esc_shortcut.activated.connect(self._handle_escape)

    # Public API

    def current_step(self) -> int:
        return self._step

    def selected_use(self) -> str:
        return "local" if self.mode_local_card.isChecked() else "cloud"

    def select_use(self, use: str) -> None:
        if use == "local":
            self.mode_local_card.setChecked(True)
        else:
            self.mode_cloud_card.setChecked(True)
        self._on_use_changed()

    def go_to_step(self, step: int) -> None:
        target = max(1, min(4, step))
        if target == 4 and self._step != 4 and self._visited_speech:
            if self.speech_form.validation_error():
                return
            self.speech_form.prepare_download()
        self._step = target
        self.stack.setCurrentIndex(target - 1)
        if target == 2:
            is_local = self.selected_use() == "local"
            self.step2_stack.setCurrentIndex(1 if is_local else 0)
            if is_local:
                self.local_form.refresh_status()
            else:
                self.cloud_form.refresh_models()
        elif target == 3:
            self._visited_speech = True
        elif target == 4 and not self._has_checked_permissions and not self._checking:
            self.recheck_permissions()
        self._update_stepper()
        self._sync_footer()

    def recheck_permissions(self) -> None:
        if self._checking:
            return
        self._check_seq += 1
        seq = self._check_seq
        self._checking = True
        self.recheck_button.setEnabled(False)
        self.recheck_button.setText("Checking…")
        self.permissions_status.setText("")

        checker = self.actions.check_system
        if checker is None:
            self._on_checks_finished(seq, [])
            return

        def worker() -> None:
            self._check_signals.finished.emit(seq, run_checks(checker))

        threading.Thread(target=worker, name="onboarding-check", daemon=True).start()

    def present(self) -> None:
        if self.isVisible():
            native.show_interactive(self)
            return
        self._finished = False
        self._cancelled_emitted = False
        self._suppress_cancel = False
        self._visited_speech = False
        self._has_checked_permissions = False
        self.save_error.clear()
        self.save_error.hide()
        self._load_existing()
        self.go_to_step(1)
        native.show_interactive(self)

    def dismiss_silently(self) -> None:
        """Closes the window during app shutdown without emitting cancelled."""
        self._suppress_cancel = True
        self.close()

    def finish(self) -> bool:
        use = self.selected_use()
        if use == "cloud":
            err = self.cloud_form.validation_error()
            if err:
                self.save_error.setText(err)
                self.save_error.show()
                return False
            if not self.cloud_form.connected():
                self.save_error.setText("Return to Setup to sign in or save an API key.")
                self.save_error.show()
                return False
        elif self.local_form.is_downloading():
            return False

        error = self.speech_form.validation_error()
        if error:
            self.save_error.setText(error)
            self.save_error.show()
            return False

        try:
            had_config = os.path.lexists(settings.path())
            current = settings.read_existing()
            next_cloud = self.cloud_form.draft_cloud() if use == "cloud" else current.cloud
            cloud_models = current.cloud_models
            cloud_thinking = current.cloud_thinking
            cloud_tiers = current.cloud_tiers
            if use == "cloud":
                to_record = (current.cloud, next_cloud) if had_config else (next_cloud,)
                cloud_models = settings.with_saved_cloud_model(cloud_models, *to_record)
                cloud_thinking = settings.with_saved_cloud_thinking(cloud_thinking, *to_record)
                cloud_tiers = settings.with_saved_cloud_tier(cloud_tiers, *to_record)
            updated = settings.Settings(
                use=use,
                cloud=next_cloud,
                never=current.never,
                local=self.local_form.draft_local() if use == "local" else current.local,
                approve=current.approve,
                cloud_models=cloud_models,
                cloud_thinking=cloud_thinking,
                cloud_tiers=cloud_tiers,
                speech=self.speech_form.draft_speech(),
                remember_seconds=current.remember_seconds,
                remember_requests=current.remember_requests,
                remember_minutes=current.remember_minutes,
            )
            settings.save(updated)
        except settings.SettingsError as error:
            self.save_error.setText(str(error))
            self.save_error.show()
            return False

        self.save_error.clear()
        self.save_error.hide()
        self._finished = True
        self.cloud_form.cancel_active()
        self.local_form.cancel_download()
        download = self.speech_form.take_download()
        if download is not None and self._on_speech_download is not None:
            self._on_speech_download(download)
        self.completed.emit(updated)
        if self._on_finished is not None:
            self._on_finished(updated)
        self.close()
        return True

    def keyPressEvent(self, event) -> None:
        if event.matches(QKeySequence.StandardKey.Close):
            self.close()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and self._handle_escape():
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        self._check_seq += 1
        self._checking = False
        self.cloud_form.end_session()
        self.local_form.cancel_download()
        if not self._finished:
            self.speech_form.discard_download()
        native.leave_interactive(self)
        if not self._finished and not self._cancelled_emitted and not self._suppress_cancel:
            self._cancelled_emitted = True
            self.cancelled.emit()
            if self._on_cancelled is not None:
                self._on_cancelled()
        super().closeEvent(event)

    def restyle(self) -> None:
        t = self._theme = theme.current()
        c = semantic_colors(t)
        self.setPalette(theme.palette(t))
        self.setStyleSheet(
            f"QMainWindow, QWidget#onboardingRoot {{ background: {theme.css(t.surface)}; }}"
            f"QWidget {{ color: {theme.css(t.text)}; }}"
            f"QLabel {{ background: transparent; }}"
            f"QFrame#stepperBar {{ background: {c['toolbar_bg']};"
            f" border-bottom: 1px solid {theme.css(t.border)}; }}"
            f"QFrame#stepSep {{ background: {theme.css(t.border)}; border: 0; }}"
            f"QPushButton#stepBtn {{ background: transparent; color: {theme.css(t.muted)};"
            f" border: 0; border-radius: 11px; padding: 4px 11px; font-size: 12px;"
            f" font-weight: 500; }}"
            f"QPushButton#stepBtn:hover {{ background: {theme.css(t.raised)};"
            f" color: {theme.css(t.text)}; }}"
            f"QPushButton#stepBtn[current='true'] {{ background: {c['accent_soft']};"
            f" color: {theme.css(t.accent)}; font-weight: 600; }}"
            f"QPushButton#choiceCard {{ text-align: left; background: {c['group_bg']};"
            f" border: 1.5px solid {theme.css(t.border)}; border-radius: 11px; }}"
            f"QPushButton#choiceCard:hover {{ background: {theme.css(t.hover)}; }}"
            f"QPushButton#choiceCard:checked {{ background: {c['accent_soft']};"
            f" border-color: {theme.css(t.accent)}; }}"
            f"QFrame#quietCard {{ background: {theme.css(t.raised)};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 9px; }}"
            f"QFrame#footerBar {{ background: {c['toolbar_bg']};"
            f" border-top: 1px solid {theme.css(t.border)}; }}"
            f"QPushButton#secondaryBtn {{ background: {theme.css(t.raised)};"
            f" color: {theme.css(t.text)}; border: 1px solid {theme.css(t.border)};"
            f" border-radius: 7px; padding: 5px 12px; font-weight: 500; }}"
            f"QPushButton#secondaryBtn:hover {{ background: {theme.css(t.hover)}; }}"
            f"QPushButton#secondaryBtn:disabled {{ color: {theme.css(t.muted)}; }}"
            f"QPushButton#quietBtn {{ background: transparent; color: {theme.css(t.muted)};"
            f" border: 1px solid transparent; border-radius: 7px; padding: 5px 12px; }}"
            f"QPushButton#quietBtn:hover {{ background: {theme.css(t.raised)};"
            f" color: {theme.css(t.text)}; }}"
            f"QPushButton#accentBtn {{ background: {theme.css(t.accent)};"
            f" color: {theme.css(t.on_accent)}; border: 1px solid transparent;"
            f" border-radius: 7px; padding: 6px 16px; font-weight: 600; }}"
            f"QPushButton#accentBtn:disabled {{ background: {theme.css(t.raised)};"
            f" color: {theme.css(t.muted)}; border-color: {theme.css(t.border)}; }}"
            + theme.scrollbar_qss(t)
        )
        for title in (self._step1_title, self._step2c_title, self._step2l_title,
                      self._step4_title):
            title.setStyleSheet(f"color: {theme.css(t.text)}")
        for sub in (self._step1_sub, self._step2c_sub, self._step2l_sub, self._step4_sub):
            sub.setStyleSheet(f"color: {theme.css(t.muted)}")
        self.mode_cloud_card.restyle(t)
        self.mode_local_card.restyle(t)
        self.blocked_note.setStyleSheet(f"color: {theme.css(t.muted)}")
        self.usage_hint.setStyleSheet(f"color: {theme.css(t.text)}")
        self.footer_meta.setStyleSheet(f"color: {theme.css(t.muted)}")
        self.permissions_status.setStyleSheet(f"color: {theme.css(t.muted)}")
        self.save_error.setStyleSheet(f"color: {theme.css(t.accent)}")
        self.cloud_form.restyle()
        self.local_form.restyle()
        self.speech_form.restyle()
        self.permissions_list.restyle(t)
        self._apply_test_status_style()
        self._update_stepper()

    # Internals

    def _load_existing(self) -> None:
        try:
            loaded = settings.read_existing()
        except settings.SettingsError:
            loaded = settings.Settings()
        self.cloud_form.load_cloud(
            loaded.cloud,
            refresh=False,
            saved_models=dict(loaded.cloud_models),
            saved_thinking=dict(loaded.cloud_thinking),
            saved_tiers=dict(loaded.cloud_tiers),
        )  # step 2 does
        self.local_form.load_local(loaded.local, refresh=False)  # step 2 does
        self.speech_form.load_speech(loaded.speech if os.path.lexists(settings.path()) else None)
        if loaded.use == "local":
            self.mode_local_card.setChecked(True)
        else:
            self.mode_cloud_card.setChecked(True)
        self._update_stepper()

    def _on_use_changed(self) -> None:
        if self.selected_use() == "local":
            self.cloud_form.end_session()
        else:
            self.local_form.cancel_download()
        if self._step == 2:
            is_local = self.selected_use() == "local"
            self.step2_stack.setCurrentIndex(1 if is_local else 0)
            if is_local:
                self.local_form.refresh_status()
            else:
                self.cloud_form.refresh_models()
        self._sync_footer()

    def _update_stepper(self) -> None:
        for idx, btn in self.step_buttons.items():
            btn.setProperty("current", "true" if idx == self._step else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _sync_footer(self) -> None:
        can_enter_speech = (not self.local_form.is_downloading() if self.selected_use() == "local"
                            else self.cloud_form.connected() and not self.cloud_form.validation_error())
        can_finish = can_enter_speech and not self.speech_form.validation_error()
        self.step_buttons[3].setEnabled(can_enter_speech)
        self.step_buttons[4].setEnabled(self._visited_speech and can_finish)
        self.footer_meta.setText(f"{self._step} of 4")
        self.back_button.setVisible(self._step > 1)
        if self._step == 1:
            self.next_button.setText("Continue")
            self.next_button.setEnabled(True)
        elif self._step == 2:
            self.next_button.setText("Continue")
            self.next_button.setEnabled(can_enter_speech)
            if self.selected_use() == "cloud":
                error = self.cloud_form.validation_error()
                self.test_button.setEnabled(not self._test_running and not error)
        else:
            self.next_button.setText("Next" if self._step == 3 else "Finish setup")
            self.next_button.setEnabled(can_finish)

    def _go_back(self) -> None:
        if self._step > 1:
            self.go_to_step(self._step - 1)

    def _go_next(self) -> None:
        if self._step < 4:
            self.go_to_step(self._step + 1)
        else:
            self.finish()

    def _handle_escape(self) -> bool:
        if self._step == 3:
            return self.speech_form.cancel_active()
        if self.selected_use() == "cloud":
            return self.cloud_form.cancel_active()
        if self.local_form.is_downloading():
            return self.local_form.cancel_download()
        return False

    def _speech_key_changed(self, host: str) -> None:
        service = self.cloud_form.current_service()
        if service is not None and service.host == host:
            self.cloud_form.refresh_key_status()

    def _on_test_state(self, running: bool, message: str, ok: bool) -> None:
        self._test_running = running
        self._test_message = message
        self._test_ok = ok
        self.test_status.setText(
            message or "Makes one tiny check with nothing from the screen."
        )
        self._apply_test_status_style()
        self._sync_footer()

    def _apply_test_status_style(self) -> None:
        c = semantic_colors(self._theme)
        if self._test_running or not self._test_message:
            color = theme.css(self._theme.muted)
        else:
            color = c["ok"] if self._test_ok else theme.css(self._theme.accent)
        self.test_status.setStyleSheet(f"color: {color}")

    def _open_system_settings(self, pane: str) -> None:
        if self.actions.open_system_settings is not None:
            self.actions.open_system_settings(pane)

    @Slot(int, object)
    def _on_checks_finished(self, seq: int, results: object) -> None:
        if seq != self._check_seq:
            return
        self._checking = False
        self._has_checked_permissions = True
        self.recheck_button.setEnabled(True)
        self.recheck_button.setText("Re-check")
        if isinstance(results, CheckFailure):
            self.permissions_list.show_unknown()
            self.permissions_status.setText(failure_text(results))
            return
        checks = list(results)
        self.permissions_list.update_from_checks(checks)
        if not checks:
            self.permissions_status.setText("System checks are not available.")
            return
        required_ok = all(c.ok for c in checks if c.required)
        if required_ok:
            self.permissions_status.setText("Everything needed is in place.")
        else:
            self.permissions_status.setText("Allow the required item, then click Re-check.")


def _heading(title: str, subtitle: str) -> tuple[QVBoxLayout, QLabel, QLabel]:
    col = QVBoxLayout()
    col.setContentsMargins(0, 0, 0, 0)
    col.setSpacing(5)
    title_lbl = QLabel(title)
    title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    title_lbl.setFont(theme.font(19, QFont.Weight.DemiBold))
    sub_lbl = QLabel(subtitle)
    sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    sub_lbl.setWordWrap(True)
    sub_lbl.setFont(theme.font(12.5))
    col.addWidget(title_lbl)
    col.addWidget(sub_lbl)
    return col, title_lbl, sub_lbl
