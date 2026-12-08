import logging
import unittest

from aisle_count.core.logger import ColoredFormatter, TimestampFormatter


class LogFormatTests(unittest.TestCase):
    def test_console_color_does_not_contaminate_file_record(self):
        record = logging.LogRecord('example', logging.ERROR, __file__, 1, 'task failed', (), None)
        console = ColoredFormatter('%(levelname)s %(message)s').format(record)
        disk = TimestampFormatter('%(asctime)s %(levelname)s %(message)s').format(record)
        self.assertIn('\033[', console)
        self.assertEqual(record.levelname, 'ERROR')
        self.assertNotIn('\033[', disk)
        self.assertIn('ERROR task failed', disk)
        self.assertRegex(disk, r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}[+-]\d\d:\d\d')
