"""Exceptions in padel booker flow"""


class PlayerSelectionExhaustedError(Exception):
    """Raised when all possible player combinations have been tried without success."""
