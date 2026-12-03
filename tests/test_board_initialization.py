"""Construction failure cleanup without physical I2C hardware."""
import gc
import sys
import unittest
from unittest.mock import Mock, patch

from digie35.digie35board import GulpExtensionBoard
from digie35.digie35core import ExtensionBoard


class BoardInitializationTests(unittest.TestCase):
    def test_eeprom_timeout_preserved_without_destructor_error(self):
        mainboard = Mock()
        timeout = TimeoutError(110, "Connection timed out")
        mainboard.i2c_write_read.side_effect = timeout
        unraisable = []
        with patch.object(sys, "unraisablehook", unraisable.append):
            try:
                GulpExtensionBoard(mainboard, None)
            except TimeoutError as error:
                self.assertIs(error, timeout)
                error.__traceback__ = None
            else:
                self.fail("EEPROM timeout must propagate")
            gc.collect()
        mainboard.i2c_write_read.assert_called_once()
        mainboard.assign_extension_board.assert_not_called()
        self.assertEqual(unraisable, [])

    def test_uninitialized_destructor_is_safe(self):
        board = ExtensionBoard.__new__(ExtensionBoard)
        board.__del__()
        board.__del__()
        self.assertIsNone(board._mainboard)

    def test_destructor_detaches_only_once(self):
        board = ExtensionBoard.__new__(ExtensionBoard)
        mainboard = Mock()
        board._mainboard = mainboard
        board.__del__()
        board.__del__()
        mainboard.assign_extension_board.assert_called_once_with(None)
        self.assertIsNone(board._mainboard)


if __name__ == "__main__":
    unittest.main()
