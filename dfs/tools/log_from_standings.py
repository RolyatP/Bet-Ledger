#!/usr/bin/env python3
"""Append DraftKings contest standings to the DFS ledger.

Usage:
    python3 dfs/tools/log_from_standings.py CSV --username USER --sport SPORT --date YYYY-MM-DD --contest NAME --contest-id ID --fee FEE [--payout DOLLARS] [--infer-payout] [--entries PATH] [--dry-run]
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import tempfile
from datetime import date as date_cls
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

USAGE = (
    "python3 dfs/tools/log_from_standings.py CSV --username USER --sport SPORT "
    "--date YYYY-MM-DD --contest NAME --contest-id ID --fee FEE "
    "[--payout DOLLARS] [--infer-payout] [--entries PATH] [--dry-run]"
)

DEFAULT_ENTRIES = Path(__file__).resolve().parent.parent / "entries.json"
HEADER = ["Rank", "EntryId", "EntryName", "TimeRemaining", "Points", "Lineup"]
SLOTS = (
    "UTIL", "SUPER", "FLEX", "DST", "CPT", "PG", "SG", "SF", "PF",
    "QB", "RB", "WR", "TE", "C", "G", "F", "K",
)
SLOT_RE = re.compile(r"(?:^|(?<=\s))(" + "|".join(SLOTS) + r")(?=\s|$)")
NBA_ORDER = ["PG", "SG", "SF", "PF", "C", "G", "F", "UTIL"]
NFL_ORDER = ["QB", "RB", "WR", "TE", "FLEX", "DST", "K"]


def fail(message: str, code: int = 1) -> None:
    print(message, file=sys.stderr)
    raise SystemExit(code)


def parse_money(text: str, label: str) -> Decimal:
    raw = str(text).strip().replace("$", "").replace(",", "")
    try:
        value = Decimal(raw)
    except InvalidOperation:
        fail(f"{label} is not a number: {text}")
    if value.is_nan() or value < 0:
        fail(f"{label} cannot be negative")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        fail(f"{label} has more than 2 decimal places")
    return value


def json_number(value: Decimal):
    """Whole dollars stay integers. Other values stay exact decimal text."""
    if value == value.to_integral_value():
        return int(value)
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return json.loads(text)


def parse_sport(text: str) -> str:
    sport = (text or "").strip().upper()
    if sport == "BASKETBALL":
        return "NBA"
    if sport == "FOOTBALL":
        return "NFL"
    if not re.fullmatch(r"[A-Z][A-Z0-9]{1,11}", sport or ""):
        fail("sport must be a short code such as NFL or NBA")
    return sport


def parse_date(text: str) -> str:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text or ""):
        fail("date must be YYYY-MM-DD")
    try:
        date_cls.fromisoformat(text)
    except ValueError:
        fail(f"date is not a real calendar day: {text}")
    return text


def parse_token(text: str, label: str) -> str:
    token = str(text).strip()
    if not token or any(ch.isspace() for ch in token):
        fail(f"{label} is required and cannot contain spaces")
    return token


def contest_type(name: str) -> str:
    folded = name.lower()
    if "single entry" in folded or "single-entry" in folded:
        return "Single Entry"
    if re.search(r"\b3[\s-]*max\b", folded) or "3 entry max" in folded:
        return "3-max"
    if "double up" in folded or "double-up" in folded or "50/50" in folded:
        return "Cash"
    return "GPP"


def is_user_entry(entry_name: str, username: str) -> bool:
    name = entry_name.strip()
    if name == username:
        return True
    prefix = username + " ("
    if name.startswith(prefix) and name.endswith(")"):
        return re.fullmatch(r"\d+/\d+", name[len(prefix):-1]) is not None
    return False


def parse_score(cell: str) -> Decimal:
    text = cell.strip()
    if text == "":
        return Decimal("0")
    try:
        return Decimal(text.replace(",", ""))
    except InvalidOperation:
        fail(f"points value is not a number: {cell}")
        raise


def parse_lineup(text: str) -> list[dict]:
    raw = text.strip()
    if not raw:
        return []
    matches = list(SLOT_RE.finditer(raw))
    if not matches:
        return [{"slot": "", "player": raw}]
    lineup = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(raw)
        player = raw[match.end():end].strip()
        if player:
            lineup.append({"slot": match.group(1), "player": player})
    return lineup


def order_lineup(lineup: list[dict], sport: str) -> list[dict]:
    order = NBA_ORDER if sport == "NBA" else NFL_ORDER if sport == "NFL" else None
    if not order:
        return lineup
    rank = {slot: index for index, slot in enumerate(order)}
    if any(player["slot"] not in rank for player in lineup):
        return lineup
    indexed = sorted(enumerate(lineup), key=lambda item: (rank[item[1]["slot"]], item[0]))
    return [player for _, player in indexed]


def load_standings(path: Path) -> list[dict]:
    if not path.is_file():
        fail(f"standings file not found: {path}")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        try:
            header = next(reader)
        except StopIteration:
            fail("standings CSV is empty")
        got = [cell.strip().lstrip("\ufeff") for cell in header[:6]]
        if got != HEADER:
            fail(f"unexpected standings columns: {got}")
        rows = []
        for row in reader:
            if len(row) < 2 or not row[1].strip():
                continue
            while len(row) < 6:
                row.append("")
            rank = row[0].strip().replace(",", "")
            if not rank.isdigit():
                fail(f"rank is not a whole number for entry {row[1].strip()}: {row[0]!r}")
            rows.append({
                "rank": int(rank),
                "entry_id": row[1].strip(),
                "entry_name": row[2].strip(),
                "time_remaining": row[3].strip(),
                "points": row[4].strip(),
                "lineup": row[5].strip(),
            })
    if not rows:
        fail(f"no entries found in {path}")
    return rows


def percentile_beaten(score: Decimal, scores: list[Decimal], field_size: int) -> Decimal:
    beaten = sum(1 for other in scores if other < score)
    return (Decimal(beaten) * Decimal(100) / Decimal(field_size)).quantize(
        Decimal("0.1"), rounding=ROUND_HALF_UP
    )


def build_entry(row: dict, scores: list[Decimal], field_size: int, sport: str, when: str,
                contest: str, contest_id: str, fee: Decimal, payout: Decimal, inferred: bool) -> dict:
    live = row["time_remaining"] not in {"", "0"}
    entry = {
        "id": f"dk-{contest_id}-{row['entry_id']}",
        "sport": sport,
        "date": when,
        "site": "DK",
        "contest": contest,
        "contestId": contest_id,
        "entryId": row["entry_id"],
        "contestType": contest_type(contest),
        "fee": json_number(fee),
        "field": field_size,
        "rank": row["rank"],
        "percentile": json_number(percentile_beaten(parse_score(row["points"]), scores, field_size)),
        "lineupLabel": row["entry_name"],
        "lineup": order_lineup(parse_lineup(row["lineup"]), sport),
        "score": json_number(parse_score(row["points"])),
    }
    if live:
        entry["result"] = "pending"
        entry["notes"] = "Logged from standings while time was still remaining."
    else:
        entry["winnings"] = json_number(payout)
        entry["result"] = "cashed" if payout > 0 else "missed"
        if inferred:
            entry["payoutInferred"] = True
            entry["notes"] = "Payout inferred. The standings export has no payout column."
    return entry


def entry_key(entry: dict):
    contest_id = entry.get("contestId")
    entry_id = entry.get("entryId")
    if contest_id in (None, "") or entry_id in (None, ""):
        return None
    return (str(contest_id), str(entry_id))


def load_entries(path: Path) -> list:
    if not path.is_file():
        fail(f"entries file not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as err:
        fail(f"entries file is not valid JSON: {err}")
    if not isinstance(data, list):
        fail("entries file must be a JSON array")
    return data


def save_entries(path: Path, entries: list) -> None:
    text = json.dumps(entries, indent=2, ensure_ascii=False) + "\n"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def run(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 dfs/tools/log_from_standings.py",
        usage=USAGE,
        description="Append one user's DraftKings standings rows to dfs/entries.json.",
    )
    parser.add_argument("csv", type=Path, help="DraftKings contest standings CSV")
    parser.add_argument("--username", required=True, help="DraftKings username, e.g. ptpoker74")
    parser.add_argument("--sport", required=True, help="NFL or NBA")
    parser.add_argument("--date", required=True, help="Slate date, YYYY-MM-DD")
    parser.add_argument("--contest", required=True, help="Contest name")
    parser.add_argument("--contest-id", required=True, help="DraftKings contest id")
    parser.add_argument("--fee", required=True, help="Entry fee in dollars")
    parser.add_argument("--payout", default=None, help="Payout in dollars. Omit for $0 inferred")
    parser.add_argument("--infer-payout", action="store_true",
                        help="Flag an explicit --payout as inferred")
    parser.add_argument("--entries", type=Path, default=DEFAULT_ENTRIES,
                        help="Ledger JSON array (default: dfs/entries.json)")
    parser.add_argument("--dry-run", action="store_true", help="Print entries without writing")
    args = parser.parse_args(argv)

    username = args.username.strip()
    if not username:
        fail("username is required")
    sport = parse_sport(args.sport)
    when = parse_date(args.date)
    contest = args.contest.strip()
    if not contest:
        fail("contest name is required")
    contest_id = parse_token(args.contest_id, "contest id")
    fee = parse_money(args.fee, "fee")
    if args.payout is None:
        payout = Decimal("0")
        inferred = True
    else:
        payout = parse_money(args.payout, "payout")
        inferred = args.infer_payout

    rows = load_standings(args.csv)
    field_size = len(rows)
    scores = [parse_score(row["points"]) for row in rows]
    mine = [row for row in rows if is_user_entry(row["entry_name"], username)]
    print(f"contest {contest_id} field {field_size}")
    if not mine:
        print(f"no entries for {username} in {args.csv.name} ({field_size} entries)", file=sys.stderr)
        return 1
    mine.sort(key=lambda row: (row["rank"], row["entry_id"]))

    entries = load_entries(args.entries)
    known = {key for key in (entry_key(entry) for entry in entries) if key}
    known_ids = {entry.get("id") for entry in entries}
    added = 0
    skipped = 0
    for row in mine:
        built = build_entry(row, scores, field_size, sport, when, contest, contest_id, fee, payout, inferred)
        key = entry_key(built)
        if key in known or built["id"] in known_ids:
            skipped += 1
            print(f"skip {built['id']} already logged")
            continue
        entries.append(built)
        known.add(key)
        known_ids.add(built["id"])
        added += 1
        flag = " inferred" if built.get("payoutInferred") else ""
        print(
            f"append {built['id']} {built['lineupLabel']} rank {built['rank']} "
            f"score {built['score']} percentile {built['percentile']} "
            f"payout {built.get('winnings', 'pending')}{flag} result {built['result']}"
        )
    if added and not args.dry_run:
        save_entries(args.entries, entries)
        print(f"wrote {args.entries} ({added} new, {skipped} already logged)")
    elif args.dry_run:
        print(f"dry run ({added} new, {skipped} already logged)")
    else:
        print(f"wrote nothing ({added} new, {skipped} already logged)")
    return 0


def self_test() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        csv_path = root / "standings.csv"
        csv_path.write_bytes(
            b"\xef\xbb\xbf"
            + (
                "Rank,EntryId,EntryName,TimeRemaining,Points,Lineup,,Player,Roster Position,%Drafted,FPTS\n"
                "1,100,alpha,0,30,PG One SG Two,Extra,Someone,PG,10%,1\n"
                "2,101,ptpoker74 (2/2),0,20,"
                "C Moussa Diabate F Naji Marshall G Derrick White PF Kel'el Ware "
                "PG Anthony Black SF Desmond Bane SG Cedric Coward UTIL Paul George,"
                "Extra,Someone,PG,1%,1\n"
                "2,102,other,0,20,PG A,Extra,Someone,PG,1%,1\n"
                "4,103,a.b+c,0,10,PG Jalen Suggs SG Cam Spencer,Extra,Someone,PG,1%,1\n"
                "5,104,ptpoker740,0,5,PG Nope,Extra,Someone,PG,1%,1\n"
                ",,ownership only,,,,Extra,Other,C,1%,2\n"
            ).encode("utf-8")
        )
        ledger = root / "entries.json"
        sentinel = {
            "id": "d1",
            "sport": "NFL",
            "date": "2026-11-29",
            "place": 2913,
            "notes": "unchanged",
        }
        save_entries(ledger, [sentinel])
        base = [
            "--username", "ptpoker74", "--sport", "nba", "--date", "2026-12-14",
            "--contest", "NBA $12K And-One [20 Entry Max]", "--contest-id", "198798078",
            "--fee", "1", "--entries", str(ledger),
        ]
        if run([str(csv_path), *base]) != 0:
            fail("self-test: expected the username to be found")
        data = load_entries(ledger)
        if data[0] != sentinel:
            fail(f"self-test: existing row changed: {data[0]}")
        if len(data) != 2:
            fail(f"self-test: expected 2 rows, got {len(data)}")
        row = data[1]
        if row["id"] != "dk-198798078-101":
            fail(f"self-test: unexpected id {row['id']}")
        if row["sport"] != "NBA" or row["field"] != 5 or row["rank"] != 2:
            fail(f"self-test: bad field or rank {row}")
        if row["percentile"] != 40 or row["score"] != 20 or row["payoutInferred"] is not True:
            fail(f"self-test: bad percentile or payout {row}")
        if row["result"] != "missed" or row["winnings"] != 0 or row["contestType"] != "GPP":
            fail(f"self-test: bad result {row}")
        slots = [player["slot"] for player in row["lineup"]]
        if slots != ["PG", "SG", "SF", "PF", "C", "G", "F", "UTIL"]:
            fail(f"self-test: lineup order {slots}")
        if row["lineup"][3]["player"] != "Kel'el Ware":
            fail(f"self-test: player parse {row['lineup']}")
        before = ledger.read_bytes()
        if run([str(csv_path), *base]) != 0:
            fail("self-test: second run failed")
        if ledger.read_bytes() != before:
            fail("self-test: second run rewrote the file")
        if run([str(csv_path), *base, "--dry-run"]) != 0:
            fail("self-test: dry run failed")
        if ledger.read_bytes() != before:
            fail("self-test: dry run wrote the file")
        special = root / "special.csv"
        special.write_text(
            "Rank,EntryId,EntryName,TimeRemaining,Points,Lineup\n"
            "1,9,a.b+c,0,10,PG Jalen Suggs SG Cam Spencer\n",
            encoding="utf-8",
        )
        if run([
            str(special), "--username", "a.b+c", "--sport", "NBA", "--date", "2026-12-14",
            "--contest", "NBA $500 And-One", "--contest-id", "55", "--fee", "1",
            "--payout", "2.50", "--entries", str(ledger),
        ]) != 0:
            fail("self-test: special username was not found")
        cashed = load_entries(ledger)[-1]
        if cashed["winnings"] != 2.5 or cashed["result"] != "cashed" or "payoutInferred" in cashed:
            fail(f"self-test: confirmed payout was flagged: {cashed}")
        if cashed["lineup"][0]["player"] != "Jalen Suggs":
            fail(f"self-test: special lineup {cashed['lineup']}")
        missing = run([
            str(csv_path), "--username", "nobody", "--sport", "NFL", "--date", "2026-12-14",
            "--contest", "NFL $1 Single Entry", "--contest-id", "9", "--fee", "1",
            "--entries", str(ledger),
        ])
        if missing != 1:
            fail(f"self-test: missing user exited {missing}")
        single = contest_type("NFL $125K Fair Catch [Single Entry]")
        three = contest_type("NFL Thursday [3-max]")
        cash = contest_type("NBA $1 Double Up")
        if (single, three, cash) != ("Single Entry", "3-max", "Cash"):
            fail(f"self-test: contest types {(single, three, cash)}")
    print("self-test ok")
    return 0


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--self-test":
        return self_test()
    return run(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
