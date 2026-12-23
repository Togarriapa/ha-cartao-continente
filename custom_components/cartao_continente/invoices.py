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
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

SENDER = "noreply@cartaocontinente.pt"
LISBON = ZoneInfo("Europe/Lisbon")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_AMOUNT = r"(-?\d{1,3}(?:\.\d{3})*,\d{2})"
MAX_ITEMS = 50  # items kept in entity attributes / event data
MAX_PARSE_RETRIES = 5
# Receipt line formats are guessed from one sample (2026-12): "(C) NAME 19,99", an optional
# "2 x 1,49" / "0,532 kg x 4,99" quantity (inline or on the next line), and payment lines
# like "Cartao Credito 36,98" between "TOTAL A PAGAR" and "ACUMULOU NO SEU CARTAO".
_ITEM = re.compile(r"^\(([A-Z0-9])\)\s+(.+?)\s+" + _AMOUNT + r"$")
_QTY = r"(\d+(?:,\d{1,3})?)\s*(?:kg|un)?\s*[xX*]\s*-?\d{1,3}(?:\.\d{3})*,\d{2}(?:\s*(?:€|EUR)?\s*/\s*\w+)?"
_QTY_LINE = re.compile(r"^" + _QTY + r"$", re.IGNORECASE)
_QTY_INLINE = re.compile(r"^(.+?)\s+" + _QTY + r"$", re.IGNORECASE)
_PAYMENT = re.compile(r"^([^\W\d][^\d€]*?)\s+" + _AMOUNT + r"$")
_CARD = re.compile(r"cart[aã]o\s+(cr[eé]dito|d[eé]bito)|multibanco|visa|mastercard|\bmb\b", re.IGNORECASE)
_CASH = re.compile(r"numer[aá]rio|dinheiro", re.IGNORECASE)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


class MailError(Exception):
    """The mailbox could not be read."""


class MailAuthError(MailError):
    """The IMAP login failed or its integration entry is gone; `key` is the exceptions.* translation."""

    def __init__(self, key: str, detail: str = "") -> None:
        super().__init__(detail or key)
        self.key = key


class Fetched(NamedTuple):
    messages: dict[bytes, bytes]
    in_window: set[bytes]
    uidvalidity: int | None


def scrub(text: str, limit: int = 200) -> str:
    """Error text safe for diagnostics: no email addresses, short."""
    return _EMAIL.sub("<email>", text)[:limit]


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
    items, payments = parse_lines(lines)
    return {
        "time": when,
        "total": total,
        "store": lines[0] if lines else None,
        "invoice": number.group(1) if number else None,
        "earned": _find(r"ACUMULOU NO SEU CARTAO\s*" + _AMOUNT, text),
        "balance": _find(r"SALDO NO CARTAO\s*" + _AMOUNT, text),
        "total_earned": _find(r"J[aá] ganhou com o cart[aã]o\s*" + _AMOUNT, text),
        "items": items,
        "payments": payments,
    }


def _qty(text: str) -> float | int:
    value = float(text.replace(",", "."))
    return int(value) if value.is_integer() else value


def parse_lines(lines: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Product lines (before "TOTAL A PAGAR") and payment lines (after it) of a receipt."""
    end = next((i for i, line in enumerate(lines) if re.match(r"TOTAL A PAGAR", line, re.IGNORECASE)), len(lines))
    items: list[dict[str, Any]] = []
    for line in lines[:end]:
        match = _ITEM.match(line)
        if match:
            name, price = match.group(2), amount(match.group(3))
            inline = _QTY_INLINE.match(name)
            item: dict[str, Any] = {"name": name, "price": price}
            if inline:
                item = {"name": inline.group(1), "price": price, "quantity": _qty(inline.group(2))}
            items.append(item)
        elif items and "quantity" not in items[-1] and (qty := _QTY_LINE.match(line)):
            items[-1]["quantity"] = _qty(qty.group(1))
    payments: list[dict[str, Any]] = []
    for line in lines[end + 1:]:
        if re.match(r"ACUMULOU|SALDO", line, re.IGNORECASE):
            break
        match = _PAYMENT.match(line)
        if match:
            method = match.group(1).strip()
            kind = "change" if re.match(r"troco", method, re.IGNORECASE) else (
                "card" if _CARD.search(method) else "cash" if _CASH.search(method) else "other")
            payments.append({"method": method, "amount": amount(match.group(2)), "kind": kind})
    return items, payments


def cap_items(items: list[dict[str, Any]] | None, limit: int = MAX_ITEMS) -> list[dict[str, Any]]:
    return list(items or [])[:limit]


def _filename_time(name: str | None) -> datetime | None:
    """Fatura_Cartao_Continente_20261222_1941.pdf -> 2026-12-22 19:41 Lisbon."""
    match = re.search(r"(\d{8})_(\d{4})", name or "")
    if not match:
        return None
    return datetime.strptime("".join(match.groups()), "%Y%m%d%H%M").replace(tzinfo=LISBON)


def parse_message(raw: bytes) -> dict[str, Any] | None:
    """The first PDF in an email, parsed; None when there is none or it isn't a receipt."""
    message = email.message_from_bytes(raw, policy=policy.default)
    for part in message.walk():
        name = part.get_filename()
        if part.get_content_type() != "application/pdf" and not (name or "").lower().endswith(".pdf"):
            continue
        from pypdf import PdfReader  # imported here so the parsing tests don't need it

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


def fetch_new_messages(server: str, port: int, username: str, password: str, since: date,
                       known: set[bytes], uidvalidity: int | None = None) -> Fetched:
    """Raw emails from Continente since `since` whose UIDs are not in `known`, the UIDs of every
    email in that window (to prune what fell out of it) and the folder's UIDVALIDITY. When
    `uidvalidity` is given and differs from the folder's, `known` is ignored (the UIDs mean
    something else now). Blocking."""
    try:
        with imaplib.IMAP4_SSL(server, port, timeout=30) as imap:
            try:
                imap.login(username, password)
            except imaplib.IMAP4.error as err:
                raise MailAuthError("imap_login_failed", str(err)) from err
            folder = _all_mail_folder(imap)
            imap.select(folder if folder.startswith('"') else f'"{folder}"', readonly=True)
            current = _uidvalidity(imap)
            if uidvalidity is not None and current is not None and current != uidvalidity:
                known = set()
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
            return Fetched(found, in_window, current)
    except (imaplib.IMAP4.error, OSError) as err:
        raise MailError(str(err)) from err


def _uidvalidity(imap: imaplib.IMAP4) -> int | None:
    _, values = imap.response("UIDVALIDITY")
    try:
        return int(values[0])
    except (TypeError, ValueError, IndexError):
        return None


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


def decode_store(data: dict[str, Any]) -> dict[str, Any]:
    """Store contents -> state. The 0.2 format was the bare {uid: receipt} dict; read it too."""
    if "receipts" not in data:
        data = {"receipts": data}
    return {
        "receipts": decode_receipts(data["receipts"]),
        "failures": {uid.encode(): n for uid, n in data.get("failures", {}).items()},
        "uidvalidity": data.get("uidvalidity"),
        "daily": dict(data.get("daily", {})),  # "YYYY-MM-DD" -> spend, for the statistics
        "installed": data.get("installed"),  # first-run date, for the "no receipts" check
    }


def encode_store(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "receipts": encode_receipts(state["receipts"]),
        "failures": {uid.decode(): n for uid, n in state["failures"].items()},
        "uidvalidity": state["uidvalidity"],
        "daily": state["daily"],
        "installed": state["installed"],
    }


def record_failure(receipts: dict[bytes, Any], failures: dict[bytes, int], uid: bytes,
                   max_retries: int = MAX_PARSE_RETRIES) -> bool:
    """Count a failed parse; the email is fetched again next refresh until `max_retries`, then it
    is stored as "not a receipt" for good. True when giving up."""
    failures[uid] = failures.get(uid, 0) + 1
    if failures[uid] >= max_retries:
        del failures[uid]
        receipts[uid] = None
        return True
    return False


def reset_for_uidvalidity(state: dict[str, Any], current: int | None) -> tuple[bool, set[str]]:
    """Forget the UID-keyed state when the folder's UIDVALIDITY changed. Returns (changed, invoice
    numbers already seen) so re-read receipts are not announced again."""
    old = state["uidvalidity"]
    changed = old is not None and current is not None and current != old
    seen: set[str] = set()
    if changed:
        seen = {r["invoice"] for r in state["receipts"].values() if r and r.get("invoice")}
        state["receipts"].clear()
        state["failures"].clear()
    if current is not None:
        state["uidvalidity"] = current
    return changed, seen


def prune(parsed: dict[bytes, Any], in_window: set[bytes]) -> bool:
    """Drop entries that fell out of the lookback window. True when something was dropped."""
    gone = [uid for uid in parsed if uid not in in_window]
    for uid in gone:
        del parsed[uid]
    return bool(gone)


def no_receipts_for(last_day: date | None, installed: date, today: date, days: int = 45) -> bool:
    """True when nothing arrived for more than `days` (counted from install if none ever did)."""
    return (today - (max(last_day, installed) if last_day else installed)).days > days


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
        "last": {k: last.get(k) for k in ("time", "store", "invoice", "earned")} if last else {},
        "last_receipt": last or {},
        "month": now.strftime("%Y-%m"),
        "month_start": datetime(now.year, now.month, 1, tzinfo=LISBON),
        "month_spent": round(sum(i["total"] for i in this_month), 2),
        "month_purchases": len(this_month),
    }
