"""The line-label interface shared by rules, CRF, and neural taggers."""

from typing import Protocol


class LineTagger(Protocol):
    """Label source lines without changing their order or number.

    Each result contains a known label and a score in [0,1]. A score is not
    a calibrated probability. Source parsing and evidence assembly stay outside
    the tagger, so every engine uses the same catalog contract.
    """

    name: str

    def predict(self, lines: list[str]) -> list[tuple[str, float]]:
        """Return one label and score for each input line, including empty lines."""
        ...
