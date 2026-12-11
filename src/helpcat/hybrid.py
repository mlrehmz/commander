"""Experimental, evidence-preserving tagger combinations."""

from .parser import RulesTagger


class RulesOptionBackstop:
    """Use a rules option declaration when a learned tagger disagrees."""

    name = "neural+rules-option-backstop"

    def __init__(self, tagger, *, score=0.99):
        if not 0 <= score <= 1:
            raise ValueError("backstop score must be in [0, 1]")
        self.tagger = tagger
        self.rules = RulesTagger()
        self.score = score

    def predict(self, lines):
        """Use rules for supported option labels and retain other model labels."""
        learned = self.tagger.predict(lines)
        rules = self.rules.predict(lines)
        if len(learned) != len(lines) or len(rules) != len(lines):
            raise ValueError("tagger outputs must match the input line count")
        return [
            ("option_declaration", max(score, self.score))
            if rule_label == "option_declaration" and label != "option_declaration"
            else (label, score)
            for (label, score), (rule_label, _) in zip(learned, rules)
        ]
