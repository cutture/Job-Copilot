"""Whether a Job Posting has an Application: one rule for every place that must leave such a
posting alone (rating, a Rescore, Evidence changes, retention, deletion).

It lives in a module of its own, importing nothing from the app, because postings imports rating
and rating imports evidence_changes, so neither could import it from postings."""


def has_application(posting: str, owner: str) -> str:
    """SQL that is true while the person has an Application for the posting, to put in a query.

    `posting` and `owner` are the query's expressions for the posting's id and its user_id. They
    go into the SQL as written, so they must be code such as "p.id", never input."""
    return f"""EXISTS (SELECT 1 FROM applications a
                       WHERE a.job_posting_id = {posting} AND a.user_id = {owner})"""
