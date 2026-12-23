# Cartão Continente for Home Assistant

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Togarriapa/ha-cartao-continente/main/custom_components/cartao_continente/brand/dark_logo.png">
  <img src="https://raw.githubusercontent.com/Togarriapa/ha-cartao-continente/main/custom_components/cartao_continente/brand/logo.png" alt="Cartão Continente logo" height="96">
</picture>

[![Add to my Home Assistant](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Togarriapa&repository=ha-cartao-continente&category=integration)

[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20me%20a%20coffee-togarriapa-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/togarriapa)

Unofficial custom integration that shows your [Cartão Continente](https://www.cartaocontinente.pt) balance and purchases in Home Assistant. It reads the **e-invoice emails** Continente sends after each purchase (turn on *Fatura Eletrónica* in your account), because the website no longer shows account data and its login is protected by reCAPTCHA. Nothing here logs in to Continente.

| Sensor | What it shows |
|---|---|
| Card balance | "Saldo no cartão" from the newest receipt, with the time it was read (EUR, `measurement`) |
| Earned with the card | "Já ganhou com o cartão" (all-time, `total_increasing`) |
| Last purchase | Total paid, with the store, invoice number and what the card earned |
| Last purchase time | When the last purchase was made |
| Spent this month | Sum of this month's receipts, with the count (`total`, resets at the start of each month) |
| Last receipt | Number of product lines on the newest receipt; attributes `store`, `time`, `total`, `items` (name, price, quantity when printed; at most 50, `items_total` has the real count) and `payments` (method, amount, `kind`: card, cash, other or change). `items` and `payments` are kept out of the recorder history |

It also adds a **Receipt** event (type `new_receipt`) that fires once for each receipt read for the first time, with `store`, `total`, `earned` (points), `balance`, `date`, `items` and `payments`. Receipts are remembered across restarts (in Home Assistant's `.storage`), so a restart does not re-read the mail or re-fire old receipts. Receipts that arrive while Home Assistant is down fire on the next start; a brand-new install does not fire for the mail it finds on its first read.

```yaml
automation:
  - alias: Continente receipt over 50 EUR
    triggers:
      - trigger: state
        entity_id: event.cartao_continente_receipt
    conditions:
      - "{{ trigger.to_state.attributes.total | default(0) | float > 50 }}"
    actions:
      - action: notify.notify
        data:
          message: >-
            {{ trigger.to_state.attributes.store }}: {{ trigger.to_state.attributes.total }} EUR,
            {{ trigger.to_state.attributes.items | default([]) | length }} items
```

### Spending statistic

Each receipt's total is added to the long-term statistic `cartao_continente:spend_<config entry id, lower case>` (EUR, cumulative sum, one point per day). It is rebuilt from the days the integration has seen and imported again whenever they change, so it is safe to repeat; use it in the Statistics graph card or the Energy-style "sum" views. Days older than the lookback window that were seen earlier are kept.

### Repairs

- **No receipt for 45 days**: check that *Fatura Eletrónica* is still on and that the e-invoices still go to the mailbox this integration reads. It clears itself when a receipt arrives.
- **IMAP mailbox not loaded**: the IMAP entry this integration reads is disabled or failing.
- If the IMAP login is refused or its entry was removed, Home Assistant starts a reauthentication: the login is kept by the IMAP integration, so fix it there and then confirm (or pick another mailbox, also under *Reconfigure*).

### Options

*Configure* sets how many days back to read (default 62) and how often to check the mailbox (default 30 minutes). If the IMAP folder's `UIDVALIDITY` changes (the server renumbered the mail), the saved mail positions are dropped and the lookback window is read again; receipts already announced are not fired again.

If a receipt's PDF cannot be read it is retried on the next refreshes (up to 5 times) before being skipped.

Diagnostics (counts, last error, number of emails seen) leave out card numbers, NIF and email addresses.

It reads only emails from `noreply@cartaocontinente.pt` within the lookback window. Emails stay unread.

## Install

1. Set up Home Assistant's **IMAP** integration for the mailbox that receives the e-invoices (for Gmail: `imap.gmail.com` and an app password).
2. **HACS:** click **Add to my Home Assistant** above (or add `https://github.com/Togarriapa/ha-cartao-continente` as a custom repository, type *Integration*), install **Cartão Continente**, restart. **By hand:** copy `custom_components/cartao_continente` into `config/custom_components/` and restart.
3. *Settings → Devices & services → Add integration → Cartão Continente*, and pick that mailbox.

The integration reuses the IMAP entry's login, so the password is not stored twice.

## Limits

- The balance only updates when you shop: it is the value printed on your latest receipt, not a live reading.
- The values come from the receipt text (format seen in 2026-12). If Continente changes the receipt layout, sensors may go empty; turn on debug logging for `custom_components.cartao_continente` to see which emails were skipped.
- Purchases paid without the card (no e-invoice) are not counted.
- Product and payment lines are read from the receipt text with a pattern guessed from a few samples; unusual lines (multi-line product names, discount lines) may be missed. Turn on debug logging to investigate.
- Upgrading from 0.2: the balance sensor loses its "monetary" device class (it is now a plain EUR measurement) and "Earned with the card" too (it is now a cumulative total); entity ids and history are kept. The store file is rewritten in a new layout that 0.2 cannot read back.

## Test

```
pip install pypdf pytest
python -m pytest -q tests
```

Checks the receipt parsing, store, mailbox reading (mocked) and statistics offline.

## Support

If this integration saves you time, you can [buy me a coffee](https://buymeacoffee.com/togarriapa). Thank you!

## License

MIT, see [LICENSE](LICENSE).
