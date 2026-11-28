#!/usr/bin/env bash
# Start one disposable GitLab and run both Nix clients on the host.
set -euo pipefail

suite=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
port=${COREFREF_TEST_GITLAB_PORT:-18081}
compose=(docker compose --project-name "coreref-test-$$" -f "$suite/compose.yml")
cleanup() {
    "${compose[@]}" down --volumes --remove-orphans
}
trap cleanup EXIT
"${compose[@]}" up -d --wait --wait-timeout 300 gitlab

admin_token=$("${compose[@]}" exec -T gitlab gitlab-rails runner '
  user = User.find_by!(username: "root")
  token = user.personal_access_tokens.create!(
    name: "coreref-test", scopes: [:api], expires_at: 1.day.from_now.to_date
  )
  puts token.token
')

api() {
    local path=$1
    shift
    curl --fail-with-body --silent --show-error --request POST \
        --header "PRIVATE-TOKEN: $admin_token" "$@" "http://127.0.0.1:$port/api/v4/$path"
}

create_user() {
    local username=$1
    local password
    password=$(od -An -tx1 -N24 /dev/urandom | tr -d '[:space:]')
    api users --data "username=$username" --data "name=$username" \
        --data "email=$username@example.invalid" --data "password=$password" \
        --data 'skip_confirmation=true' | jq -er .id
}

publisher=$(create_user publisher)
consumer=$(create_user consumer)
repository=$(api "projects/user/$publisher" --data 'name=coreref' \
    --data 'visibility=private' | jq -er .id)
api "projects/$repository/members" --data "user_id=$consumer" --data 'access_level=20' >/dev/null

export COREFREF_TEST_PUBLISH_TOKEN COREFREF_TEST_CONSUME_TOKEN
COREFREF_TEST_PUBLISH_TOKEN=$(api "users/$publisher/personal_access_tokens" \
    --data 'name=publisher' --data 'scopes[]=write_repository' | jq -er .token)
COREFREF_TEST_CONSUME_TOKEN=$(api "users/$consumer/personal_access_tokens" \
    --data 'name=consumer' --data 'scopes[]=read_repository' | jq -er .token)
unset admin_token

export GIT_TERMINAL_PROMPT=0 GIT_CONFIG_COUNT=3
export GIT_CONFIG_KEY_0=credential.helper GIT_CONFIG_VALUE_0=
export GIT_CONFIG_KEY_1="credential.http://publisher@127.0.0.1:$port.helper"
export GIT_CONFIG_VALUE_1='!f() { if [ "$1" = get ]; then printf "password=%s\n" "$COREFREF_TEST_PUBLISH_TOKEN"; fi; }; f'
export GIT_CONFIG_KEY_2="credential.http://consumer@127.0.0.1:$port.helper"
export GIT_CONFIG_VALUE_2='!f() { if [ "$1" = get ]; then printf "password=%s\n" "$COREFREF_TEST_CONSUME_TOKEN"; fi; }; f'
export COREFREF_TEST_GITLAB_WRITE_URL="http://publisher@127.0.0.1:$port/publisher/coreref.git"
export COREFREF_TEST_GITLAB_READ_URL="http://consumer@127.0.0.1:$port/publisher/coreref.git"
bash "$suite/cache.sh"
