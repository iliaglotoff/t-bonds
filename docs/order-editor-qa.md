# Guided order editor — QA 2026-11-19

Branch: `codex/fix-chat-trade-intents`. App: T-Bonds QA, 1.0.0 (13), simulator TEDR iPhone 17 Pro Max. Backend: isolated `bond-agent-qa-rebalance`; production was not changed.

The editor selects a bond by name/ISIN. The backend resolves the exchange identifier and lot size, reads ask/bid according to the side and broker available lots. Orders remain limit/day with an explicit price in percent of nominal. Missing quotes/limits remain unknown. Quantity starts at one lot; the customer can edit it, use +/- or select the entire available sale quantity. The editor shows an indicative amount including accrued interest and excluding commission. Preparing an order opens a modal review and uses the existing estimate/confirmation API.

Verified in the simulator:

- Name search `ОФЗ 26241` returned the correct name and ISIN; no identifier entry.
- Buy quote auto-filled from asks; +/- updated pieces and indicative amount immediately.
- Preparing one lot opened the review modal over the screen; broker calculation completed and enabled the buy confirmation button.
- The final confirmation sheet opened with the same issue, quantity and limit. It was dismissed; the draft was then cancelled. No purchase was submitted.
- Switching to sale fetched the bid and one available lot from the QA account.
- Increasing sale quantity to two disabled preparation and showed the one-lot availability. “Все: 1” restored the allowed quantity.
- Entering a custom sale limit of 78 retained exactly 78 in the modal proposal.
- Review of sale and cancellation were checked without submitting a sale.

Automated validation: 625 backend tests passed; 53 native tests passed and one Keychain test was skipped. Schema comparison preserves all previous 55 v1 operations and adds two read-only operations; shared server/native examples cover both new operations and missing quotes. Simulator Debug build succeeded. API routes and auth failures, account ownership, side-specific quotes, lot size, missing data and invalid instrument metadata are covered by tests.
