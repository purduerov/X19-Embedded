#!/bin/bash
# Wrapper script for launchd to run one audit cycle.
# launchd handles scheduling via StartInterval.

set -euo pipefail

export PATH="/opt/homebrew/opt/llvm/bin:/opt/homebrew/bin:$PATH"

cd /Users/aman/Documents/rov/X19-Embedded

# Run exactly one audit cycle and exit
exec python3 ./tools/run_audit.py --once 2>&1
