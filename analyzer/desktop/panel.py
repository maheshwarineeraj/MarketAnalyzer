"""The control panel window.

Everything the menu bar item can do, laid out where it can be seen at once:
what the server is doing, the buttons that change it, and the log that
explains a failure without a trip to Console.

Built with plain AppKit rather than a web view. The window is a dozen controls
that must reflect state pushed from a timer; a WKWebView would add a JSON
bridge and a second copy of the state to keep in step, in exchange for styling
that macOS already does for free in both light and dark.

Layout is by frame, not autolayout: `_top` measures from the title bar down,
which is the order the controls read in. The window resizes in height only —
that is the one axis the log pane wants, and fixing the width removes every
horizontal springs-and-struts question along with it.
"""

from __future__ import annotations

import AppKit
import objc
from Foundation import NSMakeRect, NSObject

from .. import __app_name__
from .settings import LAUNCHD
from .supervisor import FAILED, RUNNING, STARTING, STOPPED, STOPPING

WIDTH, HEIGHT = 470.0, 758.0
MIN_HEIGHT = 670.0
MARGIN = 22.0
INNER = WIDTH - 2 * MARGIN
#: Everything above the log is fixed; the log gets what is left.
LOG_TOP = 548.0
LOG_BOTTOM = 58.0
LOG_LINES = 200

DOT = {
    RUNNING: (AppKit.NSColor.systemGreenColor, "Running"),
    STARTING: (AppKit.NSColor.systemOrangeColor, "Starting…"),
    STOPPING: (AppKit.NSColor.systemOrangeColor, "Stopping…"),
    STOPPED: (AppKit.NSColor.systemGrayColor, "Stopped"),
    FAILED: (AppKit.NSColor.systemRedColor, "Failed to start"),
}


def _top(y: float, height: float) -> float:
    """A frame origin for something `y` points below the title bar."""
    return HEIGHT - y - height


class ControlPanelDelegate(NSObject):
    """Action target for the window's controls.

    Separate from the panel because AppKit needs an NSObject to send selectors
    to, and because it leaves the panel itself as plain Python.
    """

    def initWithPanel_(self, panel):
        self = objc.super(ControlPanelDelegate, self).init()
        if self is None:
            return None
        self._panel = panel
        return self

    def power_(self, _sender):
        self._panel.app.on_power(None)

    def restart_(self, _sender):
        self._panel.app.on_restart(None)

    def openDashboard_(self, _sender):
        self._panel.app.on_open(None)

    def applyPort_(self, _sender):
        self._panel.app.set_port(self._panel.port_field.stringValue())

    def toggleSchedule_(self, _sender):
        self._panel.app.on_toggle_schedule(None)

    def applySchedule_(self, _sender):
        self._panel.app.set_schedule(self._panel.schedule_field.stringValue())

    def checkNow_(self, _sender):
        self._panel.app.on_check_now(None)

    def openLog_(self, _sender):
        self._panel.app.on_log(None)

    def revealData_(self, _sender):
        self._panel.app.on_reveal(None)

    def toggleBackground_(self, _sender):
        self._panel.app.on_toggle_background(None)

    def toggleAutostart_(self, _sender):
        self._panel.app.on_toggle_autostart(None)

    def toggleOpenBrowser_(self, _sender):
        self._panel.app.on_toggle_open_browser(None)

    def toggleLogin_(self, _sender):
        self._panel.app.on_toggle_login(None)

    def toggleShowAtLaunch_(self, _sender):
        self._panel.app.on_toggle_show_panel(None)

    def windowShouldClose_(self, _window):
        """Hide rather than close.

        Closing would release every control the poll timer writes to, and
        rebuilding on the next open would lose the log scroll position for no
        gain. The app is still in the menu bar and the Dock either way.
        """
        self._panel.hide()
        return False


class ControlPanel:
    """The window, its controls, and the one method that redraws them all."""

    def __init__(self, app):
        self.app = app
        self.delegate = ControlPanelDelegate.alloc().initWithPanel_(self)
        self._log_shown = ""
        self._build()

    # -- construction -----------------------------------------------------

    def _build(self) -> None:
        style = (AppKit.NSWindowStyleMaskTitled
                 | AppKit.NSWindowStyleMaskClosable
                 | AppKit.NSWindowStyleMaskMiniaturizable
                 | AppKit.NSWindowStyleMaskResizable)
        self.window = AppKit.NSWindow.alloc().\
            initWithContentRect_styleMask_backing_defer_(
                NSMakeRect(0, 0, WIDTH, HEIGHT), style,
                AppKit.NSBackingStoreBuffered, False)
        self.window.setTitle_(__app_name__)
        self.window.setDelegate_(self.delegate)
        self.window.setMinSize_((WIDTH, MIN_HEIGHT))
        self.window.setMaxSize_((WIDTH, 4000.0))
        self.window.setReleasedWhenClosed_(False)
        self.window.center()

        self.dot = self._label("●", _top(26, 24), size=17, width=18)
        self.state_label = self._label("", _top(26, 24), size=17,
                                       x=MARGIN + 20, bold=True)
        self.url_button = self._link(_top(54, 20))

        self.power_button = self._button("Start Server", "power:",
                                         MARGIN, _top(88, 32), 210)
        self.restart_button = self._button("Restart", "restart:",
                                           MARGIN + 220, _top(88, 32),
                                           INNER - 220)
        self.open_button = self._button("Open Dashboard", "openDashboard:",
                                        MARGIN, _top(128, 32), INNER)
        self.open_button.setKeyEquivalent_("\r")

        self._separator(_top(180, 1))

        self._label("Port", _top(198, 18), width=40)
        self.port_field = AppKit.NSTextField.alloc().initWithFrame_(
            NSMakeRect(MARGIN + 46, _top(196, 22), 80, 22))
        self.port_field.setAlignment_(AppKit.NSTextAlignmentRight)
        self.port_field.setTarget_(self.delegate)
        self.port_field.setAction_("applyPort:")
        self._add(self.port_field)
        self._button("Apply", "applyPort:", MARGIN + 136, _top(197, 24), 76)

        self.background_box = self._checkbox(
            "Run in background (survives quitting this app)",
            "toggleBackground:", _top(238, 20))
        self.autostart_box = self._checkbox(
            "Start the server when this app opens",
            "toggleAutostart:", _top(264, 20))
        self.open_browser_box = self._checkbox(
            "Open the dashboard once the server is up",
            "toggleOpenBrowser:", _top(290, 20))
        self.login_box = self._checkbox(
            f"Open {__app_name__} at login", "toggleLogin:", _top(316, 20))
        self.show_panel_box = self._checkbox(
            "Show this window at launch", "toggleShowAtLaunch:", _top(342, 20))

        self._separator(_top(378, 1))
        self._label("Checks", _top(392, 18), bold=True, width=120)

        self.schedule_box = self._checkbox(
            "Run checks on a schedule", "toggleSchedule:", _top(416, 20))

        self._label("At", _top(444, 18), width=24)
        self.schedule_field = AppKit.NSTextField.alloc().initWithFrame_(
            NSMakeRect(MARGIN + 28, _top(442, 22), 156, 22))
        self.schedule_field.setTarget_(self.delegate)
        self.schedule_field.setAction_("applySchedule:")
        self._add(self.schedule_field)
        self._button("Apply", "applySchedule:", MARGIN + 192, _top(443, 24), 76)

        self.check_button = self._button("Check Now", "checkNow:",
                                         MARGIN, _top(476, 24), 120)
        self.check_label = self._label("", _top(479, 16), x=MARGIN + 132,
                                       width=INNER - 132)

        self._separator(_top(516, 1))
        self._label("Server log", _top(532, 18), bold=True, width=120)
        self._button("Open in Console", "openLog:",
                     WIDTH - MARGIN - 140, _top(529, 24), 140)
        self._build_log()

        reveal = self._button("Reveal Data Folder", "revealData:",
                              MARGIN, 14, 170)
        reveal.setAutoresizingMask_(AppKit.NSViewMaxYMargin)

        # Restored last, and that ordering is the whole point. Every control
        # is placed at an absolute offset from the top of a HEIGHT-tall
        # window; setting this earlier resizes the window to a smaller saved
        # frame *before* the controls exist, so they are added above the
        # content view's top edge and simply never draw. Applied here, the
        # autoresizing masks do the work and the log absorbs the difference.
        self.window.setFrameAutosaveName_("AnalyzerControlPanel")

    def _build_log(self) -> None:
        height = (HEIGHT - LOG_TOP) - LOG_BOTTOM
        scroll = AppKit.NSScrollView.alloc().initWithFrame_(
            NSMakeRect(MARGIN, LOG_BOTTOM, INNER, height))
        scroll.setHasVerticalScroller_(True)
        scroll.setBorderType_(AppKit.NSBezelBorder)
        # The only view that absorbs a resize; everything else is pinned to an
        # edge, so the log is what grows when the window is dragged taller.
        scroll.setAutoresizingMask_(AppKit.NSViewHeightSizable)

        text = AppKit.NSTextView.alloc().initWithFrame_(
            NSMakeRect(0, 0, INNER, height))
        text.setEditable_(False)
        text.setDrawsBackground_(False)
        text.setFont_(AppKit.NSFont.monospacedSystemFontOfSize_weight_(
            10.5, AppKit.NSFontWeightRegular))
        text.setTextColor_(AppKit.NSColor.secondaryLabelColor())
        text.setAutoresizingMask_(AppKit.NSViewWidthSizable)
        scroll.setDocumentView_(text)
        self.log_view, self.log_scroll = text, scroll
        self._add(scroll)

    # -- control factories ------------------------------------------------

    def _add(self, view):
        """Pin to the top edge, then attach.

        AppKit's default mask holds a view at a fixed offset from the *bottom*,
        so without this every control slides down the window as it is resized.
        """
        if not view.autoresizingMask():
            view.setAutoresizingMask_(AppKit.NSViewMinYMargin)
        self.window.contentView().addSubview_(view)
        return view

    def _label(self, text: str, y: float, size: float = 12.0, x: float = MARGIN,
               bold: bool = False, width: float = INNER):
        field = AppKit.NSTextField.labelWithString_(text)
        field.setFrame_(NSMakeRect(x, y, width, size + 8))
        field.setFont_(AppKit.NSFont.boldSystemFontOfSize_(size) if bold
                       else AppKit.NSFont.systemFontOfSize_(size))
        return self._add(field)

    def _link(self, y: float):
        button = AppKit.NSButton.buttonWithTitle_target_action_(
            "", self.delegate, "openDashboard:")
        button.setBordered_(False)
        button.setFrame_(NSMakeRect(MARGIN - 4, y, INNER, 20))
        button.setAlignment_(AppKit.NSTextAlignmentLeft)
        return self._add(button)

    def _button(self, title: str, action: str, x: float, y: float, w: float):
        button = AppKit.NSButton.buttonWithTitle_target_action_(
            title, self.delegate, action)
        button.setFrame_(NSMakeRect(x, y, w, 32 if w > 180 else 24))
        return self._add(button)

    def _checkbox(self, title: str, action: str, y: float):
        box = AppKit.NSButton.checkboxWithTitle_target_action_(
            title, self.delegate, action)
        box.setFrame_(NSMakeRect(MARGIN, y, INNER, 20))
        return self._add(box)

    def _separator(self, y: float) -> None:
        line = AppKit.NSBox.alloc().initWithFrame_(
            NSMakeRect(MARGIN, y, INNER, 1))
        line.setBoxType_(AppKit.NSBoxSeparator)
        self._add(line)

    # -- visibility -------------------------------------------------------

    def show(self) -> None:
        self.sync()
        self.window.makeKeyAndOrderFront_(None)
        AppKit.NSApp.activateIgnoringOtherApps_(True)

    def hide(self) -> None:
        self.window.orderOut_(None)

    def toggle(self) -> None:
        self.hide() if self.visible else self.show()

    @property
    def visible(self) -> bool:
        return bool(self.window.isVisible())

    # -- state ------------------------------------------------------------

    def sync(self) -> None:
        """Redraw from the supervisor. Runs on every poll; must stay cheap."""
        supervisor, settings = self.app.supervisor, self.app.settings
        state = supervisor.state
        adopted = state == RUNNING and not supervisor.managed
        color, text = DOT[state]

        self.dot.setTextColor_(color())
        self.state_label.setStringValue_(
            "Running (started elsewhere)" if adopted else text)
        self._set_link(settings.url)

        running = state in (RUNNING, STOPPING)
        self.power_button.setTitle_("Stop Server" if running else "Start Server")
        self.power_button.setEnabled_(not supervisor.busy and not adopted)
        self.restart_button.setEnabled_(state == RUNNING and not adopted)
        self.open_button.setEnabled_(not supervisor.busy)

        if not self._editing(self.port_field):
            self.port_field.setStringValue_(str(settings.port))
        self.background_box.setState_(settings.mode == LAUNCHD)
        self.autostart_box.setState_(settings.autostart)
        self.open_browser_box.setState_(settings.open_browser)
        self.login_box.setState_(settings.open_at_login)
        self.show_panel_box.setState_(settings.show_panel)

        self.schedule_box.setState_(settings.scheduled_checks)
        if not self._editing(self.schedule_field):
            self.schedule_field.setStringValue_(", ".join(settings.schedule))
        self.check_button.setEnabled_(not self.app.checking)
        self.check_label.setStringValue_(self.app.checks_summary())

        if self.visible:
            self._sync_log()

    def _set_link(self, url: str) -> None:
        if self.url_button.title() == url:
            return
        attributed = AppKit.NSAttributedString.alloc().initWithString_attributes_(
            url, {
                AppKit.NSForegroundColorAttributeName: AppKit.NSColor.linkColor(),
                AppKit.NSUnderlineStyleAttributeName: 1,
                AppKit.NSFontAttributeName: AppKit.NSFont.systemFontOfSize_(12),
            })
        self.url_button.setAttributedTitle_(attributed)
        self.url_button.setTitle_(url)

    def _editing(self, field) -> bool:
        """Never overwrite a field the user is halfway through typing into."""
        editor = self.window.fieldEditor_forObject_(False, field)
        return editor is not None and self.window.firstResponder() == editor

    def _sync_log(self) -> None:
        text = self.app.supervisor.tail(LOG_LINES) or "(nothing logged yet)"
        if text == self._log_shown:
            return
        follow = self._at_bottom()
        self._log_shown = text
        self.log_view.setString_(text)
        self.log_view.setTextColor_(AppKit.NSColor.secondaryLabelColor())
        if follow:
            self.log_view.scrollRangeToVisible_((len(text), 0))

    def _at_bottom(self) -> bool:
        """Follow the tail only while the user has not scrolled back to read."""
        doc = self.log_scroll.documentView()
        if doc is None:
            return True
        visible = self.log_scroll.contentView().bounds()
        return (visible.origin.y + visible.size.height
                >= doc.frame().size.height - 24)


def main_menu() -> AppKit.NSMenu:
    """A minimal menu bar for the app.

    An app with a Dock icon and no main menu has no ⌘Q and no Edit menu, which
    means no paste into the port field. AppKit builds neither on its own.
    """
    root = AppKit.NSMenu.alloc().init()

    app_item = AppKit.NSMenuItem.alloc().init()
    root.addItem_(app_item)
    app_menu = AppKit.NSMenu.alloc().init()
    app_menu.addItemWithTitle_action_keyEquivalent_(
        f"Hide {__app_name__}", "hide:", "h")
    app_menu.addItem_(AppKit.NSMenuItem.separatorItem())
    app_menu.addItemWithTitle_action_keyEquivalent_(
        f"Quit {__app_name__}", "terminate:", "q")
    app_item.setSubmenu_(app_menu)

    edit_item = AppKit.NSMenuItem.alloc().init()
    root.addItem_(edit_item)
    edit_menu = AppKit.NSMenu.alloc().initWithTitle_("Edit")
    for title, action, key in (("Cut", "cut:", "x"), ("Copy", "copy:", "c"),
                               ("Paste", "paste:", "v"),
                               ("Select All", "selectAll:", "a")):
        edit_menu.addItemWithTitle_action_keyEquivalent_(title, action, key)
    edit_item.setSubmenu_(edit_menu)
    return root
