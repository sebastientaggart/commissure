#!/bin/sh
# Release core (AGENTS.md Section 4). Needs git (with commit signing), uv, and gh.
#
#   scripts/release.sh X.Y.Z   On dev: bump the version, turn "## Unreleased" into "## X.Y.Z" with the issues
#                              it closes, commit, push, and open the release PR to main. Merging that PR closes
#                              the issues. Read the PR body before merging: drop a "Closes" line to keep one open.
#   scripts/release.sh tag     After the PR is merged: sign and push v<version> on main. The tag's workflow
#                              tests, publishes to PyPI, then creates the GitHub Release from the CHANGELOG.
#
# An issue counts as closed by a release when a commit since the last release mentions it (#N);
# "Refs #N" marks partial work and doesn't count.
set -eu
cd "$(git rev-parse --show-toplevel)"
die() { echo "release: $*" >&2; exit 1; }

# The body of "## <version>" in a CHANGELOG on stdin: no heading, no leading or trailing blank lines.
# .github/workflows/release.yml repeats this awk for the GitHub Release notes.
section() {
  awk -v h="## $1" '/^## /{if (p) exit; p = ($0 == h); next}
    p && NF {while (b > 0) {print ""; b--}; print; s = 1; next} p && s {b++}'
}

case "${1:-}" in
tag)
  git fetch -q origin main --tags
  version=$(git show origin/main:pyproject.toml | sed -n 's/^version = "\(.*\)"$/\1/p' | head -1)
  [ -n "$version" ] || die "no version in origin/main's pyproject.toml"
  git rev-parse -q --verify "refs/tags/v$version" >/dev/null && die "v$version already exists"
  git show origin/main:CHANGELOG.md | grep -qx "## $version" || die "origin/main's CHANGELOG.md has no \"## $version\""
  git tag -s "v$version" -m "Release $version" origin/main
  git push -q origin "v$version"
  echo "pushed v$version: watch the Release workflow (gh run watch)"
  ;;

[0-9]*.[0-9]*.[0-9]*)
  version=$1
  echo "$version" | grep -qxE '[0-9]+\.[0-9]+\.[0-9]+' || die "version must be X.Y.Z, got $version"
  [ "$(git branch --show-current)" = dev ] || die "not on dev"
  [ -z "$(git status --porcelain)" ] || die "uncommitted changes"
  git fetch -q origin main dev --tags
  [ "$(git rev-parse HEAD)" = "$(git rev-parse origin/dev)" ] || die "dev differs from origin/dev: pull or push first"
  git rev-parse -q --verify "refs/tags/v$version" >/dev/null && die "v$version already exists"
  [ "$(uv version --short)" != "$version" ] || die "already at $version"
  grep -qx '## Unreleased' CHANGELOG.md || die "CHANGELOG.md has no \"## Unreleased\""
  section Unreleased <CHANGELOG.md | grep -q '^- ' || die "\"## Unreleased\" has no entries"

  # Open issues (not PRs) mentioned since the last release, ignoring "Refs #N".
  issues=""
  for n in $(git log --format=%B origin/main..HEAD | sed -E 's/[Rr]efs #[0-9]+//g' | grep -oE '#[0-9]+' | tr -d '#' | sort -un); do
    open=$(gh api "repos/{owner}/{repo}/issues/$n" --jq 'select(.pull_request == null and .state == "open") | .number' 2>/dev/null || true)
    [ -n "$open" ] && issues="$issues $n"
  done
  issues=${issues# }

  uv version -q "$version"
  if [ -n "$issues" ]; then
    list=$(printf '#%s, ' $issues); list=${list%, }
    awk -v h="## $version" -v l="Issues closed: $list." \
      '$0=="## Unreleased" && !done {print h; print ""; print l; done=1; next} {print}' CHANGELOG.md >CHANGELOG.md.tmp
  else
    awk -v h="## $version" '$0=="## Unreleased" && !done {print h; done=1; next} {print}' CHANGELOG.md >CHANGELOG.md.tmp
  fi
  mv CHANGELOG.md.tmp CHANGELOG.md

  git commit -q -am "Release $version"
  git push -q origin dev

  body=$(mktemp)
  {
    printf 'Release `%s` from `dev` to `main`. After merging: `scripts/release.sh tag`.\n\n' "$version"
    section "$version" <CHANGELOG.md
    [ -z "$issues" ] || { echo; for n in $issues; do echo "Closes #$n"; done; }
  } >"$body"
  gh pr create -B main -H dev -t "Release $version" -F "$body"
  rm -f "$body"
  echo "issues this release closes: ${issues:-none}"
  ;;

*) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
