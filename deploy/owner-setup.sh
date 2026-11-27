#!/bin/bash
# Clips Kitty Fire Kitty: save the owner passphrase and the WoopSocial API key on the
# server. docs/HOSTED-SETUP.md step 7, right after deploy/setup-lightsail.sh.
#
#   sudo bash deploy/owner-setup.sh
#
# Both are typed here, over SSH, and never shown: read -s, nothing echoed,
# nothing printed, nothing logged. They go into /etc/clips-kitty-fire-kitty.env (root
# only, 0600), which the engine's service reads at start. They are never in
# the repo. Run it again to change either one.
set -euo pipefail
set +x

ENV_FILE=/etc/clips-kitty-fire-kitty.env

fail() {
	printf '\nNothing was saved: %s\n' "$*" >&2
	exit 1
}

[ "$(id -u)" = 0 ] || fail "run it with sudo: sudo bash deploy/owner-setup.sh"
[ -f "$ENV_FILE" ] || fail "run deploy/setup-lightsail.sh first"

# A value is written inside single quotes, so it may not contain one, a
# backslash, a double quote or a line break.
plain_enough() {
	case "$1" in
	*"'"* | *'"'* | *'\'* | *$'\n'* | *$'\r'*) return 1 ;;
	esac
	return 0
}

echo "Nothing shows on screen while you type. That is normal."
echo

IFS= read -r -s -p "Make up a passphrase (at least 12 characters): " pass
echo
IFS= read -r -s -p "Type it again: " pass2
echo
[ "$pass" = "$pass2" ] || fail "the two passphrases were different"
unset pass2
[ "${#pass}" -ge 12 ] || fail "the passphrase needs at least 12 characters"
plain_enough "$pass" || fail "the passphrase can't contain quotes or backslashes"

IFS= read -r -s -p "Your WoopSocial API key: " key
echo
key="${key#"${key%%[![:space:]]*}"}"
key="${key%"${key##*[![:space:]]}"}"
[ -n "$key" ] || fail "the WoopSocial API key was empty"
[[ "$key" != *[[:space:]]* ]] || fail "the WoopSocial API key can't contain spaces"
plain_enough "$key" || fail "the WoopSocial API key can't contain quotes or backslashes"

# Write a new file beside the old one, keeping every other line, then swap.
umask 077
tmp="$(mktemp "$ENV_FILE.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
grep -v -E '^(CK_OWNER_PASSPHRASE|WOOPSOCIAL_API_KEY)=' "$ENV_FILE" >"$tmp" || true
printf "CK_OWNER_PASSPHRASE='%s'\n" "$pass" >>"$tmp"
printf "WOOPSOCIAL_API_KEY='%s'\n" "$key" >>"$tmp"
unset pass key
chown root:root "$tmp"
chmod 0600 "$tmp"
mv -f "$tmp" "$ENV_FILE"
trap - EXIT

systemctl restart clips-kitty-fire-kitty.service
echo
echo "Saved. The engine was restarted with them."
echo "Unlock posting on the web page with the Owner link at the bottom."
