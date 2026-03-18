#!/usr/bin/env python3
"""
List Jenkins builds and their change details for a job.

Examples:
  python jenkins_list_builds.py http://jenkins.x.x.com:8080/job/YOUR_JOB/job/devel
  python jenkins_list_builds.py http://jenkins.x.x.com:8080/job/YOUR_JOB/job/devel -n 20
  python jenkins_list_builds.py http://jenkins.x.x.com:8080/job/YOUR_JOB/job/devel --include-message
  python jenkins_list_builds.py http://jenkins.x.x.com:8080/job/YOUR_JOB/job/devel --ticket XX-8762

Auth (if required):
  export JENKINS_USER=your_user
  export JENKINS_TOKEN=your_token
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import sys
from typing import Any, Dict, List, Optional

import requests


def normalize_job_url(url: str) -> str:
    return url.rstrip("/")


def fetch_builds(
    job_url: str,
    limit: int,
    user: Optional[str],
    token: Optional[str],
    verify_tls: bool,
    timeout: int,
) -> List[Dict[str, Any]]:
    # Jenkins JSON API; "tree" trims payload. allBuilds avoids the 100-build cap.
    api_url = f"{job_url}/api/json"
    params = {"tree": f"allBuilds[number,url,result]{{0,{limit}}}"}
    auth = (user, token) if user and token else None
    resp = requests.get(api_url, params=params, auth=auth, verify=verify_tls, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    builds = data.get("allBuilds")
    if builds is None:
        builds = data.get("builds", [])
    return builds


def format_build(build: Dict[str, Any]) -> str:
    number = build.get("number")
    url = build.get("url")
    result = build.get("result")
    return f"#{number}  result={result}  {url}"


def fetch_changes(
    build_url: str,
    user: Optional[str],
    token: Optional[str],
    verify_tls: bool,
    timeout: int,
) -> List[Dict[str, Any]]:
    api_url = f"{build_url.rstrip('/')}/api/json"
    params = {
        "tree": "changeSets[items[commitId,author[fullName],msg,comment]]"
    }
    auth = (user, token) if user and token else None
    resp = requests.get(api_url, params=params, auth=auth, verify=verify_tls, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()

    changes: List[Dict[str, Any]] = []
    for change_set in data.get("changeSets", []):
        items = change_set.get("items", [])
        for item in items:
            changes.append(item)
    return changes


def extract_ticket_numbers(message: str) -> List[str]:
    if not message:
        return []
    # Matches ticket keys like ZT-12525, ABCD-123, etc.
    return list(dict.fromkeys(re.findall(r"\b[A-Z][A-Z0-9]+-\d+\b", message)))


def format_change(change: Dict[str, Any], include_message: bool) -> str:
    message = change.get("msg") or change.get("comment") or ""
    tickets = extract_ticket_numbers(message)
    ticket_str = ",".join(tickets) if tickets else "UNKNOWN"
    commit_id = change.get("commitId") or "UNKNOWN"
    author = "UNKNOWN"
    author_obj = change.get("author")
    if isinstance(author_obj, dict):
        author = author_obj.get("fullName") or author_obj.get("full_name") or author
    if include_message and message:
        return f"ticket={ticket_str}  commit={commit_id}  author={author}  msg={message}"
    return f"ticket={ticket_str}  commit={commit_id}  author={author}"


def write_csv(path: str, rows: List[List[str]]) -> None:
    with open(path, "w", newline="") as csvfile:
        writer = csv.writer(csvfile)
        writer.writerow(
            ["build_number", "build_result", "build_url", "ticket", "commit_id", "author", "message"]
        )
        writer.writerows(rows)


# make sure to change that to default value
DEFAULT_JOB_URL = "http://jenkins.eng.x.x:8080/job/x/job/x"


def main() -> int:
    parser = argparse.ArgumentParser(description="List Jenkins build changes for a job.")
    parser.add_argument(
        "job_url",
        nargs="?",
        default=DEFAULT_JOB_URL,
        help="Jenkins job URL (default: PL_AZT/devel)",
    )
    parser.add_argument("-n", "--limit", type=int, default=10, help="Number of builds to list (default: 10)")
    parser.add_argument("--user", default=os.getenv("JENKINS_USER"), help="Jenkins username (or set JENKINS_USER)")
    parser.add_argument("--token", default=os.getenv("JENKINS_TOKEN"), help="Jenkins API token (or set JENKINS_TOKEN)")
    parser.add_argument(
        "--include-message",
        action="store_true",
        help="Include commit message in output",
    )
    parser.add_argument(
        "--ticket",
        help="Filter builds/changes by Jira ticket key (e.g., ZT-8762)",
    )
    parser.add_argument("--csv", help="Write output rows to this CSV file path")
    parser.add_argument(
        "--insecure",
        action="store_true",
        help="Disable TLS verification (not recommended)",
    )
    parser.add_argument("--timeout", type=int, default=15, help="Request timeout in seconds (default: 15)")
    args = parser.parse_args()

    job_url = normalize_job_url(args.job_url)
    try:
        builds = fetch_builds(
            job_url,
            args.limit,
            args.user,
            args.token,
            verify_tls=not args.insecure,
            timeout=args.timeout,
        )
    except requests.RequestException as exc:
        print(f"Error fetching builds: {exc}", file=sys.stderr)
        return 1

    if not builds:
        print("No builds found.")
        return 0

    csv_rows: List[List[str]] = []

    target_ticket = args.ticket.upper() if args.ticket else None
    any_match = False

    for build in builds:
        build_url = build.get("url")
        if not build_url:
            if not target_ticket:
                print(format_build(build))
                print("  - ticket=UNKNOWN  commit=UNKNOWN  author=UNKNOWN")
            csv_rows.append(
                [
                    str(build.get("number") or ""),
                    str(build.get("result") or ""),
                    str(build.get("url") or ""),
                    "UNKNOWN",
                    "UNKNOWN",
                    "UNKNOWN",
                    "",
                ]
            )
            continue
        try:
            changes = fetch_changes(
                build_url,
                args.user,
                args.token,
                verify_tls=not args.insecure,
                timeout=args.timeout,
            )
        except requests.RequestException as exc:
            if not target_ticket:
                print(format_build(build))
                print(f"  - error fetching changes: {exc}")
            csv_rows.append(
                [
                    str(build.get("number") or ""),
                    str(build.get("result") or ""),
                    str(build.get("url") or ""),
                    "ERROR",
                    "ERROR",
                    "ERROR",
                    str(exc),
                ]
            )
            continue

        if not changes:
            if not target_ticket:
                print(format_build(build))
                print("  - no changes")
            csv_rows.append(
                [
                    str(build.get("number") or ""),
                    str(build.get("result") or ""),
                    str(build.get("url") or ""),
                    "",
                    "",
                    "",
                    "no changes",
                ]
            )
            continue

        build_printed = False
        for change in changes:
            message = change.get("msg") or change.get("comment") or ""
            tickets = extract_ticket_numbers(message)
            ticket_str = ",".join(tickets) if tickets else "UNKNOWN"
            commit_id = change.get("commitId") or "UNKNOWN"
            author = "UNKNOWN"
            author_obj = change.get("author")
            if isinstance(author_obj, dict):
                author = author_obj.get("fullName") or author_obj.get("full_name") or author
            matches_ticket = target_ticket in tickets if target_ticket else True
            if matches_ticket:
                any_match = True
                if not build_printed:
                    print(format_build(build))
                    build_printed = True
                print(f"  - {format_change(change, args.include_message)}")
                csv_rows.append(
                    [
                        str(build.get("number") or ""),
                        str(build.get("result") or ""),
                        str(build.get("url") or ""),
                        ticket_str,
                        commit_id,
                        author,
                        message if args.include_message else "",
                    ]
                )

        if target_ticket and not build_printed and not args.csv:
            # Suppress non-matching builds when filtering.
            continue

    if args.csv:
        write_csv(args.csv, csv_rows)

    if target_ticket and not any_match:
        print(f"No builds found containing ticket {target_ticket}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
