"""Read Cartão Continente e-invoices from a mailbox and parse their PDFs.

No Home Assistant imports, so it can be tested on its own. Each purchase sends an email
from noreply@cartaocontinente.pt with the receipt as a PDF; the PDF text carries the total,
the card balance and what the card has earned (format seen 2026-12).
"""

from __future__ import annotations

from datetime import date, datetime
import email
from email import policy
import imaplib
import io
import re
from typing import Any
from zoneinfo import ZoneInfo

SENDER = "noreply@cartaocontinente.pt"
LISBON = ZoneInfo("Europe/Lisbon")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_AMOUNT = r"(-?\d{1,3}(?:\.\d{3})*,\d{2})"


class MailError(Exception):
    """The mailbox could not be read."""


def amount(text: str) -> float:
    return float(text.replace(".", "").replace(",", "."))


def _find(pattern: str, text: str) -> float | None:
    match = re.search(pattern, text, re.IGNORECASE)
    return amount(match.group(1)) if match else None


def parse_invoice_text(text: str, fallback_time: datetime | None = None) -> dict[str, Any] | None:
    """Fields of one receipt; None when it has no total (not a purchase receipt)."""
    total = _find(r"TOTAL A PAGAR\s*" + _AMOUNT, text)
    if total is None:
        return None
    number = re.search(r"Nro:\s*(\S+\s+\S+)\s+(\d{2}/\d{2}/\d{4})\s+(\d{2}:\d{2})", text)
    when = fallback_time
    if number:
        when = datetime.strptime(f"{number.group(2)} {number.group(3)}", "%d/%m/%Y %H:%M").replace(
            tzinfo=LISBON
        )
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return {
        "time": when,
        "total": total,
        "store": lines[0] if lines else None,
        "invoice": number.group(1) if number else None,
        "earned": _find(r"ACUMULOU NO SEU CARTAO\s*" + _AMOUNT, text),
        "balance": _find(r"SALDO NO CARTAO\s*" + _AMOUNT, text),
        "total_earned": _find(r"J[aá] ganhou com o cart[aã]o\s*" + _AMOUNT, text),
    }


def _filename_time(name: str | None) -> datetime | None:
    """Fatura_Cartao_Continente_20261222_1941.pdf -> 2026-12-22 19:41 Lisbon."""
    match = re.search(r"(\d{8})_(\d{4})", name or "")
    if not match:
        return None
    return datetime.strptime("".join(match.groups()), "%Y%m%d%H%M").replace(tzinfo=LISBON)


def parse_message(raw: bytes) -> dict[str, Any] | None:
    """The first PDF in an email, parsed; None when there is none or it isn't a receipt."""
    from pypdf import PdfReader  # imported here so the parsing tests don't need it

    message = email.message_from_bytes(raw, policy=policy.default)
    for part in message.walk():
        name = part.get_filename()
        if part.get_content_type() != "application/pdf" and not (name or "").lower().endswith(".pdf"):
            continue
        reader = PdfReader(io.BytesIO(part.get_payload(decode=True)))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
        return parse_invoice_text(text, _filename_time(name))
    return None


def _all_mail_folder(imap: imaplib.IMAP4) -> str:
    """Gmail's "All Mail" (flagged \\All, whatever its language), else INBOX."""
    _, lines = imap.list()
    for line in lines or []:
        decoded = line.decode(errors="replace") if isinstance(line, bytes) else str(line)
        match = re.match(r'\((?P<flags>[^)]*)\) "[^"]*" (?P<name>.+)$', decoded)
        if match and "\\All" in match.group("flags"):
            return match.group("name")
    return "INBOX"


def fetch_new_messages(server: str, port: int, username: str, password: str,
                       since: date, known: set[bytes]) -> tuple[dict[bytes, bytes], set[bytes]]:
    """Raw emails from Continente since `since` whose UIDs are not in `known`, and the UIDs of
    every email in that window (to prune what fell out of it). Blocking."""
    try:
        with imaplib.IMAP4_SSL(server, port, timeout=30) as imap:
            imap.login(username, password)
            folder = _all_mail_folder(imap)
            imap.select(folder if folder.startswith('"') else f'"{folder}"', readonly=True)
            day = f"{since.day:02d}-{MONTHS[since.month - 1]}-{since.year}"
            _, data = imap.uid("SEARCH", None, "FROM", f'"{SENDER}"', "SINCE", day)
            found: dict[bytes, bytes] = {}
            in_window = set((data[0] or b"").split())
            for uid in in_window:
                if uid in known:
                    continue
                _, parts = imap.uid("FETCH", uid, "(BODY.PEEK[])")  # PEEK: leave them unread
                raw = next((p[1] for p in parts if isinstance(p, tuple)), None)
                if raw:
                    found[uid] = raw
            return found, in_window
    except (imaplib.IMAP4.error, OSError) as err:
        raise MailError(str(err)) from err


def encode_receipts(parsed: dict[bytes, dict[str, Any] | None]) -> dict[str, dict[str, Any] | None]:
    """JSON-safe copy for the store: bytes UIDs become str, datetimes ISO strings."""
    return {
        uid.decode(): None if r is None else {**r, "time": r["time"].isoformat() if r.get("time") else None}
        for uid, r in parsed.items()
    }


def decode_receipts(data: dict[str, dict[str, Any] | None]) -> dict[bytes, dict[str, Any] | None]:
    return {
        uid.encode(): None if r is None else {**r, "time": datetime.fromisoformat(r["time"]) if r.get("time") else None}
        for uid, r in data.items()
    }


# shortcut: UIDs are trusted as-is; if the mailbox's UIDVALIDITY ever changes, remove the
# integration's .storage file (or the entry) so receipts are read again.
def prune(parsed: dict[bytes, Any], in_window: set[bytes]) -> bool:
    """Drop entries that fell out of the lookback window. True when something was dropped."""
    gone = [uid for uid in parsed if uid not in in_window]
    for uid in gone:
        del parsed[uid]
    return bool(gone)


def summarize(invoices: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    """Sensor values from parsed receipts (any order)."""
    dated = sorted((i for i in invoices if i.get("time")), key=lambda i: i["time"])
    last = dated[-1] if dated else None
    with_balance = [i for i in dated if i.get("balance") is not None]
    this_month = [i for i in dated if (i["time"].year, i["time"].month) == (now.year, now.month)]
    return {
        "balance": with_balance[-1]["balance"] if with_balance else None,
        "balance_as_of": with_balance[-1]["time"] if with_balance else None,
        "total_earned": next(
            (i["total_earned"] for i in reversed(dated) if i.get("total_earned") is not None), None
        ),
        "last_total": last["total"] if last else None,
        "last": {k: last[k] for k in ("time", "store", "invoice", "earned")} if last else {},
        "month": now.strftime("%Y-%m"),
        "month_spent": round(sum(i["total"] for i in this_month), 2),
        "month_purchases": len(this_month),
    }
