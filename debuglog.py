"""Verbosity-filtered output shared by the MoRaPi classes.

Messages go to the bound observer callbacks (used by the curses UI) or, when no
observer is bound, to the standard ``logging`` module under the ``morapi`` logger.
"""
import logging


class DebugOutput:
    """Callable that emits a message when its level is at or below the verbosity."""

    def __init__(self, verbosity=0, logger_name='morapi'):
        self.verbosity = verbosity
        self.observers = []
        self._logger = logging.getLogger(logger_name)

    def bind(self, callback):
        self.observers.append(callback)

    def __call__(self, message, level=0):
        if self.verbosity < level:
            return
        message = str(message)
        if self.observers:
            for callback in self.observers:
                callback(message)
        else:
            self._logger.info(message)
