#!/usr/bin/env bash
#
# Contrôles de fidfh_sso : chaque module compilé, les règles testables sans
# Frappe, puis, quand un bench est disponible, les tests qui ont besoin d'un
# site.
#
#   bash scripts/check.sh                        n'importe où, avec Python 3
#   SITE=<site de test> bash scripts/check.sh    dans le conteneur backend
#
# Les tests du site créent puis suppriment leurs documents. allow_tests
# n'est à ouvrir que sur un site de test.

set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

python -m compileall -q fidfh_sso
python -m unittest fidfh_sso.tests.test_rules

if command -v bench > /dev/null && [ -n "${SITE:-}" ]; then
	bench --site "$SITE" set-config allow_tests true
	bench --site "$SITE" run-tests --app fidfh_sso
fi
