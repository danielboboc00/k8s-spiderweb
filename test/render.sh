#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

helm lint chart
helm template spiderweb chart > /dev/null
helm template spiderweb chart -f test/values.yaml > /dev/null
echo "ok   renders with and without emails"

names=$(helm template spiderweb chart -f test/values.yaml | awk '/^kind:/{kind = $2} /^[^ ]/{inside = /^metadata:/} inside && /^  name:/{print kind "/" $2}')
others=$(grep -v spiderweb <<< "$names" || true)
[ "$(wc -l <<< "$names")" -gt 100 ] && [ -z "$others" ] || { echo "FAIL these could be in the way of something else, their names do not say spiderweb: $others"; exit 1; }
echo "ok   the names of all $(wc -l <<< "$names") objects say spiderweb"

mkdir -p out
awk '/^```yaml/{file = "out/readme-" ++n ".yaml"; next} /^```/{file = ""} file{print > file}' README.md
mv "$(grep -l '^kind: Application' out/readme-*.yaml)" out/application.yaml
for example in out/readme-*.yaml; do
  helm template spiderweb chart -f "$example" > /dev/null
  echo "ok   renders with the example of the README that begins with \"$(head -1 "$example")\""
done

version=$(awk '/^version:/{print $2}' chart/Chart.yaml)
grep -q "targetRevision: $version$" out/application.yaml || { echo "FAIL the Application in the README is not for version $version"; exit 1; }
awk '/^ *valuesObject:/{on = 1; next} on && !/^        /{on = 0} on{print substr($0, 9)}' out/application.yaml > out/application-values.yaml
for n in 1 2; do helm template spiderweb chart --include-crds -f out/application-values.yaml > "out/render-$n.yaml"; done
cmp out/render-1.yaml out/render-2.yaml || { echo "FAIL Argo CD would see a change every time it renders the chart"; exit 1; }
echo "ok   renders the same twice with the values of the Application"

refuses() {
  local why=$1 says=$2 answer
  shift 2
  if answer=$(helm template spiderweb chart "$@" 2>&1); then echo "FAIL accepts $why"; exit 1; fi
  grep -qF -- "$says" <<< "$answer" || { echo "FAIL refuses $why without saying \"$says\":"; echo "$answer"; exit 1; }
  echo "ok   refuses $why"
}
refuses "emails without a mail server" "email.from and email.server are needed" --set email.to=me@example.com
refuses "a mail server without a port" "server" --set email.to=me@example.com,email.from=me@example.com,email.server=smtp.example.com
refuses "a setting that does not exist" "sever" --set email.sever=smtp.example.com:587
