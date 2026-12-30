# UBBC Bot test suite

About 5,700 tests, run with pytest. No test needs AWS, Telegram or the network.

## Running

```bash
python3 -m venv test_env && source test_env/bin/activate
pip install -r src/requirements.txt -r tests/requirements.txt

# All tests, in parallel (pytest.ini: -n auto --dist=loadscope)
AWS_DEFAULT_REGION=eu-north-1 AWS_ACCESS_KEY_ID=testing AWS_SECRET_ACCESS_KEY=testing pytest

# One file, in this process (easier to debug)
pytest tests/test_create_box_flow.py -n0

# With coverage; fails below `fail_under` in pyproject.toml (CI does this)
pytest --cov
```

`pytest.ini` puts `src`, `tests` and `scripts` on `sys.path`, so a test imports `from services.database import ...` and
`from tests.constants import ADMIN_ID` without any path code. The fake AWS variables only keep a forgotten mock off real
AWS. `python3 tests/run_tests.py` runs the same command; `deploy.sh` uses it before a production deploy.

## Layout

```
tests/
├── conftest.py          # fixtures: network guard, telegram_api, aws_credentials, dynamodb (moto)
├── constants.py         # shared values (ADMIN_ID), never copy them into a test
├── handler_classes.py   # the real handler classes behind the keys of the handlers dict
├── handlers/            # tests that follow src/handlers: admin/ (offer/, order/) and customer/
└── test_*.py            # everything else, named after the feature (test_credit_command.py, test_bin_*.py, ...)
```

## Fixtures (`conftest.py`)

| Fixture | What it does |
|---|---|
| `network_attempts` (autouse) | Refuses every connection to another host than localhost and fails the test that tried one, also when the code swallowed the error. A test of the guard itself clears the list. |
| `telegram_api` | Answers every Bot API call with success and records the calls (`method`, payload). |
| `dynamodb` | The DynamoDB tables of `template.yaml` in moto (`mock_aws`), with their indexes. Use it with `DynamoDBService()`. |
| `aws_credentials` | Fake credentials, set with `monkeypatch` so they are restored after the test. |

## How to write a test

1. **Call the real code.** Import the handler or service and assert on what it does: the message sent, the rows
   written, the status returned. A test that repeats the rule inline (`if offer.status == ...: offer.status = ...`) can
   not fail when `src/` breaks. Check that a new test fails when you break the behavior it covers.
2. **Database:** prefer the `dynamodb` fixture (moto) when the test is about what is stored. Otherwise use
   `create_autospec(DynamoDBService, instance=True)`, never a bare `Mock()`: a bare mock accepts a method that was
   renamed or removed, an autospec does not.
3. **Telegram:** replace the handler's `_send_message` with a `Mock` and assert on `call_args`, or use `telegram_api`.
4. **State and time:** change class attributes, environment variables and clocks with `monkeypatch`, never by
   assigning and restoring by hand. Do not call `time.sleep`; pass a fake clock (see `test_offer_cache.py`,
   `test_export_expiry.py`).
5. **No `print`, no `__main__` block, no `sys.path` edits.** Ruff enforces `print` and the pytest style rules (`PT`).
6. **Names say the behavior:** `test_a_second_confirm_changes_nothing`, not `test_confirm`.
7. **Access control and routing** are table driven: `test_command_dispatch.py` and `test_callback_dispatch.py` fail
   for a command or button that is not in the tables. Change those rows together with `COMMAND_ROUTES`.

## Static analysis of the tests

`scripts/static-analysis.sh` (and CI) runs `ruff check`, `ruff format --check` and `mypy src tests`. Without
`mypy_path`, mypy sees the imports from `src` as `Any` in the tests, so it checks the tests themselves, not their calls
into `src`.
