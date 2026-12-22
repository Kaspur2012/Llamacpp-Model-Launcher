# C:\Users\Anhtien\PycharmProjects\Online_research\run_app.py

import sys
from PyQt6.QtWidgets import QApplication

# Use absolute imports from the top-level package
from Llamacpp_Model_launcher.ui import MainWindow, get_dark_palette
from Llamacpp_Model_launcher.core import error_log
from Llamacpp_Model_launcher.system_analyzer import initialize_pynvml, shutdown_pynvml


def main():
    """The main entry point for the application."""
    app = QApplication(sys.argv)
    error_log.install()
    app.setStyle('Fusion')
    app.setPalette(get_dark_palette())

    initialize_pynvml()
    app.aboutToQuit.connect(shutdown_pynvml)

    try:
        window = MainWindow()
    except Exception as exc:
        error_log.report_startup_failure(exc)
        sys.exit(1)
    window.show()

    sys.exit(app.exec())


if __name__ == '__main__':
    main()
