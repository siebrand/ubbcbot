# UBBC Bot Scripts

This directory contains utility scripts for analyzing and managing the UBBC Bot data.

## picklist_labels.py

Delivery labels (50x25 mm, one PDF page per label, all text 7 pt bold) from a pick list of the order export: the
bottles first (per offer and customer, a part per bottle, up to 3 parts side by side on a label), then the cans per
customer and size (a part per box of 12 or holder of 4 or 2, the parts of one customer side by side). Customers and
offers get short names that are unique within the pick list. The rules are in
[docs/picklist-labels.md](../docs/picklist-labels.md).

```bash
test_env/bin/python scripts/picklist_labels.py ~/Downloads/orders_prod_active_….csv --list-names
```

It runs in `test_env`: its dependency (reportlab, for the PDF) is in `tests/requirements.txt`, so Dependabot keeps it
up to date and `scripts/sync-venv.sh` installs it. The PDF is written next to the pick list, never in the repository
(it has customer names). Printing (`--print`) is switched off until `PRINTING_ENABLED` is set in the script.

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