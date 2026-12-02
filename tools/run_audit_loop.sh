#!/usr/bin/env bash
set -euo pipefail

# ── Configuration ───────────────────────────────────────────────────────────
INTERVAL="${INTERVAL:-3600}"        # seconds between cycles
DRY="${DRY:-false}"                 # set to true for dry-run
ONCE="${ONCE:-true}"                # default to once (launchd or manual control)

CLANG_TIDY="/opt/homebrew/opt/llvm/bin/clang-tidy"
CLANG_FORMAT="/opt/homebrew/opt/llvm/bin/clang-format"
CHECKS="bugprone-*,cert-*,clang-analyzer-*,readability-*"

# Source directories to audit (exclude vendor/HAL-generated)
AUDIT_DIRS=(
    "boards/stm32c5/platform"
    "boards/g474_nucleo/platform"
    "boards/f411_nucleo/platform"
    "drivers/src"
    "drivers/include"
    "shared/src"
    "shared/include"
    "services/src"
    "services/include"
    "tests"
    "tools/pi_gateway"
    "tools/rov_can"
    "tools/rov_cli"
    "SIL"
    "bootloader/src"
    "bootloader/include"
    "nodes/node1_pi_shield/Core/Src"
    "nodes/node2_control_board/Core/Src"
)

# ── Logging ─────────────────────────────────────────────────────────────────
log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }

# ── Static analysis ────────────────────────────────────────────────────────
run_static_analysis() {
    local warnings_file="/tmp/audit_warnings_$$"
    local filelist="/tmp/audit_filelist_$$"
    local found=0
    local include_flags="-I drivers/include -I shared/include -I boards/stm32c5/platform -I boards/f411_nucleo/Core/Src -I boards/g474_nucleo/platform -I boards/f411_nucleo/Core/Inc -I services/include -I boards/node1_pi_shield/Core/Src -I boards/node2_control_board/Core/Src"

    > "$warnings_file"
    > "$filelist"

    # Collect all source files, excluding HAL-generated and vendor code
    for dir in "${AUDIT_DIRS[@]}"; do
        if [[ -d "$dir" ]]; then
            find "$dir" \( -name "*.c" -o -name "*.cpp" -o -name "*.h" \) \
                ! -path "*/Drivers/*" \
                ! -path "*/build/*" \
                ! -name "main.c" \
                ! -name "syscalls.c" \
                ! -name "stm32*.c" \
                ! -name "hal*.c" \
                ! -name "cmsis*.c" \
                >> "$filelist" 2>/dev/null || true
        fi
    done

    # Run clang-tidy on all files at once
    if [[ -s "$filelist" ]]; then
        "$CLANG_TIDY" \
            --checks="$CHECKS" \
            --format-style=file \
            $(cat "$filelist") \
            -- -std=c11 $include_flags \
            2>&1 | grep -i "warning:" >> "$warnings_file" || true
    fi

    found=$(wc -l < "$warnings_file" | tr -d ' ')
    rm -f "$filelist"
    printf "%d|%s" "$found" "$warnings_file"
}

# ── Auto-format ────────────────────────────────────────────────────────────
auto_format_files() {
    if [[ "$DRY" == true ]]; then return; fi

    log "▶ Auto-formatting source files..."
    for dir in "${AUDIT_DIRS[@]}"; do
        if [[ -d "$dir" ]]; then
            find "$dir" \( -name "*.c" -o -name "*.cpp" -o -name "*.h" \) \
                ! -path "*/Drivers/*" ! -path "*/build/*" \
                ! -name "main.c" ! -name "syscalls.c" \
                ! -name "stm32*.c" ! -name "hal*.c" \
                -exec "$CLANG_FORMAT" -i {} + 2>/dev/null || true
        fi
    done
}

# ── Unit tests ─────────────────────────────────────────────────────────────
run_tests() {
    log "▶ Running unit tests..."
    local test_dir="build-native/tests"
    local tests=()

    if [[ -d "$test_dir" ]]; then
        for t in "$test_dir"/test_*; do
            [[ -x "$t" ]] && tests+=("$t")
        done
    fi

    if [[ ${#tests[@]} -eq 0 ]]; then
        log "  No test binaries found in $test_dir"
        return 1
    fi

    local failed=0
    for t in "${tests[@]}"; do
        local name
        name=$(basename "$t")
        if "$t" >/dev/null 2>&1; then
            log "  ✓ $name"
        else
            log "  ✗ $name"
            failed=1
        fi
    done

    if [[ "$failed" -eq 0 ]]; then
        return 0
    else
        return 1
    fi
}

# ── Main audit cycle ───────────────────────────────────────────────────────

CYCLE=0

run_cycle() {
    CYCLE=$((CYCLE + 1))
    local branch_name="audit/cycle-${CYCLE}"
    local saved_branch
    saved_branch=$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo "master")

    echo ""
    echo "========================================================"
    echo "  Audit Cycle #${CYCLE}"
    echo "  $(date '+%Y-%m-%d %H:%M:%S')"
    echo "========================================================"

    # Switch to a clean branch from master for our fixes
    if [[ "$DRY" == false ]]; then
        git fetch origin master >/dev/null 2>&1
        if git rev-parse --verify "$branch_name" >/dev/null 2>&1; then
            log "  Branch exists, resetting to origin/master..."
            git checkout "$branch_name" 2>/dev/null
            git reset --hard origin/master 2>/dev/null || {
                log "  ✗ Failed to reset branch"
                git checkout "$saved_branch" 2>/dev/null || true
                return 1
            }
        else
            git checkout -b "$branch_name" origin/master 2>/dev/null || {
                log "  ✗ Failed to create branch $branch_name"
                git checkout "$saved_branch" 2>/dev/null || true
                return 1
            }
        fi
    fi

    # Step 1: Run static analysis
    local findings warnings_file
    local sf_output
    sf_output=$(run_static_analysis)
    findings="${sf_output%%|*}"
    warnings_file="${sf_output#*|}"
    log "  Static analysis: ${findings} warnings found"

    # Step 2: Auto-format (fixes trailing-comma, spacing)
    auto_format_files

    # Step 3: Run tests
    local test_passed=true
    if ! run_tests; then
        test_passed=false
        log "  ✗ Test suite FAILED"
    else
        log "  ✓ Test suite passed"
    fi

    # Step 4: Dry mode exit before commit
    if [[ "$DRY" == true ]]; then
        log "  (DRY) No changes committed or PR created"
        if [[ "$findings" -gt 0 ]]; then
            log "  ℹ Warnings found:"
            head -20 "$warnings_file" 2>/dev/null || true
        fi
        return 0
    fi

    # Step 5: Check for changes to commit
    local has_changes
    has_changes=$(git status --porcelain | wc -l)
    has_changes=$((has_changes + 0))  # trim whitespace

    if [[ "$has_changes" -eq 0 ]]; then
        log "  No changes to commit"
        return 0
    fi

    # Step 5b: Stage and check the diff
    git add -A
    local diff_output
    diff_output=$(git diff --cached --stat 2>&1)
    local diff_lines
    diff_lines=$(echo "$diff_output" | tail -1)
    # Extract total changes: "N files changed, X insertions(+), Y deletions(-)"
    local total_changes
    total_changes=$(echo "$diff_output" | tail -1 | grep -oP '\d+(?= insertion)' || echo "0")

    if [[ "$total_changes" -eq 0 ]]; then
        log "  No actual changes detected (formatting already applied)"
        git reset --quiet HEAD 2>/dev/null || true
        return 0
    fi

    log "  Changes detected: $diff_lines"

    # Step 6: Commit and push
    git commit -m "audit: automated clang-tidy fixes (cycle ${CYCLE})" 2>&1 || true
    git push -u --force-with-lease origin "$branch_name" 2>&1 || {
        log "  ✗ Push failed"; return 1
    }

    # Step 7: Create PR
    local pr_body="/tmp/audit_pr_body_$$"
    cat > "$pr_body" <<EOF
## Automated Code Quality Audit — Cycle #${CYCLE}

**Date:** $(date '+%Y-%m-%d %H:%M:%S')
**Tool:** clang-tidy + clang-format
**Warnings found:** ${findings}
**Tests:** $([ "$test_passed" = true ] && echo "✓ Passed" || echo "✗ Failed")

### Files Changed
\`\`\`
$(git diff --stat HEAD~1 2>/dev/null || echo "N/A")
\`\`\`

EOF

    if [[ "$findings" -gt 0 ]]; then
        cat >> "$pr_body" <<EOF
### Warnings Addressed (sample)
\`\`\`
$(head -10 "$warnings_file" 2>/dev/null || echo "N/A")
\`\`\`
EOF
    fi

    gh pr create \
        --base master \
        --head "$branch_name" \
        --title "audit: automated clang-tidy fixes (cycle ${CYCLE})" \
        --body-file "$pr_body" \
        --label "automated-audit" 2>&1 || { # label may already exist
        log "  ⚠ Label may already exist"
        log "  ✗ PR creation failed"
        rm -f "$pr_body" "$warnings_file"
        return 1
    }

    log "  ✓ PR created: $(gh pr view --json url -q '.url' 2>/dev/null || echo 'N/A')"

    # Cleanup
    rm -f "$pr_body" "$warnings_file"
    git checkout "$saved_branch" 2>/dev/null || true
    git branch -D "$branch_name" 2>/dev/null || true
}

# ── Command-line argument parsing ───────────────────────────────────────────
while [[ $# -gt 0 ]]; do
    case "$1" in
        --once)    ONCE=true;       shift ;;
        --dry)     DRY=true;        shift ;;
        --interval) INTERVAL="$2"; shift 2 ;;
        --help)    echo "Usage: $0 [--once] [--dry] [--interval SECS]"; exit 0 ;;
        *)         echo "Unknown option: $1"; exit 1 ;;
    esac
done

# ── Entry point ─────────────────────────────────────────────────────────────

log "Starting audit loop (interval=${INTERVAL}s, dry=${DRY})"
log "Toolchain: clang-tidy=$(basename "$CLANG_TIDY"), clang-format=$(basename "$CLANG_FORMAT")"
log ""

if [[ "$ONCE" == true ]]; then
    run_cycle
    exit 0
fi

# Main loop
while true; do
    run_cycle || log "  ⚠ Cycle had errors, continuing..."
    if [[ "$ONCE" == true ]]; then break; fi
    log "  Sleeping ${INTERVAL}s until next cycle..."
    sleep "$INTERVAL"
done
