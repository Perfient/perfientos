# My Finance

My Finance is a personal finance app package for PerfientOS. It provides an at-a-glance monthly dashboard, income and expense tracking, spending by category, and per-category monthly budgets.

## Requirements

- PerfientOS with the App Hub enabled and a Python 3.12 app runtime.
- A signed-in PerfientOS user. Finance records are private to the authenticated user.

The app uses the PerfientOS in-process SDK (`core.sdk`) and its app-scoped SQLite database. It does not need an external service, API key, model, or additional Python package. Amounts are stored as integer cents to avoid floating-point arithmetic; the sample interface formats them as USD.

## Install

1. Keep `perfient.yaml` at the root of the app package.
2. In PerfientOS, install or import the `my-finance` app package and enable it.
3. Open **My Finance** from App Hub at `/apps/my-finance/`.

The API router is mounted at `/api/my-finance`. On first load it creates the app's tables in the managed database. No separate database setup or filesystem access is required.

## Use

- **Overview:** Review monthly income, expenses, net cash flow, budget remaining, category totals, and recent activity.
- **Transactions:** Add income or expenses with a category, date, and optional note. Delete entries from the selected month.
- **Budgets:** Set or update a monthly limit for a category. The app compares the limit with expenses in that category and month.
- Use the month selector to view another month's activity and budgets.

All data endpoints require an authenticated PerfientOS session. Database queries always scope records by the current username.

## API

- `GET /api/my-finance/summary?month=YYYY-MM`
- `GET /api/my-finance/transactions?month=YYYY-MM`
- `POST /api/my-finance/transactions`
- `DELETE /api/my-finance/transactions/{transaction_id}`
- `GET /api/my-finance/budgets?month=YYYY-MM`
- `PUT /api/my-finance/budgets/{category}?month=YYYY-MM`
- `DELETE /api/my-finance/budgets/{category}?month=YYYY-MM`

Transaction creation accepts `kind` (`income` or `expense`), a positive decimal `amount`, `category`, `occurred_on` in ISO date format, and optional `description`. Budget requests accept a positive decimal `amount`.

## Permissions and privacy

`permissions.yaml` declares an app data storage scope, but the backend does not directly read or write files; persistent records use the PerfientOS managed app database. Network access, model access, and platform tools are not requested. Every transaction and budget operation is authenticated and scoped to the current user.

## Package

From inside the `my-finance` directory, create an archive with `perfient.yaml` at the archive root:

- Windows PowerShell: `Compress-Archive -Path * -DestinationPath ..\my-finance.zip -Force`
- Linux/macOS: `zip -r ../my-finance.zip .`
- Python: `python -m zipfile -c ../my-finance.zip *`
