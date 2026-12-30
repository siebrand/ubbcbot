# UBBC Bot Scripts

This directory contains utility scripts for analyzing and managing the UBBC Bot data.

## picklist_labels.py

Delivery labels (50x25 mm, all text 7 pt bold) from the pick list that `/erl` exports: the bottles first (a part per
bottle, up to 3 parts side by side on a label), then the cans per size and customer (a part per box of 12, full
holder of 4 or 2, or single can). Customers and offers get short names that are unique within the pick list. The
rules are in [docs/picklist-labels.md](../docs/picklist-labels.md).

```bash
# Only the PDF, next to the pick list
test_env/bin/python scripts/picklist_labels.py ~/Downloads/orders_prod_ready_for_labeling_….csv

# Print over Bluetooth (the MUNBYN label printer, from the Mac, no cable)
test_env/bin/python scripts/picklist_labels.py ~/Downloads/orders_prod_ready_for_labeling_….csv --print bluetooth

# Print over USB (the printer queue Munbyn_Printer_0)
test_env/bin/python scripts/picklist_labels.py ~/Downloads/orders_prod_ready_for_labeling_….csv --print

# Test print: the first label of every layout (at most 10), over Bluetooth
test_env/bin/python scripts/picklist_labels.py ~/Downloads/orders_prod_ready_for_labeling_….csv --sample --print bluetooth
```

`--list-names` adds the name per offer on the labels to the summary. With `--sample` only the test labels go in the
PDF (`…_etiketten_proefdruk.pdf`) and to the printer.

Bluetooth: the printer (`ITPP941BT-…-LE`) is a Bluetooth LE device, which macOS cannot add as a printer. The script
finds it by that name, connects, and sends every label as a 400 x 200 dot bitmap in TSPL, the printer's language;
it does not need to be paired. The printer must be on and not connected to another device (a phone with the MUNBYN
app, for example). The first time macOS asks whether the terminal (or the IDE) may use Bluetooth: allow it. Ten
labels take about 20 seconds. Needs Arial Narrow Bold (the layout is measured with it); without it the script stops
before printing. The labels are sent one at a time. If the connection drops, the script says how many were sent and
which `--from N` continues with the next one; the PDF always has all labels. `--from N` also works over USB
(`--print`), where success only means the job is in the printer queue.

It runs in `test_env`: its dependencies (reportlab for the PDF, bleak for Bluetooth, only on macOS) are in
`tests/requirements.txt`, so Dependabot keeps them up to date and `scripts/sync-venv.sh` installs them. The PDF is
written next to the pick list, never in the repository (it has customer names). `PRINTING_ENABLED = False` in the
script switches printing off.

## rename_supplier.py

Renames a supplier and every offer that points to it. Offers refer to their supplier by its short name
(`supplier_name`), so `/update_supplier_name` alone leaves the offers of the old name without a supplier.

```bash
python3 scripts/rename_supplier.py prod HS BTC --full-name "Beer Trading Company" \
    --contact info@beertradingcompany.nl
```

It lists the changes and asks for `yes` (`--yes` skips that). It refuses when the old name does not match exactly one
supplier or the new name is taken. The offers are renamed first and the supplier last, each only while it still has
the old name, so a run that stopped halfway can be run again.

## group_customer_analysis.py

Analyzes the differences between registered customers and members of the default Telegram group.

### Usage

```bash
# Analyze test environment (default)
python3 scripts/group_customer_analysis.py

# Analyze production environment
python3 scripts/group_customer_analysis.py --env prod
```

### What it does

**A) Lists customers not in the default group**
- Shows registered customers who are not visible as group members
- Includes customer details: name, username, status, registration date

**B) Lists group members not registered as customers**
- Shows group administrators who haven't registered with the bot
- Limited to administrators due to Telegram API privacy restrictions

### Setup

```bash
# Activate virtual environment
source test_env/bin/activate

# Install dependencies (the scripts use the same packages as the bot)
pip install -r src/requirements.txt
```

### Requirements

- AWS CLI configured with appropriate permissions
- Access to Parameter Store for bot tokens
- DynamoDB read permissions for customer tables

### Limitations

- Telegram Bot API only provides access to:
  - Group administrators
  - Users who have interacted with the bot
- Regular group members are not accessible via API for privacy reasons
- For complete analysis, manual group inspection would be needed

### Output

The script provides:
- Count of registered customers
- Count of accessible group members
- Detailed lists of mismatches
- Summary statistics
- Explanation of API limitations