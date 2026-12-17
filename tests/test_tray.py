"""Unit tests for system tray autostart toggle behavior."""

from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

from pro300_tracker import tray


class TestTrayAutostart(unittest.TestCase):
    def test_toggle_autostart_enables_and_updates_menu(self) -> None:
        icon = MagicMock()
        on_error = MagicMock()
        with (
            patch.object(tray, "is_autostart_enabled", return_value=False),
            patch.object(tray, "set_autostart", return_value=True) as mock_set,
        ):
            result = tray.toggle_autostart(
                icon=icon, script_dir=Path("."), on_error=on_error
            )

        self.assertTrue(result)
        mock_set.assert_called_once_with(True, script_dir=Path("."))
        icon.update_menu.assert_called_once_with()
        on_error.assert_not_called()

    def test_toggle_autostart_notifies_on_failure_and_still_updates_menu(self) -> None:
        icon = MagicMock()
        on_error = MagicMock()
        with (
            patch.object(tray, "is_autostart_enabled", return_value=True),
            patch.object(tray, "set_autostart", return_value=False) as mock_set,
        ):
            result = tray.toggle_autostart(
                icon=icon, script_dir=Path("."), on_error=on_error
            )

        self.assertFalse(result)
        mock_set.assert_called_once_with(False, script_dir=Path("."))
        icon.update_menu.assert_called_once_with()
        on_error.assert_called_once()


if __name__ == "__main__":
    unittest.main()
