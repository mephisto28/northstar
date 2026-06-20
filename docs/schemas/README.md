# Demo schemas (MVP)

These are the dataset schemas registered at boot for the OFI walkthrough. They
mirror the ones referenced from `docs/exec-plans/001_mvp.md` and are loaded by
`apps/_bootstrap.py`.

| Namespace                       | Source   | Fields                                                       |
|---------------------------------|----------|--------------------------------------------------------------|
| `stock.1m.quotation`            | raw      | `open, high, low, close, volume, amount, bid1, ask1`         |
| `stock.1d.quotation`            | raw      | `open, high, low, close, volume, amount`                     |
| `stock.1d.ofi_impact`           | derived  | `expected, realized`                                         |
| `stock.1m.ofi_gap`              | factor   | `value`                                                      |
| `stock.1d.ofi_gap_summary`      | evaluation | `ic_pearson, ic_spearman, coverage, n_obs, return_horizon_1` |
