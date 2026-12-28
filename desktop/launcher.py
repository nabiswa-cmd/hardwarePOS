
"""Desktop shell: opens the POS / Manager / Receiving screen in its own window.

    python -m desktop.launcher --mode pos
    python -m desktop.launcher --mode manager
    python -m desktop.launcher --mode receiving

All modes load the same server and database; the shortcut only chooses the first page.
The window can only show pages from the shop server, has no address bar or context
menu, and opens in a normal resizable desktop window.
"""

import argparse
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse


MODES = {
    "pos": "/app/pos/",
    "manager": "/app/manager/",
    "receiving": "/app/receiving/",
}

TITLES = {
    "pos": "OPEN POS / CASHIER",
    "manager": "MANAGER LOGIN",
    "receiving": "STOCK RECEIVING",
}

# Only installers hosted on this HTTPS host are accepted.
UPDATE_HOST = "k8systems.duckdns.org"

# Shared update signal watched by all desktop windows.
UPDATE_REQUEST_FILE = (
    Path(tempfile.gettempdir()) / "WinesPOS-update-request.json"
)

ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


def configure_webengine():
    if sys.platform != "win32":
        return

    # Windows WebEngine GPU compositing can flicker on POS terminals.
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "").split()

    if "--disable-gpu" not in flags:
        flags.append("--disable-gpu")

    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(flags)


def connect_print_handlers(view, handler):
    view.printRequested.connect(lambda: handler())
    view.printRequestedByFrame.connect(lambda frame: handler(frame))


class ReceiptPrintRequestTracker:
    def __init__(self):
        self._next_id = 0
        self._active_id = None

    def begin(self):
        if self._active_id is not None:
            return None

        self._next_id += 1
        self._active_id = self._next_id
        return self._active_id

    def is_active(self, request_id):
        return self._active_id == request_id

    def finish(self, request_id):
        if not self.is_active(request_id):
            return False

        self._active_id = None
        return True


def rasterize_receipt_pdf(pdf_data, width_px, height_px, resolution=203):
    from PySide6.QtCore import QBuffer, QIODevice, QPoint, QSize
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtPdf import QPdfDocument

    buffer = QBuffer()
    buffer.setData(pdf_data)

    if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
        raise ValueError("Could not read the generated receipt document.")

    document = QPdfDocument()
    document.load(buffer)

    if not document.pageCount():
        raise ValueError("The receipt could not be rendered.")

    pages = []
    remaining_height = float(height_px)
    target_width = round(width_px * resolution / 96)

    for page_number in range(document.pageCount()):
        page_size = document.pagePointSize(page_number)
        css_page_height = page_size.height() * 96 / 72
        crop_height = min(remaining_height, css_page_height)

        if crop_height <= 0:
            break

        rendered_size = QSize(
            round(page_size.width() * resolution / 72),
            round(page_size.height() * resolution / 72),
        )

        rendered = document.render(page_number, rendered_size)
        target_height = round(crop_height * resolution / 96)

        if (
            rendered.isNull()
            or target_width > rendered.width()
            or target_height > rendered.height()
        ):
            raise ValueError("The generated receipt exceeds its printable page.")

        page = QImage(
            target_width,
            target_height,
            QImage.Format.Format_RGB32,
        )
        page.fill(QColor("white"))

        painter = QPainter(page)
        painter.drawImage(
            QPoint(0, 0),
            rendered.copy(0, 0, target_width, target_height),
        )
        painter.end()

        pages.append(page)
        remaining_height -= crop_height

    if not pages or remaining_height > 1:
        raise ValueError("The generated receipt is incomplete.")

    return pages


def paint_receipt_pages(pages, printer):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QPainter
    from PySide6.QtPrintSupport import QPrinter

    if not pages or any(page.isNull() for page in pages):
        raise ValueError("The receipt has no printable content.")

    painter = QPainter()

    if not painter.begin(printer):
        raise RuntimeError("Windows could not start the receipt print job.")

    try:
        page_rect = printer.pageRect(QPrinter.Unit.DevicePixel)

        if pages[0].width() > page_rect.width():
            raise RuntimeError(
                "The receipt is wider than the printer's available paper."
            )

        first_page = True

        for page in pages:
            offset = 0

            while offset < page.height():
                if not first_page and not printer.newPage():
                    raise RuntimeError(
                        "Windows could not advance to the next receipt page."
                    )

                first_page = False
                height = min(
                    page.height() - offset,
                    round(page_rect.height()),
                )

                painter.drawImage(
                    QPointF(page_rect.left(), page_rect.top()),
                    page.copy(0, offset, page.width(), height),
                )

                offset += height

    finally:
        if not painter.end():
            raise RuntimeError(
                "Windows could not finish the receipt print job."
            )


def send_receipt_pages_to_printer(pages, printer_name, resolution=203):
    from PySide6.QtCore import QMarginsF, QPointF, QSizeF
    from PySide6.QtGui import QColor, QImage, QPageLayout, QPageSize
    from PySide6.QtPrintSupport import QPrinter, QPrinterInfo

    printer_info = next(
        (
            item
            for item in QPrinterInfo.availablePrinters()
            if item.printerName() == printer_name
        ),
        None,
    )

    if printer_info is None:
        raise ValueError(
            f"The receipt printer '{printer_name}' is not installed "
            "on this computer."
        )

    if not pages or any(page.isNull() for page in pages):
        raise ValueError("The receipt has no printable content.")

    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setPrinterName(printer_name)
    printer.setDocName("WinesPOS local receipt")
    printer.setResolution(resolution)

    if printer_info.supportsCustomPageSizes():
        width_mm = pages[0].width() * 25.4 / resolution

        height_pixels = (
            sum(page.height() for page in pages)
            + round(2 * resolution / 25.4)
        )

        height_mm = height_pixels * 25.4 / resolution

        page_size = QPageSize(
            QSizeF(width_mm, height_mm),
            QPageSize.Unit.Millimeter,
            "WinesPOS receipt",
            QPageSize.SizeMatchPolicy.ExactMatch,
        )

        if page_size.isValid() and printer.setPageSize(page_size):
            printer.setPageMargins(
                QMarginsF(0, 0, 0, 0),
                QPageLayout.Unit.Millimeter,
            )

            combined = QImage(
                pages[0].width(),
                height_pixels,
                QImage.Format.Format_RGB32,
            )
            combined.fill(QColor("white"))

            painter = QPainter(combined)
            y = 0

            for page in pages:
                painter.drawImage(QPointF(0, y), page)
                y += page.height()

            painter.end()
            pages = [combined]

    paint_receipt_pages(pages, printer)


def icon_files():
    """Find the application logo in development or the PyInstaller bundle."""

    root = Path(
        getattr(
            sys,
            "_MEIPASS",
            Path(__file__).resolve().parent.parent,
        )
    )

    for folder in (
        root / "core" / "static" / "core" / "icons",
        root / "staticfiles" / "core" / "icons",
    ):
        found = [
            folder / f"icon-{size}.png"
            for size in ICON_SIZES
            if (folder / f"icon-{size}.png").is_file()
        ]

        if found:
            return found

    return []


def wait_for_server(server, seconds=30):
    deadline = time.time() + seconds

    while time.time() < deadline:
        try:
            with urllib.request.urlopen(
                server.rstrip("/") + "/health/",
                timeout=3,
            ) as response:
                if response.status == 200:
                    return True

        except (urllib.error.URLError, OSError):
            time.sleep(1)

    return False


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Mare Mare General Shop POS desktop shell"
    )

    parser.add_argument(
        "--mode",
        choices=sorted(MODES),
        default="manager",
    )

    parser.add_argument(
        "--server",
        default=os.environ.get(
            "WINESPOS_SERVER_URL",
            "http://127.0.0.1:8000",
        ),
    )

    parser.add_argument(
        "--allow-quit",
        action="store_true",
        help="Development only: add Ctrl+Shift+Q as a close shortcut.",
    )

    args = parser.parse_args(argv)

    # Set by the manager window after it has downloaded and verified
    # the installer. Installation starts after the Qt event loop exits.
    pending_update_installer = None

    if args.mode == "pos":
        configure_webengine()

    from PySide6.QtCore import (
        QByteArray,
        QLockFile,
        QUrl,
        QUrlQuery,
        Qt,
        QTimer,
    )

    from PySide6.QtGui import (
        QIcon,
        QKeySequence,
        QShortcut,
    )

    from PySide6.QtWebEngineCore import (
        QWebEnginePage,
        QWebEngineUrlRequestInterceptor,
    )

    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import (
        QApplication,
        QMainWindow,
        QMessageBox,
    )

    allowed = urlparse(args.server)

    class DesktopRequestInterceptor(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info):
            url = info.requestUrl()

            default_port = 443 if allowed.scheme == "https" else 80
            allowed_port = allowed.port or default_port

            if (
                url.scheme() == allowed.scheme
                and url.host() == allowed.hostname
                and url.port(default_port) == allowed_port
            ):
                info.setHttpHeader(
                    QByteArray(b"X-WinesPOS-Client"),
                    QByteArray(b"desktop"),
                )

    class LockedPage(QWebEnginePage):
        """Restricts navigation and handles the local update request."""

        def __init__(self, parent=None, update_callback=None):
            super().__init__(parent)
            self.update_callback = update_callback
            self._display_view = None

        def createWindow(self, window_type):
            """Open the customer display on the second screen. Only the sales screen may open it."""
            if args.mode != "pos" or self.url().path() != "/pos/sell/":
                return None

            view = QWebEngineView()
            view.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
            view.setPage(LockedPage(view))
            view.setWindowTitle("Customer display")
            view.resize(900, 650)
            screens = QApplication.screens()

            if len(screens) > 1:
                view.setGeometry(screens[1].availableGeometry())
                view.showFullScreen()
            else:
                view.show()

            if self._display_view is not None:
                self._display_view.close()

            self._display_view = view
            return view.page()

        def acceptNavigationRequest(
            self,
            url,
            nav_type,
            is_main_frame,
        ):
            if url.scheme().lower() == "winespos-update":
                if not is_main_frame or args.mode != "manager":
                    return False

                if url.host().lower() != "install":
                    return False

                query = QUrlQuery(url)

                installer_url = query.queryItemValue("url")
                checksum = query.queryItemValue("sha256")

                if self.update_callback:
                    self.update_callback(
                        installer_url,
                        checksum,
                    )

                return False

            default_port = 443 if allowed.scheme == "https" else 80
            allowed_port = allowed.port or default_port

            return (
                url.scheme() == allowed.scheme
                and url.host().lower()
                == (allowed.hostname or "").lower()
                and url.port(default_port) == allowed_port
            )

    class Window(QMainWindow):
        def __init__(self):
            super().__init__()

            self._update_started = False

            self.setWindowTitle(TITLES[args.mode])

            if not app_icon.isNull():
                self.setWindowIcon(app_icon)

            self.view = QWebEngineView()

            self.view.setPage(
                LockedPage(
                    self.view,
                    update_callback=self._handle_update_request,
                )
            )

            if args.mode == "pos":
                profile = self.view.page().profile()
                self._request_interceptor = DesktopRequestInterceptor(
                    profile
                )
                profile.setUrlRequestInterceptor(
                    self._request_interceptor
                )

            self.view.setContextMenuPolicy(
                Qt.ContextMenuPolicy.NoContextMenu
            )

            self.setCentralWidget(self.view)

            self.view.loadFinished.connect(
                self._sleep_if_requested
            )

            if args.mode == "pos":
                self._lock_shortcut = QShortcut(
                    QKeySequence("Ctrl+Alt+L"),
                    self,
                )
                self._lock_shortcut.activated.connect(
                    self._request_lock
                )

            self._printer = None
            self._receipt_print_requests = ReceiptPrintRequestTracker()

            self._local_printer_name = os.environ.get(
                "WINESPOS_RECEIPT_PRINTER",
                "",
            ).strip()

            connect_print_handlers(
                self.view,
                self.print_requested,
            )

            self.view.printFinished.connect(
                self._print_finished
            )

            if args.mode == "pos":
                self._printer_status_timer = QTimer(self)
                self._printer_status_timer.setInterval(5000)

                self._printer_status_timer.timeout.connect(
                    self._check_printer_status
                )

                self._printer_status_timer.start()

                self.view.loadFinished.connect(
                    self._check_printer_status
                )

            # All modes watch for a manager-authorised update request.
            self._update_shutdown_timer = QTimer(self)
            self._update_shutdown_timer.setInterval(1000)
            self._update_shutdown_timer.timeout.connect(
                self._check_update_shutdown
            )
            self._update_shutdown_timer.start()

            self.view.load(
                QUrl(
                    args.server.rstrip("/")
                    + MODES[args.mode]
                )
            )

        def _check_update_shutdown(self):
            """Close this desktop mode after a manager requests an update."""

            if self._update_started:
                return

            try:
                if not UPDATE_REQUEST_FILE.is_file():
                    return

                with UPDATE_REQUEST_FILE.open(
                    "r", encoding="utf-8"
                ) as file:
                    request = json.load(file)

                requested_at = float(
                    request.get("requested_at", 0)
                )

                if (
                    requested_at <= 0
                    or time.time() - requested_at > 600
                ):
                    return

                self._update_started = True
                self._update_shutdown_timer.stop()

                self.close()

            except (
                OSError,
                ValueError,
                TypeError,
                json.JSONDecodeError,
            ):
                return

        def _handle_update_request(self, installer_url, checksum):
            """Download and verify an update, then request coordinated shutdown."""

            nonlocal pending_update_installer

            if args.mode != "manager" or self._update_started:
                return

            try:
                installer = urlparse(installer_url or "")

                if (
                    installer.scheme.lower() != "https"
                    or (installer.hostname or "").lower() != UPDATE_HOST
                ):
                    raise ValueError(
                        "The update installer must come from the "
                        "authorised HTTPS update server."
                    )

                from desktop.updater import prepare_update

                installer_path = prepare_update(
                    installer_url,
                    checksum,
                )

                pending_update_installer = str(installer_path)

                UPDATE_REQUEST_FILE.parent.mkdir(
                    parents=True,
                    exist_ok=True,
                )

                temporary_request = UPDATE_REQUEST_FILE.with_suffix(
                    ".tmp"
                )

                with temporary_request.open(
                    "w", encoding="utf-8"
                ) as file:
                    json.dump(
                        {"requested_at": time.time()},
                        file,
                    )

                os.replace(
                    temporary_request,
                    UPDATE_REQUEST_FILE,
                )

                self._update_started = True
                self._update_shutdown_timer.stop()

                QMessageBox.information(
                    self,
                    "POS Update",
                    "The update has been downloaded and verified.\n\n"
                    "POS, Manager and Receiving will now close safely. "
                    "The installer will start when all windows have closed.",
                )

                self.close()

            except Exception as exc:
                pending_update_installer = None

                QMessageBox.critical(
                    self,
                    "POS Update Failed",
                    str(exc),
                )

        def _request_lock(self):
            self.view.page().runJavaScript(
                "window.dispatchEvent("
                "new Event('winespos-lock-request'));"
            )

        def _sleep_if_requested(self, loaded):
            url = self.view.url()

            if (
                not loaded
                or args.mode != "pos"
                or url.path() != "/app/pos/"
            ):
                return

            if QUrlQuery(url).queryItemValue("sleep") != "1":
                return

            till = QUrlQuery(url).queryItemValue("till")

            target = (
                "/app/pos/"
                + (f"?till={till}" if till.isdigit() else "")
            )

            self.view.page().runJavaScript(
                f"history.replaceState(null, '', '{target}');"
            )

            QTimer.singleShot(
                500,
                self._sleep_computer,
            )

        def _sleep_computer(self):
            if sys.platform != "win32":
                QMessageBox.warning(
                    self,
                    TITLES[args.mode],
                    "Desktop sleep is supported only on Windows.",
                )
                return

            import ctypes

            power = ctypes.WinDLL(
                "PowrProf.dll",
                use_last_error=True,
            )

            suspend = power.SetSuspendState
            suspend.argtypes = [
                ctypes.c_bool,
                ctypes.c_bool,
                ctypes.c_bool,
            ]
            suspend.restype = ctypes.c_bool

            if not suspend(False, False, False):
                error = ctypes.get_last_error()

                message = (
                    ctypes.FormatError(error).strip()
                    if error
                    else "Windows rejected the sleep request."
                )

                QMessageBox.warning(
                    self,
                    TITLES[args.mode],
                    f"Could not put the computer to sleep: {message}",
                )

        def print_receipt(self, name):
            """Send the page to the configured receipt printer with no dialog."""

            from PySide6.QtPrintSupport import (
                QPrinter,
                QPrinterInfo,
            )

            if name not in QPrinterInfo.availablePrinterNames():
                QMessageBox.warning(
                    self,
                    TITLES[args.mode],
                    f"The receipt printer '{name}' was not found.\n"
                    "Check it is on and plugged in, or ask the manager "
                    "to check Receipt settings.",
                )
                return

            self._printer = QPrinter(
                QPrinter.PrinterMode.HighResolution
            )
            self._printer.setPrinterName(name)

            self.view.print(self._printer)

        def _print_finished(self, succeeded):
            if not succeeded:
                QMessageBox.warning(
                    self,
                    TITLES[args.mode],
                    "Windows could not complete the print job. "
                    "Check that the printer is ready and its queue is clear.",
                )

        def _receipt_frame_print_requested(self, frame):
            request_id = self._receipt_print_requests.begin()

            if request_id is None:
                return

            QTimer.singleShot(
                45000,
                lambda: self._receipt_print_timeout(request_id),
            )

            script = (
                "JSON.stringify({width:getComputedStyle(document.body).width,"
                "height:Math.max(document.body.scrollHeight,"
                "document.documentElement.scrollHeight)})"
            )

            try:
                frame.runJavaScript(
                    script,
                    lambda raw: self._receipt_frame_captured(
                        request_id,
                        frame,
                        raw,
                    ),
                )

            except RuntimeError as exc:
                self._finish_receipt_print(
                    request_id,
                    False,
                    f"Could not read the receipt from the POS screen: {exc}",
                )

        def _receipt_frame_captured(
            self,
            request_id,
            frame,
            raw,
        ):
            if not self._is_receipt_print_active(request_id):
                return

            try:
                details = json.loads(raw)

                width_px = float(
                    details["width"].removesuffix("px")
                )

                height_px = float(details["height"])

            except (
                TypeError,
                ValueError,
                KeyError,
                AttributeError,
            ):
                self._finish_receipt_print(
                    request_id,
                    False,
                    "Could not read the receipt from the POS screen.",
                )
                return

            if width_px <= 0 or height_px <= 0:
                self._finish_receipt_print(
                    request_id,
                    False,
                    "The receipt content or paper size is invalid.",
                )
                return

            try:
                frame.printToPdf(
                    lambda pdf_data: self._receipt_pdf_captured(
                        request_id,
                        pdf_data,
                        width_px,
                        height_px,
                    )
                )

            except RuntimeError as exc:
                self._finish_receipt_print(
                    request_id,
                    False,
                    f"Could not prepare the receipt for printing: {exc}",
                )

        def _receipt_pdf_captured(
            self,
            request_id,
            pdf_data,
            width_px,
            height_px,
        ):
            if not self._is_receipt_print_active(request_id):
                return

            if not pdf_data:
                self._finish_receipt_print(
                    request_id,
                    False,
                    "The POS screen could not prepare the receipt for printing.",
                )
                return

            try:
                self.view.page().runJavaScript(
                    "fetch('/api/receipt/printer/', "
                    "{credentials:'same-origin', cache:'no-store'})"
                    ".then(function(r){return r.ok?r.json():Promise.reject();})"
                    ".then(function(d){return d.printer_name;})"
                    ".catch(function(){return null;})",
                    lambda printer_name: self._prepare_receipt_print(
                        request_id,
                        pdf_data,
                        width_px,
                        height_px,
                        printer_name,
                    ),
                )

            except RuntimeError as exc:
                self._finish_receipt_print(
                    request_id,
                    False,
                    f"Could not read the printer setting: {exc}",
                )

        def _prepare_receipt_print(
            self,
            request_id,
            pdf_data,
            width_px,
            height_px,
            printer_name,
        ):
            if not self._is_receipt_print_active(request_id):
                return

            printer_name = (
                printer_name or self._local_printer_name
            )

            if not printer_name:
                self._finish_receipt_print(
                    request_id,
                    False,
                    "No receipt printer is assigned to this till. "
                    "Check Manager > Printers & scanners.",
                )
                return

            try:
                pages = rasterize_receipt_pdf(
                    pdf_data,
                    width_px,
                    height_px,
                )

                send_receipt_pages_to_printer(
                    pages,
                    printer_name,
                )

            except (
                OSError,
                RuntimeError,
                TypeError,
                ValueError,
            ) as exc:
                self._finish_receipt_print(
                    request_id,
                    False,
                    str(exc),
                )
                return

            self._finish_receipt_print(
                request_id,
                True,
                "Receipt handed to the Windows printer queue.",
            )

        def _is_receipt_print_active(self, request_id):
            return self._receipt_print_requests.is_active(
                request_id
            )

        def _receipt_print_timeout(self, request_id):
            if self._is_receipt_print_active(request_id):
                self._finish_receipt_print(
                    request_id,
                    False,
                    "Receipt preparation timed out before it reached "
                    "Windows. Please retry; if it repeats, close and "
                    "reopen POS.",
                )

        def _check_printer_status(self, loaded=True):
            if args.mode != "pos" or not loaded:
                return

            self.view.page().runJavaScript(
                "fetch('/api/receipt/printer/', "
                "{credentials:'same-origin', cache:'no-store'})"
                ".then(function(r){return r.ok?r.json():Promise.reject();})"
                ".then(function(d){return JSON.stringify(d);})"
                ".catch(function(){return null;})",
                self._printer_status_for_config,
            )

        def _printer_status_for_config(self, raw_config):
            try:
                config = json.loads(raw_config)
            except (TypeError, ValueError):
                config = {}

            if not isinstance(config, dict):
                config = {}

            if config.get("shared_agent"):
                state = (
                    "shared_online"
                    if config.get("agent_online")
                    else "shared_offline"
                )
                self._publish_printer_status(state)
                return

            printer_name = config.get("printer_name", "")

            if isinstance(printer_name, str) and printer_name.strip():
                self._local_printer_name = printer_name.strip()

            self._publish_printer_status()

        def _publish_printer_status(self, state=None):
            if state is None:
                from desktop.printers import local_printer_status

                state = local_printer_status(
                    self._local_printer_name
                )

            self.view.page().runJavaScript(
                "window.dispatchEvent(new CustomEvent("
                "'winespos-printer-status', "
                f"{{detail:{{state:{json.dumps(state)}}}}}));"
            )

        def _finish_receipt_print(
            self,
            request_id,
            succeeded,
            message,
        ):
            if not self._receipt_print_requests.finish(request_id):
                return

            self.view.page().runJavaScript(
                "window.dispatchEvent(new CustomEvent("
                "'winespos-print-result', "
                f"{{detail:{{success:"
                f"{'true' if succeeded else 'false'},"
                f"message:{json.dumps(message)}}}}}));"
            )

            if not succeeded:
                QMessageBox.warning(
                    self,
                    TITLES[args.mode],
                    message,
                )

        def _print_with_settings(self, printer_name):
            printer_name = (
                printer_name or self._local_printer_name
            )

            if printer_name is None:
                QMessageBox.warning(
                    self,
                    TITLES[args.mode],
                    "Could not read the receipt printer setting "
                    "from the shop server.",
                )

            elif printer_name:
                self._local_printer_name = printer_name.strip()
                self._publish_printer_status()
                self.print_receipt(printer_name)

            else:
                self._show_print_preview()

        def _show_print_preview(self):
            from PySide6.QtPrintSupport import (
                QPrintPreviewDialog,
                QPrinter,
            )

            printer = QPrinter(
                QPrinter.PrinterMode.HighResolution
            )

            preview = QPrintPreviewDialog(printer, self)
            preview.setWindowTitle("Print preview")
            preview.paintRequested.connect(self.view.print)
            preview.exec()

        def print_requested(self, frame=None):
            """Keep label sheets previewable; receipt pages use the configured printer."""

            if frame is not None and not frame.isMainFrame():
                if (
                    args.mode == "pos"
                    and self.view.url().path() == "/pos/sell/"
                ):
                    self._receipt_frame_print_requested(frame)

                return

            path = self.view.url().path()

            label_preview = path.startswith(
                "/manage/labels/print/"
            )

            receipt_page = path == "/pos/sell/"

            if receipt_page:
                self.view.page().runJavaScript(
                    "fetch('/api/receipt/printer/', "
                    "{credentials:'same-origin', cache:'no-store'})"
                    ".then(function(r){return r.ok?r.json():Promise.reject();})"
                    ".then(function(d){return d.shared_agent ? '' : d.printer_name;})"
                    ".catch(function(){return null;})",
                    self._print_with_settings,
                )
                return

            from PySide6.QtPrintSupport import (
                QPrintPreviewDialog,
                QPrinter,
            )

            printer = QPrinter(
                QPrinter.PrinterMode.HighResolution
            )

            preview = QPrintPreviewDialog(printer, self)

            preview.setWindowTitle(
                "Label print preview"
                if label_preview
                else "Print preview"
            )

            preview.paintRequested.connect(self.view.print)
            preview.exec()

        def closeEvent(self, event):
            event.accept()

    # Windows taskbar identity.
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                f"WinesPOS.Desktop.{args.mode}"
            )

        except Exception:
            pass

    app = QApplication(sys.argv[:1])

    app_icon = QIcon()

    for path in icon_files():
        app_icon.addFile(str(path))

    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    lock = QLockFile(
        os.path.join(
            tempfile.gettempdir(),
            f"winespos-{args.mode}.lock",
        )
    )

    lock.setStaleLockTime(0)

    if not lock.tryLock(100):
        QMessageBox.information(
            None,
            TITLES[args.mode],
            "This window is already open.",
        )
        return 0

    if not wait_for_server(args.server):
        QMessageBox.critical(
            None,
            TITLES[args.mode],
            f"Cannot reach the shop server at {args.server}.\n"
            "Check that the server PC is on.",
        )
        lock.unlock()
        return 1

    window = Window()

    screen = app.primaryScreen()

    if screen is not None:
        available = screen.availableGeometry()

        width = min(
            1280,
            max(640, int(available.width() * 0.9)),
        )

        height = min(
            800,
            max(480, int(available.height() * 0.9)),
        )

        window.resize(width, height)
        window.setMinimumSize(
            min(900, width),
            min(600, height),
        )

        window.move(
            available.center() - window.rect().center()
        )

    else:
        window.resize(1200, 760)
        window.setMinimumSize(900, 600)

    window.show()

    if args.mode == "pos" and args.allow_quit:
        QShortcut(
            QKeySequence("Ctrl+Shift+Q"),
            window,
            activated=window.close,
        )

    try:
        exit_code = app.exec()
    finally:
        # Release this mode's lock before the installer coordinator starts.
        lock.unlock()

    if args.mode == "manager" and pending_update_installer:
        try:
            from desktop.updater import launch_prepared_update

            launch_prepared_update(pending_update_installer)

        except Exception as exc:
            QMessageBox.critical(
                None,
                "POS Update Failed",
                f"The installer could not be started:\n{exc}",
            )

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
