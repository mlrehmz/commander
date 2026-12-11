"""End-to-end operating-point selection for development catalogs."""

import math
from bisect import bisect_right

from .audit import audit_catalog
from .parser import ParserEngine, assemble

SELECTION_LABELS = {
    "option_declaration",
    "option_continuation",
    "subcommand_declaration",
    "positional_declaration",
}


def _selection_scores(predictions):
    return {score for label, score in predictions if label in SELECTION_LABELS}


def threshold_candidates(page_predictions):
    """Return the cutoff values to report around catalog state changes."""
    scores = {0.0, 1.0}.union(*map(_selection_scores, page_predictions))
    scores.update(math.nextafter(score, math.inf) for score in tuple(scores) if score < 1.0)
    return sorted(score for score in scores if 0.0 <= score <= 1.0)


def evaluate_thresholds(pages, page_predictions, *, version):
    """Score thresholds by exact option spellings and source-evidence audit."""
    if len(pages) != len(page_predictions) or not pages:
        raise ValueError("development pages and predictions must be nonempty and aligned")
    all_thresholds = threshold_candidates(page_predictions)
    # Assemble each page only at its own score boundaries, then merge the states.
    # This is equivalent to evaluating every global boundary without reparsing
    # unchanged pages hundreds of times.
    page_states = []
    for (entry, source, annotation), predictions in zip(pages, page_predictions):
        # A line remains accepted at its score and drops just above it.
        local_thresholds = [0.0] + sorted(
            math.nextafter(score, math.inf)
            for score in _selection_scores(predictions)
            if 0.0 <= score < 1.0
        )
        expected = {
            (tuple(annotation["reference"]["command_path"]), alias["value"])
            for record in annotation["reference"]["flags"]
            for alias in record["aliases"]
        }
        states = []
        for threshold in local_thresholds:
            catalog = assemble(
                source,
                tuple(entry["command_path"]),
                predictions,
                ParserEngine(
                    tagger=ScoreNamedTagger(version),
                    threshold=threshold,
                    version=version,
                ),
            )
            actual = {
                (tuple(catalog["command_path"]), alias["value"])
                for record in catalog["flags"]
                for alias in record["aliases"]
            }
            states.append(
                {
                    "tp": len(expected & actual),
                    "fp": len(actual - expected),
                    "fn": len(expected - actual),
                    "accepted_flag_records": len(catalog["flags"]),
                    "accepted_option_spellings": sum(
                        len(record["aliases"]) for record in catalog["flags"]
                    ),
                    "evidence_audit_issues": len(audit_catalog(catalog)),
                }
            )
        page_states.append((entry, local_thresholds, states))

    results = []
    for threshold in all_thresholds:
        by_project = {}
        totals = {key: 0 for key in ("tp", "fp", "fn")}
        accepted_records = 0
        accepted_spellings = 0
        audit_issues = 0
        for entry, local_thresholds, states in page_states:
            index = bisect_right(local_thresholds, threshold) - 1
            counts = states[index]
            project = by_project.setdefault(entry["project"], {key: 0 for key in totals})
            for key, value in counts.items():
                if key in totals:
                    totals[key] += value
                    project[key] += value
            accepted_records += counts["accepted_flag_records"]
            accepted_spellings += counts["accepted_option_spellings"]
            audit_issues += counts["evidence_audit_issues"]

        project_precision, project_recall = [], []
        for counts in by_project.values():
            project_precision.append(
                counts["tp"] / (counts["tp"] + counts["fp"]) if counts["tp"] + counts["fp"] else 0.0
            )
            project_recall.append(
                counts["tp"] / (counts["tp"] + counts["fn"]) if counts["tp"] + counts["fn"] else 0.0
            )
        results.append(
            {
                "threshold": threshold,
                **totals,
                "precision": totals["tp"] / (totals["tp"] + totals["fp"])
                if totals["tp"] + totals["fp"]
                else None,
                "recall": totals["tp"] / (totals["tp"] + totals["fn"])
                if totals["tp"] + totals["fn"]
                else 0.0,
                "project_macro_precision": sum(project_precision) / len(project_precision),
                "project_macro_recall": sum(project_recall) / len(project_recall),
                "accepted_flag_records": accepted_records,
                "accepted_option_spellings": accepted_spellings,
                "evidence_audit_issues": audit_issues,
                "projects": len(by_project),
            }
        )
    return results


def select_operating_point(results, *, minimum_precision=0.99, minimum_records=500):
    """Select maximum project-macro recall under preregistered constraints."""
    eligible = [
        result
        for result in results
        if result["precision"] is not None
        and result["precision"] >= minimum_precision
        and result["accepted_flag_records"] >= minimum_records
        and result["evidence_audit_issues"] == 0
    ]
    return max(
        eligible,
        key=lambda row: (row["project_macro_recall"], -row["threshold"]),
        default=None,
    )


class ScoreNamedTagger:
    """Carry a stable engine name into the catalog without changing predictions."""

    def __init__(self, name):
        self.name = name

    def predict(self, lines):
        """Return the wrapped labels and scores under this engine name."""
        raise NotImplementedError("threshold evaluation supplies predictions directly")
