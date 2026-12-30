#!/bin/bash

# UBBC Bot Deployment Script
set -e

# Disable SAM telemetry
export SAM_CLI_TELEMETRY=0

ENVIRONMENT=${1:-test}

if [ "$ENVIRONMENT" != "test" ] && [ "$ENVIRONMENT" != "prod" ]; then
    echo "Usage: $0 <environment>"
    echo "Environment: test or prod"
    exit 1
fi

echo "🚀 Deploying UBBC Bot to $ENVIRONMENT environment..."

# Production: run the tests first. Other environments deploy without them.
if [ "$ENVIRONMENT" = "prod" ]; then
    echo "🧪 Running test suite..."
    if [ ! -d "test_env" ]; then
        echo "Creating test virtual environment..."
        python3 -m venv test_env
    fi
    source test_env/bin/activate
    # Install/update src and test requirements to the pinned versions (no-op when current).
    if ! scripts/sync-venv.sh; then
        echo "❌ Could not install dependencies. Deployment aborted."
        deactivate
        exit 1
    fi

    # Set PYTHONPATH for imports
    export PYTHONPATH="$(pwd)/src:$PYTHONPATH"

    # Run complete test suite
    echo "Running test suite (parallel)..."
    if ! python tests/run_tests.py; then
        echo "❌ Tests failed! Deployment aborted."
        deactivate
        exit 1
    fi

    deactivate
    echo "✅ All tests passed!"
    echo ""
else
    echo "⏭️  Skipping tests for $ENVIRONMENT"
    echo ""
fi

# Verify token exists in Parameter Store
echo "🔍 Checking for bot token in Parameter Store..."
if ! aws ssm get-parameter --name "/ubbc-bot/$ENVIRONMENT/telegram-bot-token" --with-decryption >/dev/null 2>&1; then
    echo "❌ Bot token not found in Parameter Store: /ubbc-bot/$ENVIRONMENT/telegram-bot-token"
    echo "Please store the token first:"
    echo "aws ssm put-parameter --name \"/ubbc-bot/$ENVIRONMENT/telegram-bot-token\" --value \"YOUR_BOT_TOKEN\" --type \"SecureString\""
    exit 1
fi

# Ensure webhook secret exists (Telegram sends it in X-Telegram-Bot-Api-Secret-Token; the Lambda rejects requests without it)
WEBHOOK_SECRET_PARAM="/ubbc-bot/$ENVIRONMENT/telegram-webhook-secret"
if ! aws ssm get-parameter --name "$WEBHOOK_SECRET_PARAM" --with-decryption >/dev/null 2>&1; then
    echo "🔐 Generating webhook secret in Parameter Store: $WEBHOOK_SECRET_PARAM"
    aws ssm put-parameter \
        --name "$WEBHOOK_SECRET_PARAM" \
        --value "$(openssl rand -hex 32)" \
        --type "SecureString" >/dev/null
fi

# Build and deploy
echo "📦 Building SAM application..."
sam build

echo "🚀 Deploying to $ENVIRONMENT..."
sam deploy \
    --config-env $ENVIRONMENT \
    --resolve-s3 \
    --capabilities CAPABILITY_IAM \
    --no-confirm-changeset

# Get webhook URL and token for final setup
WEBHOOK_URL=$(aws cloudformation describe-stacks \
    --stack-name "ubbc-bot-$ENVIRONMENT" \
    --query 'Stacks[0].Outputs[?OutputKey==`WebhookUrl`].OutputValue' \
    --output text)

TELEGRAM_TOKEN=$(aws ssm get-parameter \
    --name "/ubbc-bot/$ENVIRONMENT/telegram-bot-token" \
    --with-decryption \
    --query 'Parameter.Value' \
    --output text)

WEBHOOK_SECRET=$(aws ssm get-parameter \
    --name "$WEBHOOK_SECRET_PARAM" \
    --with-decryption \
    --query 'Parameter.Value' \
    --output text)

echo "✅ Deployment complete!"
echo "📡 Webhook URL: $WEBHOOK_URL"
echo ""
echo "🔗 Setting Telegram webhook..."
SET_WEBHOOK_RESPONSE=$(curl -s -X POST --max-time 20 "https://api.telegram.org/bot$TELEGRAM_TOKEN/setWebhook" \
     -d "url=$WEBHOOK_URL" \
     -d "secret_token=$WEBHOOK_SECRET")
echo "$SET_WEBHOOK_RESPONSE" | jq .
if [ "$(echo "$SET_WEBHOOK_RESPONSE" | jq -r .ok)" != "true" ]; then
    echo "❌ setWebhook failed. The bot rejects updates without the secret token, so it is unreachable until this succeeds."
    exit 1
fi

echo ""
echo "🤖 Setting up bot commands..."
./setup-commands.sh $ENVIRONMENT

echo ""
echo "✅ Setup complete! Next steps:"
echo "1. Test with /start command in Telegram"
echo "2. Verify webhook status: curl \"https://api.telegram.org/bot$TELEGRAM_TOKEN/getWebhookInfo\""
echo "3. Run tests locally: source test_env/bin/activate && export PYTHONPATH=\$(pwd)/src:\$PYTHONPATH && python -m unittest discover -s tests/handlers/admin -p 'test_*.py' -v && python tests/run_tests.py && python -m pytest tests/test_customer_orders.py tests/test_mark_paid_pagination.py -v"
echo ""
echo "🕐 Deployment completed at: $(date)"