"""Offline checks of the receipt parsing. Run: python tests/test_invoices.py"""

from datetime import datetime
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "cartao_continente"))
from invoices import LISBON, _filename_time, amount, parse_invoice_text, summarize  # noqa: E402

# Text as a receipt PDF reads (items trimmed, card numbers left out).
RECEIPT = """CBD Torres Vedras Arenes
Continente Hipermercados
Fatura Simplificada Original
Nro:FS GRJ204/032158 22/12/2026 19:40 | NIF:PT000000000
IVA DESCRICAO VALOR
(C) MANTA ELETRICA 150X80CM 19,99
TOTAL A PAGAR 81,84
Cartao Credito 36,98
ACUMULOU NO SEU CARTAO 5,00€
5,00€ - Disp. a partir de 23/12/2026
SALDO NO CARTAO 5,00€
Ja ganhou com o cartao 159,70€
"""

assert amount("1.234,50") == 1234.5 and amount("0,65") == 0.65

r = parse_invoice_text(RECEIPT)
assert r["total"] == 81.84 and r["balance"] == 5.0 and r["earned"] == 5.0
assert r["total_earned"] == 159.7 and r["store"] == "CBD Torres Vedras Arenes"
assert r["invoice"] == "FS GRJ204/032158"
assert r["time"] == datetime(2026, 12, 22, 19, 40, tzinfo=LISBON)

# No total -> not a receipt; no "Nro:" line -> time from the PDF's file name.
assert parse_invoice_text("Caro Cliente, obrigado") is None
fallback = _filename_time("Fatura_Cartao_Continente_20261214_1512.pdf")
assert fallback == datetime(2026, 12, 14, 15, 12, tzinfo=LISBON)
assert parse_invoice_text("TOTAL A PAGAR 1.002,10", fallback)["time"] == fallback
assert parse_invoice_text("TOTAL A PAGAR 1.002,10")["total"] == 1002.1

older = {"time": datetime(2026, 11, 27, 14, 7, tzinfo=LISBON), "total": 20.0, "balance": 2.5,
         "total_earned": 154.7, "store": "X", "invoice": "A", "earned": 0.5}
s = summarize([r, older], datetime(2026, 12, 23, 10, 0, tzinfo=LISBON))
assert s["balance"] == 5.0 and s["total_earned"] == 159.7 and s["last_total"] == 81.84
assert s["month_spent"] == 81.84 and s["month_purchases"] == 1 and s["month"] == "2026-12"
assert s["last"]["store"] == "CBD Torres Vedras Arenes"

empty = summarize([], datetime(2026, 12, 23, tzinfo=LISBON))
assert empty["balance"] is None and empty["last"] == {} and empty["month_spent"] == 0

print("ok")
