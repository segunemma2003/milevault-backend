"""Shared list ordering: rows that need someone's attention first (in the given order), then the rest."""
from sqlalchemy import case


def attention_first(column, *statuses):
    """ORDER BY key: rows whose `column` is statuses[0] first, then statuses[1], …, then everything else."""
    return case({s: i for i, s in enumerate(statuses)}, value=column, else_=len(statuses))
