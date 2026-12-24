"""
Unittest integration.

"""

from typing import Any
from unittest import TestCase as _UnittestTestCase

from diff import diff


class TestCase(_UnittestTestCase):
    """
    A `unittest.TestCase` which shows failure diff messages using this library.
    """

    def assertEqual(
        self,
        first: Any,
        second: Any,
        msg: Any = None,
    ) -> None:
        """
        Compare the two objects showing a diff if they're unexpectedly unequal.
        """
        try:
            super().assertEqual(first, second, msg=msg)
        except self.failureException:
            difference = diff(first, second)
            if difference is None:  # __eq__ and __diff__ disagree.
                raise
            self.fail(self._formatMessage(msg, difference.explain()))
