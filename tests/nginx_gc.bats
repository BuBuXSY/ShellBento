#!/usr/bin/env bats

setup() {
    REPO_ROOT="$(cd "$(dirname "$BATS_TEST_FILENAME")/.." && pwd -P)"
}

@test "Nginx cleanup fixture tests retain safe history and refuse unsafe artifacts" {
    run python3 -B "$REPO_ROOT/tests/nginx_gc_test.py"
    [ "$status" -eq 0 ]
}

@test "Nginx cleanup help never inventories files and is registered in Linux toolbox" {
    run "$REPO_ROOT/nginx_build_gc.sh" --help
    [ "$status" -eq 0 ]
    [[ "$output" == *"--apply"* ]]
    if [[ "$(uname -s)" == Linux && "$(uname -r)" != *Microsoft* && ! -f /etc/openwrt_release ]]; then
        run "$REPO_ROOT/shell_tools.sh" --run nginx_build_gc.sh -- --help
        [ "$status" -eq 0 ]
        [[ "$output" == *"--plan"* ]]
    fi
}
