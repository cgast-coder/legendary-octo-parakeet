#!/usr/bin/env python3
"""List Zendesk tickets from 2025 with handle time over 20 minutes.

Usage:
    # Using a CSV data file:
    python zendesk_handle_time.py --file tickets.csv

    # Using the Zendesk API directly:
    python zendesk_handle_time.py --subdomain mycompany --email agent@example.com --token API_TOKEN

    # Adjust the threshold (default: 20 minutes):
    python zendesk_handle_time.py --file tickets.csv --threshold 30

Environment variables (alternative to CLI args for API mode):
    ZENDESK_SUBDOMAIN
    ZENDESK_EMAIL
    ZENDESK_API_TOKEN
"""

import argparse
import csv
import json
import os
import sys
from datetime import datetime

HANDLE_TIME_THRESHOLD_MINUTES = 20
TARGET_YEAR = 2025


def parse_handle_time_minutes(value):
    """Parse a handle time value into minutes.

    Accepts:
      - Numeric values (treated as minutes)
      - "HH:MM:SS" format
      - "MM:SS" format
    """
    if value is None:
        return None

    value = str(value).strip()
    if not value or value.lower() in ("", "none", "null", "n/a"):
        return None

    # Handle HH:MM:SS or MM:SS format
    if ":" in value:
        parts = value.split(":")
        try:
            if len(parts) == 3:
                h, m, s = [float(p) for p in parts]
                return h * 60 + m + s / 60
            elif len(parts) == 2:
                m, s = [float(p) for p in parts]
                return m + s / 60
        except ValueError:
            return None

    # Treat as raw minutes
    try:
        return float(value)
    except ValueError:
        return None


def is_in_target_year(date_str, year=TARGET_YEAR):
    """Check if a date string falls within the target year."""
    if not date_str:
        return False
    date_str = str(date_str).strip()
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%m/%d/%Y",
                "%m/%d/%Y %H:%M:%S", "%d/%m/%Y", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            dt = datetime.strptime(date_str.replace("+00:00", "Z").rstrip("Z") + "Z",
                                   fmt if fmt.endswith("Z") else fmt)
        except ValueError:
            try:
                dt = datetime.strptime(date_str, fmt)
            except ValueError:
                continue
        return dt.year == year
    # Fallback: check if the year appears in the string
    return str(year) in date_str


def load_tickets_from_csv(filepath):
    """Load tickets from a CSV file.

    Expected columns (case-insensitive, flexible naming):
      - ticket id: 'id', 'ticket_id', 'ticket id'
      - date: 'created_at', 'created', 'date', 'created_date'
      - handle time: 'handle_time', 'handle time', 'handle_time_minutes',
                     'handle_time_min', 'handling_time'
      - subject (optional): 'subject', 'title', 'description'
      - status (optional): 'status'
      - assignee (optional): 'assignee', 'agent', 'assigned_to'
    """
    tickets = []
    with open(filepath, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        # Normalize header names
        header_map = {}
        for field in reader.fieldnames or []:
            key = field.strip().lower().replace(" ", "_")
            header_map[key] = field

        def col(candidates):
            for c in candidates:
                if c in header_map:
                    return header_map[c]
            return None

        id_col = col(["id", "ticket_id", "ticket_id"])
        date_col = col(["created_at", "created", "date", "created_date"])
        handle_col = col(["handle_time", "handle_time_minutes", "handle_time_min",
                          "handling_time", "handle_time_(minutes)"])
        subject_col = col(["subject", "title", "description"])
        status_col = col(["status"])
        assignee_col = col(["assignee", "agent", "assigned_to"])

        if not handle_col:
            print("Error: Could not find a handle time column in the CSV.", file=sys.stderr)
            print(f"Available columns: {reader.fieldnames}", file=sys.stderr)
            sys.exit(1)

        for row in reader:
            tickets.append({
                "id": row.get(id_col, "N/A") if id_col else "N/A",
                "created_at": row.get(date_col, "") if date_col else "",
                "handle_time_raw": row.get(handle_col, ""),
                "subject": row.get(subject_col, "") if subject_col else "",
                "status": row.get(status_col, "") if status_col else "",
                "assignee": row.get(assignee_col, "") if assignee_col else "",
            })
    return tickets


def load_tickets_from_api(subdomain, email, token):
    """Load tickets from the Zendesk API (requires 'requests' package)."""
    try:
        import requests
    except ImportError:
        print("Error: 'requests' package is required for API mode.", file=sys.stderr)
        print("Install it with: pip install requests", file=sys.stderr)
        sys.exit(1)

    base_url = f"https://{subdomain}.zendesk.com/api/v2"
    auth = (f"{email}/token", token)
    tickets = []

    # Search for tickets created in 2025
    search_url = f"{base_url}/search.json"
    params = {
        "query": "type:ticket created>=2025-01-01 created<2026-01-01",
        "sort_by": "created_at",
        "sort_order": "asc",
    }

    page = 1
    while True:
        params["page"] = page
        resp = requests.get(search_url, params=params, auth=auth, timeout=30)
        if resp.status_code != 200:
            print(f"Error: Zendesk API returned status {resp.status_code}", file=sys.stderr)
            print(resp.text, file=sys.stderr)
            sys.exit(1)

        data = resp.json()
        for ticket in data.get("results", []):
            # Fetch ticket metrics for handle time
            ticket_id = ticket["id"]
            metrics_url = f"{base_url}/tickets/{ticket_id}/metrics.json"
            metrics_resp = requests.get(metrics_url, auth=auth, timeout=30)
            handle_minutes = None
            if metrics_resp.status_code == 200:
                metrics = metrics_resp.json().get("ticket_metric", {})
                # agent_wait_time_in_minutes or full_resolution_time
                handle_minutes = (
                    metrics.get("agent_wait_time_in_minutes", {}).get("calendar")
                    or metrics.get("reply_time_in_minutes", {}).get("calendar")
                )

            tickets.append({
                "id": str(ticket_id),
                "created_at": ticket.get("created_at", ""),
                "handle_time_raw": str(handle_minutes) if handle_minutes else "",
                "subject": ticket.get("subject", ""),
                "status": ticket.get("status", ""),
                "assignee": str(ticket.get("assignee_id", "")),
            })

        if data.get("next_page") is None:
            break
        page += 1

    return tickets


def filter_tickets(tickets, year=TARGET_YEAR, threshold_minutes=HANDLE_TIME_THRESHOLD_MINUTES):
    """Filter tickets by year and handle time threshold."""
    results = []
    for t in tickets:
        if not is_in_target_year(t["created_at"], year):
            continue
        handle_minutes = parse_handle_time_minutes(t["handle_time_raw"])
        if handle_minutes is None:
            continue
        if handle_minutes > threshold_minutes:
            results.append({
                **t,
                "handle_time_minutes": round(handle_minutes, 2),
            })
    # Sort by handle time descending
    results.sort(key=lambda x: x["handle_time_minutes"], reverse=True)
    return results


def print_results(tickets, output_format="table", threshold=HANDLE_TIME_THRESHOLD_MINUTES):
    """Print filtered tickets in the requested format."""
    if not tickets:
        print("No Zendesk tickets from 2025 found with handle time over the threshold.")
        return

    if output_format == "json":
        print(json.dumps(tickets, indent=2))
        return

    if output_format == "csv":
        writer = csv.DictWriter(sys.stdout,
                                fieldnames=["id", "created_at", "handle_time_minutes",
                                            "subject", "status", "assignee"])
        writer.writeheader()
        for t in tickets:
            writer.writerow({k: t.get(k, "") for k in writer.fieldnames})
        return

    # Table format
    print(f"\nZendesk Tickets from 2025 with Handle Time > {threshold} minutes")
    print("=" * 100)
    print(f"{'Ticket ID':<12} {'Created':<22} {'Handle Time (min)':<20} "
          f"{'Status':<12} {'Subject'}")
    print("-" * 100)
    for t in tickets:
        subject = t.get("subject", "")
        if len(subject) > 40:
            subject = subject[:37] + "..."
        print(f"{t['id']:<12} {t['created_at']:<22} {t['handle_time_minutes']:<20.1f} "
              f"{t.get('status', ''):<12} {subject}")
    print("-" * 100)
    print(f"Total: {len(tickets)} ticket(s)")


def main():
    parser = argparse.ArgumentParser(
        description="List Zendesk tickets from 2025 with handle time over 20 minutes."
    )
    parser.add_argument("--file", "-f", help="Path to a CSV file containing ticket data.")
    parser.add_argument("--subdomain", help="Zendesk subdomain (or set ZENDESK_SUBDOMAIN).")
    parser.add_argument("--email", help="Agent email (or set ZENDESK_EMAIL).")
    parser.add_argument("--token", help="Zendesk API token (or set ZENDESK_API_TOKEN).")
    parser.add_argument("--threshold", type=float, default=HANDLE_TIME_THRESHOLD_MINUTES,
                        help=f"Handle time threshold in minutes (default: {HANDLE_TIME_THRESHOLD_MINUTES}).")
    parser.add_argument("--year", type=int, default=TARGET_YEAR,
                        help=f"Target year to filter (default: {TARGET_YEAR}).")
    parser.add_argument("--format", choices=["table", "json", "csv"], default="table",
                        help="Output format (default: table).")
    args = parser.parse_args()

    threshold = args.threshold
    year = args.year

    if args.file:
        tickets = load_tickets_from_csv(args.file)
    else:
        subdomain = args.subdomain or os.environ.get("ZENDESK_SUBDOMAIN")
        email = args.email or os.environ.get("ZENDESK_EMAIL")
        token = args.token or os.environ.get("ZENDESK_API_TOKEN")

        if not all([subdomain, email, token]):
            print("Error: Provide either --file or Zendesk API credentials.", file=sys.stderr)
            print("See --help for usage details.", file=sys.stderr)
            sys.exit(1)

        tickets = load_tickets_from_api(subdomain, email, token)

    filtered = filter_tickets(tickets, year=year, threshold_minutes=threshold)
    print_results(filtered, output_format=args.format, threshold=threshold)


if __name__ == "__main__":
    main()
