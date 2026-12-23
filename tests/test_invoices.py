"""Offline checks of the receipt parsing, store and mailbox reading. Run: python -m pytest -q tests"""

from datetime import date, datetime
import imaplib
import json

import pytest

import invoices
from invoices import (
    LISBON, MailAuthError, MailError, _filename_time, amount, cap_items, decode_receipts, decode_store,
    encode_receipts, encode_store, fetch_new_messages, no_receipts_for, parse_invoice_text, parse_message,
    prune, record_failure, reset_for_uidvalidity, scrub, summarize,
)

# Text as a receipt PDF reads (card numbers left out). Items and payment lines other than the
# first item are made up to match the guessed layout.
RECEIPT = """CBD Torres Vedras Arenes
Continente Hipermercados
Fatura Simplificada Original
Nro:FS GRJ204/032158 22/12/2026 19:40 | NIF:PT000000000
IVA DESCRICAO VALOR
(C) MANTA ELETRICA 150X80CM 19,99
(A) LEITE MEIO GORDO 1L 6 X 0,79 4,74
(A) BANANA 1,06
0,532 kg x 1,99
(B) CAFE 2 x 3,50 7,00
(A) QUEIJO FATIADO 4,98
2 x 2,49
TOTAL A PAGAR 81,84
Cartao Credito 36,98
Numerario 50,00
Troco 5,14
ACUMULOU NO SEU CARTAO 5,00€
5,00€ - Disp. a partir de 23/12/2026
SALDO NO CARTAO 5,00€
Ja ganhou com o cartao 159,70€
"""


def test_fields():
    assert amount("1.234,50") == 1234.5 and amount("0,65") == 0.65
    r = parse_invoice_text(RECEIPT)
    assert r["total"] == 81.84 and r["balance"] == 5.0 and r["earned"] == 5.0
    assert r["total_earned"] == 159.7 and r["store"] == "CBD Torres Vedras Arenes"
    assert r["invoice"] == "FS GRJ204/032158"
    assert r["time"] == datetime(2026, 12, 22, 19, 40, tzinfo=LISBON)


def test_items_and_payments():
    r = parse_invoice_text(RECEIPT)
    assert r["items"][0] == {"name": "MANTA ELETRICA 150X80CM", "price": 19.99}
    assert r["items"][1] == {"name": "LEITE MEIO GORDO 1L", "price": 4.74, "quantity": 6}
    assert r["items"][2] == {"name": "BANANA", "price": 1.06, "quantity": 0.532}
    assert [i["name"] for i in r["items"]] == [
        "MANTA ELETRICA 150X80CM", "LEITE MEIO GORDO 1L", "BANANA", "CAFE", "QUEIJO FATIADO"]
    assert r["items"][3]["quantity"] == 2 and r["items"][4]["quantity"] == 2
    assert r["payments"] == [
        {"method": "Cartao Credito", "amount": 36.98, "kind": "card"},
        {"method": "Numerario", "amount": 50.0, "kind": "cash"},
        {"method": "Troco", "amount": 5.14, "kind": "change"},
    ]


def test_items_edge_cases():
    r = parse_invoice_text("TOTAL A PAGAR 1,00")
    assert r["items"] == [] and r["payments"] == []
    # a negative item (return/discount) keeps its sign; "Vale" is an other-kind payment
    r = parse_invoice_text("(A) DEVOLUCAO X -2,50\nTOTAL A PAGAR 0,00\nVale Desconto 1,00\nSALDO NO CARTAO 1,00")
    assert r["items"] == [{"name": "DEVOLUCAO X", "price": -2.5}]
    assert r["payments"] == [{"method": "Vale Desconto", "amount": 1.0, "kind": "other"}]
    assert len(cap_items([{}] * 80)) == 50 and cap_items(None) == []


def test_not_a_receipt_and_filename_time():
    assert parse_invoice_text("Caro Cliente, obrigado") is None
    fallback = _filename_time("Fatura_Cartao_Continente_20261214_1512.pdf")
    assert fallback == datetime(2026, 12, 14, 15, 12, tzinfo=LISBON)
    assert parse_invoice_text("TOTAL A PAGAR 1.002,10", fallback)["time"] == fallback
    assert parse_invoice_text("TOTAL A PAGAR 1.002,10")["total"] == 1002.1


def test_summarize():
    r = parse_invoice_text(RECEIPT)
    older = {"time": datetime(2026, 11, 27, 14, 7, tzinfo=LISBON), "total": 20.0, "balance": 2.5,
             "total_earned": 154.7, "store": "X", "invoice": "A", "earned": 0.5}
    s = summarize([r, older], datetime(2026, 12, 23, 10, 0, tzinfo=LISBON))
    assert s["balance"] == 5.0 and s["total_earned"] == 159.7 and s["last_total"] == 81.84
    assert s["month_spent"] == 81.84 and s["month_purchases"] == 1 and s["month"] == "2026-12"
    assert s["last"]["store"] == "CBD Torres Vedras Arenes"
    assert s["month_start"] == datetime(2026, 12, 1, tzinfo=LISBON)
    assert s["last_receipt"]["items"][0]["price"] == 19.99
    empty = summarize([], datetime(2026, 12, 23, tzinfo=LISBON))
    assert empty["balance"] is None and empty["last"] == {} and empty["last_receipt"] == {}
    assert empty["month_spent"] == 0


def test_store_round_trip_and_old_format():
    r = parse_invoice_text(RECEIPT)
    parsed = {b"7": r, b"8": None}
    stored = encode_receipts(parsed)
    assert json.loads(json.dumps(stored)) == stored and stored["7"]["time"].startswith("2026-12-22T19:40")
    assert decode_receipts(json.loads(json.dumps(stored))) == parsed
    # 0.2 stores were the bare {uid: receipt} dict; the new format wraps it
    old = decode_store(json.loads(json.dumps(stored)))
    assert old["receipts"] == parsed and old["failures"] == {} and old["uidvalidity"] is None
    new = {"receipts": parsed, "failures": {b"9": 2}, "uidvalidity": 55, "daily": {"2026-12-22": 81.84},
           "installed": "2026-12-23"}
    assert decode_store(json.loads(json.dumps(encode_store(new)))) == new
    assert decode_store({})["receipts"] == {}
    # a 0.2 receipt without items still summarizes
    legacy = {"time": r["time"], "total": 1.0}
    assert summarize([legacy], datetime(2026, 12, 23, tzinfo=LISBON))["last_receipt"] == legacy


def test_prune():
    parsed = {b"7": 1, b"8": None}
    assert prune(parsed, {b"7"}) and list(parsed) == [b"7"]
    assert not prune(parsed, {b"7", b"9"})


def test_retry_then_give_up():
    receipts, failures = {}, {}
    for _ in range(invoices.MAX_PARSE_RETRIES - 1):
        assert not record_failure(receipts, failures, b"3")
    assert failures == {b"3": 4} and b"3" not in receipts  # still fetched again next refresh
    assert record_failure(receipts, failures, b"3") and failures == {} and receipts == {b"3": None}


def test_uidvalidity_reset():
    r = parse_invoice_text(RECEIPT)
    state = {"receipts": {b"7": r, b"8": None}, "failures": {b"9": 1}, "uidvalidity": 10}
    assert reset_for_uidvalidity(state, 10) == (False, set()) and len(state["receipts"]) == 2
    changed, seen = reset_for_uidvalidity(state, 11)
    assert changed and seen == {"FS GRJ204/032158"}
    assert state == {"receipts": {}, "failures": {}, "uidvalidity": 11}
    first = {"receipts": {}, "failures": {}, "uidvalidity": None}  # first run: just remember it
    assert reset_for_uidvalidity(first, 5) == (False, set()) and first["uidvalidity"] == 5
    assert reset_for_uidvalidity(first, None) == (False, set()) and first["uidvalidity"] == 5


def test_no_receipts_for():
    today, installed = date(2026, 12, 23), date(2026, 1, 1)
    assert no_receipts_for(None, installed, today)
    assert not no_receipts_for(None, date(2026, 12, 1), today)  # new install: not yet
    assert not no_receipts_for(date(2026, 11, 10), installed, today)  # 43 days
    assert no_receipts_for(date(2026, 11, 7), installed, today)  # 46 days


def test_scrub():
    assert scrub("login failed for jane.doe+x@example.com now") == "login failed for <email> now"
    assert len(scrub("x" * 500)) == 200


def test_parse_message_without_pdf_and_bad_pdf():
    plain = b"From: noreply@cartaocontinente.pt\r\nSubject: hi\r\n\r\nhello\r\n"
    assert parse_message(plain) is None
    broken = (b"From: a\r\nMIME-Version: 1.0\r\nContent-Type: application/pdf; name=f.pdf\r\n"
              b"Content-Transfer-Encoding: 7bit\r\n\r\nnot a pdf\r\n")
    pytest.importorskip("pypdf")
    with pytest.raises(Exception):  # the caller counts this as a failure and retries
        parse_message(broken)


class FakeImap:
    login_error = None
    validity = b"42"

    def __init__(self, *args, **kwargs):
        self.fetched = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        if self.login_error:
            raise imaplib.IMAP4.error(self.login_error)

    def list(self):
        return "OK", []

    def select(self, folder, readonly=True):
        return "OK", [b"2"]

    def response(self, name):
        assert name == "UIDVALIDITY"
        return name, [self.validity]

    def uid(self, command, *args):
        if command == "SEARCH":
            return "OK", [b"1 2"]
        self.fetched.append(args[0])
        return "OK", [(b"x", b"raw" + args[0]), b")"]


def test_fetch_new_messages(monkeypatch):
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeImap)
    got = fetch_new_messages("h", 993, "u", "p", date(2026, 12, 1), {b"1"})
    assert got.messages == {b"2": b"raw2"} and got.in_window == {b"1", b"2"} and got.uidvalidity == 42
    # same UIDVALIDITY: known UIDs are skipped; changed: everything is read again
    assert fetch_new_messages("h", 993, "u", "p", date(2026, 12, 1), {b"1"}, 42).messages == {b"2": b"raw2"}
    again = fetch_new_messages("h", 993, "u", "p", date(2026, 12, 1), {b"1", b"2"}, 41)
    assert set(again.messages) == {b"1", b"2"} and again.uidvalidity == 42


def test_fetch_errors(monkeypatch):
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeImap)
    monkeypatch.setattr(FakeImap, "login_error", "[AUTHENTICATIONFAILED] Invalid credentials")
    with pytest.raises(MailAuthError) as err:
        fetch_new_messages("h", 993, "u", "p", date(2026, 12, 1), set())
    assert err.value.key == "imap_login_failed"

    def boom(*args, **kwargs):
        raise OSError("network down")

    monkeypatch.setattr(imaplib, "IMAP4_SSL", boom)
    with pytest.raises(MailError) as err2:
        fetch_new_messages("h", 993, "u", "p", date(2026, 12, 1), set())
    assert not isinstance(err2.value, MailAuthError)
