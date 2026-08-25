#!/bin/bash
# Setup self-hosted GitHub Actions runner for edge-bots (macOS ARM64)

set -e

REPO="goodwearrinfo-aryan/edge-bots"
RUNNER_DIR="$HOME/actions-runner"
RUNNER_VERSION="2.321.0"

# Detect OS and architecture
OS=$(uname -s)
ARCH=$(uname -m)

if [ "$OS" = "Darwin" ] && [ "$ARCH" = "arm64" ]; then
    RUNNER_OS="osx"
    RUNNER_ARCH="arm64"
elif [ "$OS" = "Linux" ] && [ "$ARCH" = "aarch64" ]; then
    RUNNER_OS="linux"
    RUNNER_ARCH="arm64"
elif [ "$OS" = "Linux" ] && [ "$ARCH" = "x86_64" ]; then
    RUNNER_OS="linux"
    RUNNER_ARCH="x64"
else
    echo "Unsupported platform: $OS $ARCH"
    exit 1
fi

echo "Setting up self-hosted GitHub Actions runner for $REPO ($RUNNER_OS-$RUNNER_ARCH)"

# Check if already configured
if [ -f "$RUNNER_DIR/.runner" ]; then
    echo "Runner already configured at $RUNNER_DIR"
    exit 0
fi

# Download runner
mkdir -p "$RUNNER_DIR"
cd "$RUNNER_DIR"

RUNNER_FILE="actions-runner-${RUNNER_OS}-${RUNNER_ARCH}-${RUNNER_VERSION}.tar.gz"

if [ ! -f "$RUNNER_FILE" ]; then
    echo "Downloading runner v${RUNNER_VERSION} (${RUNNER_OS}-${RUNNER_ARCH})..."
    curl -o "$RUNNER_FILE" -L \
      "https://github.com/actions/runner/releases/download/v${RUNNER_VERSION}/${RUNNER_FILE}"
fi

echo "Extracting runner..."
tar xzf "$RUNNER_FILE"

# Get registration token
echo "Getting registration token from GitHub..."
if [ -z "$GITHUB_TOKEN" ]; then
    echo "Error: GITHUB_TOKEN environment variable not set"
    echo "Run: export GITHUB_TOKEN=<your_token>"
    exit 1
fi

TOKEN_RESPONSE=$(curl -s -X POST \
  -H "Authorization: token $GITHUB_TOKEN" \
  -H "Accept: application/vnd.github.v3+json" \
  "https://api.github.com/repos/$REPO/actions/runners/registration-token")

RUNNER_TOKEN=$(echo "$TOKEN_RESPONSE" | python3 -c "import sys, json; print(json.load(sys.stdin)['token'])")

if [ -z "$RUNNER_TOKEN" ] || [ "$RUNNER_TOKEN" = "null" ]; then
    echo "Failed to get runner token"
    echo "Response: $TOKEN_RESPONSE"
    exit 1
fi

# Configure runner
echo "Configuring runner..."
./config.sh --url "https://github.com/$REPO" --token "$RUNNER_TOKEN" --name "$(hostname)-edge-bots" --labels "self-hosted,edge-bots" --work "_work" --unattended

# Install as service (optional, requires sudo)
echo ""
echo "Runner configured successfully!"
echo ""
echo "To run the runner:"
echo "  cd $RUNNER_DIR"
echo "  ./run.sh"
echo ""
echo "To install as a service (requires sudo):"
echo "  sudo ./svc.sh install"
echo "  sudo ./svc.sh start"
echo ""
echo "Runner will use your local machine's resources (unlimited minutes)"
