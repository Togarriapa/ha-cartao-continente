# Cartão Continente for Home Assistant

[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20me%20a%20coffee-togarriapa-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/togarriapa)

Unofficial custom integration that shows your [Cartão Continente](https://www.cartaocontinente.pt) balance and purchases in Home Assistant. It reads the **e-invoice emails** Continente sends after each purchase (turn on *Fatura Eletrónica* in your account), because the website's login is protected by reCAPTCHA.

| Sensor | What it shows |
|---|---|
| Card balance | "Saldo no cartão" from the newest receipt, with the time it was read |
| Earned with the card | "Já ganhou com o cartão" (all-time) |
| Last purchase | Total paid, with the store, invoice number and what the card earned |
| Last purchase time | When the last purchase was made |
| Spent this month | Sum of this month's receipts, with the count |

It also adds a **Receipt** event (type `new_receipt`) that fires once for each receipt read for the first time, with `store`, `total`, `earned` (points), `balance` and `date`. Receipts are remembered across restarts (in Home Assistant's `.storage`), so a restart does not re-read the mail or re-fire old receipts. Receipts that arrive while Home Assistant is down fire on the next start; a brand-new install does not fire for the mail it finds on its first read.

It checks the mailbox every 30 minutes and only reads emails from `noreply@cartaocontinente.pt` from the last two months. Emails stay unread.

## Install

1. Set up Home Assistant's **IMAP** integration for the mailbox that receives the e-invoices (for Gmail: `imap.gmail.com` and an app password).
2. **HACS:** add `https://github.com/Togarriapa/ha-cartao-continente` as a custom repository (type *Integration*), install **Cartão Continente**, restart. **By hand:** copy `custom_components/cartao_continente` into `config/custom_components/` and restart.
3. *Settings → Devices & services → Add integration → Cartão Continente*, and pick that mailbox.

The integration reuses the IMAP entry's login, so the password is not stored twice.

## Limits

- The balance only updates when you shop: it is the value printed on your latest receipt, not a live reading.
- The values come from the receipt text (format seen in 2026-12). If Continente changes the receipt layout, sensors may go empty; turn on debug logging for `custom_components.cartao_continente` to see which emails were skipped.
- Purchases paid without the card (no e-invoice) are not counted.

## Test

```
python tests/test_invoices.py
```

Checks the receipt parsing offline (no dependencies).

## Support

If this integration saves you time, you can [buy me a coffee](https://buymeacoffee.com/togarriapa). Thank you!

## License

MIT, see [LICENSE](LICENSE).
