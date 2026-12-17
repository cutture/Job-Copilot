#!/usr/bin/env python3
"""Post a ticket's resolution, close it, and add its line to the map's Decisions so far.

Usage: wayfinder_resolve.py <ticket> <answer-file> "<one-line gist>" [--map N]
       wayfinder_resolve.py --self-test
"""
import json
import sys

import map_edit
from issue_edit import gh, read_body

DECISIONS = "Decisions so far"


def insert_decision(body, line):
    """Add one decision line at the end of Decisions so far; raise if the ticket is already there."""
    if line.split("](")[1].split(")")[0] + ")" in body:
        raise ValueError("this ticket is already in the map")
    return map_edit.append_to_section(body, DECISIONS, line)


def main():
    argv = sys.argv[1:]
    if argv == ["--self-test"]:
        body = "## Decisions so far\n\n- [A](u/1): a\n\n## Not yet specified\n\n- fog"
        out = insert_decision(body, "- [B](u/2): b")
        assert out == "## Decisions so far\n\n- [A](u/1): a\n- [B](u/2): b\n\n## Not yet specified\n\n- fog"
        try:
            insert_decision(out, "- [B](u/2): b")
        except ValueError:
            print("self-test passed")
            return 0
        raise AssertionError("duplicate line was accepted")
    map_no = "1"
    if "--map" in argv:
        i = argv.index("--map")
        map_no = argv[i + 1]
        del argv[i : i + 2]
    ticket, answer_file, gist = argv
    info = json.loads(gh("view", ticket, "--json", "title,url"))
    line = f"- [{info['title']}]({info['url']}): {gist}"
    insert_decision(read_body(map_no), line)  # fails before anything is posted
    print(gh("comment", ticket, "--body-file", answer_file).strip())
    gh("close", ticket)
    # map_edit re-reads the map, so another session's edit isn't overwritten, and checks the line.
    map_edit.main(map_no, DECISIONS, line)
    print("closed and added to map")
    return 0


if __name__ == "__main__":
    sys.exit(main())
